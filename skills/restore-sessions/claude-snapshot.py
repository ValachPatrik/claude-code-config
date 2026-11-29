#!/usr/bin/python3 -I
"""Record the live interactive Claude Code sessions so claude-restore can resume them after a reboot."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import ghostty_layout  # noqa: E402

HOME = Path.home()
SESSIONS = Path(os.environ.get("CLAUDE_SESSIONS_DIR", HOME / ".claude" / "sessions"))
RESTORE = Path(os.environ.get("CLAUDE_RESTORE_DIR", HOME / ".claude" / "restore"))
KEEP_BOOTS = 5
START_TOLERANCE_S = 10
BOOT_FILE = re.compile(r"boot-[A-Za-z0-9-]+\.json")
FS, RS = "\x1f", "\x1e"

GHOSTTY_READ = """on run argv
  if application "Ghostty" is not running then return "no-ghostty"
  set fs to character id 31
  set rs to character id 30
  set out to ""
  tell application "Ghostty"
    set wi to 0
    repeat with w in windows
      set wi to wi + 1
      set ti to 0
      repeat with t in tabs of w
        set ti to ti + 1
        repeat with s in terminals of t
          set ttyV to ""
          set wdV to ""
          set nmV to ""
          try
            set ttyV to (tty of s) as text
          end try
          try
            set wdV to (working directory of s) as text
          end try
          try
            set nmV to (name override of s) as text
          end try
          if ttyV is "missing value" then set ttyV to ""
          if wdV is "missing value" then set wdV to ""
          if nmV is "missing value" then set nmV to ""
          set out to out & wi & fs & ti & fs & ttyV & fs & wdV & fs & nmV & rs
        end repeat
      end repeat
    end repeat
  end tell
  return out
end run
"""


def boot_id() -> str:
    if os.environ.get("CLAUDE_BOOT_ID"):
        return os.environ["CLAUDE_BOOT_ID"]
    out = subprocess.run(["sysctl", "-n", "kern.bootsessionuuid"], capture_output=True, text=True, check=True)
    return out.stdout.strip()


def proc_start(pid: int) -> float | None:
    out = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, env={**os.environ, "LC_ALL": "C"})
    try:
        return time.mktime(time.strptime(out.stdout.strip(), "%a %b %d %H:%M:%S %Y"))
    except ValueError:
        return None


def is_session_process(data: dict) -> bool:
    pid, started = data.get("pid"), data.get("startedAt")
    if not isinstance(pid, int) or pid <= 0 or not isinstance(started, (int, float)):
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    start = proc_start(pid)
    return start is not None and abs(start - started / 1000) <= START_TOLERANCE_S


def live_sessions(include_all_kinds: bool = False) -> list[dict]:
    found = []
    for path in sorted(SESSIONS.glob("*.json")):
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or not is_session_process(data):
            continue
        if include_all_kinds or data.get("kind") == "interactive":
            found.append(data)
    return found


def load(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def has_sessions(data: dict | None) -> bool:
    return bool(data and isinstance(data.get("sessions"), list) and data["sessions"])


def has_content(data: dict | None) -> bool:
    if has_sessions(data):
        return True
    layout = data.get("layout") if data else None
    return isinstance(layout, list) and any(
        isinstance(w, dict) and any(isinstance(t, dict) and t.get("panes") for t in (w.get("tabs") or []) if isinstance(t, dict))
        for w in layout
    )


def write_atomic(path: Path, data: dict) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".snap.", suffix=".tmp")
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def sort_key(path: Path) -> tuple:
    data = load(path) or {}
    return (str(data.get("taken_at", "")), path.stat().st_mtime_ns)


def list_boots(exclude: str | None = None) -> list[Path]:
    files = [p for p in RESTORE.glob("boot-*.json") if BOOT_FILE.fullmatch(p.name)]
    files = [p for p in files if p.name != f"boot-{exclude}.json"]
    return sorted(files, key=sort_key, reverse=True)


def rotate(current: str) -> None:
    for name in ("last-nonempty.json", "snapshot.json"):
        path = RESTORE / name
        data = load(path)
        old = data.get("boot") if data else None
        if not has_sessions(data) or old == current or not isinstance(old, str) or not re.fullmatch(r"[A-Za-z0-9-]+", old):
            continue
        target = RESTORE / f"boot-{old}.json"
        if target.exists():
            continue
        os.replace(path, target)
    for stale in list_boots()[KEEP_BOOTS:]:
        stale.unlink(missing_ok=True)


def claude_on_tty(tty: str) -> dict | None:
    out = subprocess.run(["ps", "-o", "pid=,stat=,comm=", "-t", tty.removeprefix("/dev/")], capture_output=True, text=True).stdout
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and parts[0].isdigit() and os.path.basename(parts[2].strip()) == "claude":
            data = load(SESSIONS / f"{parts[0]}.json")
            if data and data.get("kind") == "interactive" and isinstance(data.get("sessionId"), str) and isinstance(data.get("cwd"), str):
                return data
    return None


def read_layout() -> tuple[list | None, str]:
    """Return the Ghostty layout, or None and the reason when it cannot be read."""
    timeout = float(os.environ.get("CLAUDE_SNAPSHOT_OSA_TIMEOUT", "10"))
    reply, err = ghostty_layout.osascript(GHOSTTY_READ, [], timeout=timeout)
    if reply == "no-ghostty":
        return None, "Ghostty is not running"
    if err and not reply:
        return None, ghostty_layout.clean(err)
    windows: dict[int, dict[int, list]] = {}
    for rec in reply.split(RS):
        f = rec.split(FS)
        if len(f) < 5 or not f[0].isdigit() or not f[1].isdigit():
            continue
        tty, wd, name = f[2].strip(), f[3], FS.join(f[4:])
        session = claude_on_tty(tty) if tty else None
        if session:
            pane = {"kind": "claude", "sessionId": session["sessionId"], "cwd": session["cwd"], "name": str(session.get("name") or name)}
        else:
            pane = {"kind": "shell", "cwd": wd or str(HOME), "name": name}
        windows.setdefault(int(f[0]), {}).setdefault(int(f[1]), []).append(pane)
    return [{"tabs": [{"panes": tabs[t]} for t in sorted(tabs)]} for _, tabs in sorted(windows.items())], ""


def main() -> int:
    boot = boot_id()
    RESTORE.mkdir(parents=True, exist_ok=True)
    old = load(RESTORE / "snapshot.json")
    rotate(boot)
    layout, why = read_layout()
    if layout is None:
        kept = old.get("layout") if old and old.get("boot") == boot else None
        layout = kept if isinstance(kept, list) else []
        print(f"layout: {why}; kept the last layout ({len(layout)} windows)", flush=True)
    sessions = [
        {k: s.get(k) for k in ("sessionId", "cwd", "name", "startedAt")}
        for s in live_sessions()
        if s.get("sessionId") and s.get("cwd")
    ]
    snap = {"boot": boot, "taken_at": datetime.now(timezone.utc).isoformat(timespec="microseconds"), "sessions": sessions, "layout": layout}
    write_atomic(RESTORE / "snapshot.json", snap)
    if sessions:
        write_atomic(RESTORE / "last-nonempty.json", snap)
    return 0


if __name__ == "__main__":
    sys.exit(main())
