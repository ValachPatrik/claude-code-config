#!/usr/bin/python3 -I
"""Rebuild the iTerm2 layout in Ghostty and move each Claude Code session there when it is idle."""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from ghostty_layout import GhosttyError, clean, open_layout, osascript, quote  # noqa: E402

HOME = Path.home()
SESSIONS = Path(os.environ.get("CLAUDE_SESSIONS_DIR", HOME / ".claude" / "sessions"))
RESTORE = Path(os.environ.get("CLAUDE_RESTORE_DIR", HOME / ".claude" / "restore"))
LOG = RESTORE / "migrate.log"
STATE = RESTORE / "migrate-state.json"
POLL = float(os.environ.get("ITG_POLL", "5"))
TERM_WAIT = float(os.environ.get("ITG_TERM_WAIT", "10"))
SHELLS = {"zsh", "-zsh", "bash", "-bash", "fish", "-fish", "sh", "-sh"}
FS, RS = "\x1f", "\x1e"

ITERM_SCRIPT = """on run argv
  if application "iTerm2" is not running then return "no-iterm"
  set fs to character id 31
  set rs to character id 30
  set out to ""
  tell application "iTerm2"
    set wi to 0
    repeat with w in windows
      set wi to wi + 1
      set ti to 0
      repeat with t in tabs of w
        set ti to ti + 1
        repeat with s in sessions of t
          set out to out & wi & fs & ti & fs & (tty of s) & fs & (columns of s) & fs & (rows of s) & fs & (name of s) & rs
        end repeat
      end repeat
    end repeat
  end tell
  return out
end run
"""

def read_layout() -> list[dict]:
    reply, err = osascript(ITERM_SCRIPT, [])
    if reply == "no-iterm":
        raise SystemExit("iTerm2 is not running.")
    if err and not reply:
        raise SystemExit(f"Cannot read the iTerm2 layout: {clean(err)}")
    panes = []
    for rec in reply.split(RS):
        f = rec.split(FS)
        if len(f) < 6:
            continue
        w, t, tty, cols, rows = f[:5]
        panes.append({"window": int(w), "tab": int(t), "tty": tty.strip(), "columns": cols, "rows": rows, "iterm_name": FS.join(f[5:])})
    return panes


def tty_procs(tty: str) -> list[tuple[int, str, str]]:
    out = subprocess.run(["ps", "-o", "pid=,stat=,comm=", "-t", tty.removeprefix("/dev/")], capture_output=True, text=True).stdout
    procs = []
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and parts[0].isdigit():
            procs.append((int(parts[0]), parts[1], parts[2].strip()))
    return procs


def proc_cwd(pid: int) -> str | None:
    out = subprocess.run(["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"], capture_output=True, text=True).stdout
    for line in out.splitlines():
        if line.startswith("n"):
            return line[1:]
    return None


def load_session(pid: int) -> dict | None:
    try:
        data = json.loads((SESSIONS / f"{pid}.json").read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("pid") == pid else None


def resolve(pane: dict) -> list[str]:
    warnings = []
    procs = tty_procs(pane["tty"])
    claudes = [p for p in procs if os.path.basename(p[2]) == "claude"]
    claudes.sort(key=lambda p: "+" not in p[1])
    fg = next((p for p in procs if "+" in p[1]), None)
    for pid, _, _ in claudes:
        s = load_session(pid)
        if s and s.get("kind") == "interactive" and isinstance(s.get("sessionId"), str) and s["sessionId"] and isinstance(s.get("cwd"), str):
            pane.update(kind="claude", pid=pid, session_id=s["sessionId"], cwd=s["cwd"], status=str(s.get("status") or "?"), name=str(s.get("name") or pane["iterm_name"]))
            return warnings
    if claudes:
        warnings.append(f"pane {clean(pane['iterm_name'])}: claude pid {claudes[0][0]} has no session file; it moves as a shell pane and keeps running in iTerm2")
    shell = fg or next((p for p in procs if os.path.basename(p[2]) in SHELLS), None)
    cwd = proc_cwd(shell[0]) if shell else None
    job = shell[2] if shell and os.path.basename(shell[2]) not in SHELLS else ""
    pane.update(kind="shell", cwd=cwd or str(HOME), name=pane["iterm_name"], job=job)
    return warnings


def group(panes: list[dict]) -> list[list[list[dict]]]:
    windows: dict[int, dict[int, list[dict]]] = {}
    for p in panes:
        windows.setdefault(p["window"], {}).setdefault(p["tab"], []).append(p)
    return [[tabs[t] for t in sorted(tabs)] for _, tabs in sorted(windows.items())]


def print_plan(layout: list[list[list[dict]]]) -> None:
    for wi, tabs in enumerate(layout, 1):
        print(f"Window {wi}")
        for ti, panes in enumerate(tabs, 1):
            print(f"  Tab {ti}: {len(panes)} pane{'s' if len(panes) != 1 else ''}")
            if len({p["rows"] for p in panes}) > 1:
                print(f"  WARNING: the panes of tab {ti} are not side by side; Ghostty lays them out left to right")
            for pi, p in enumerate(panes, 1):
                if p["kind"] == "claude":
                    print(f"    {pi}. {clean(p['name'])} ({clean(p['status'])}) {clean(p['cwd'])}")
                else:
                    extra = f"  (iTerm2 keeps running: {clean(p['job'])})" if p.get("job") else ""
                    print(f"    {pi}. shell {clean(p['cwd'])}{extra}")


def launcher_body(p: dict) -> str:
    cd = f"cd {quote(p['cwd'])}"
    if p["kind"] != "claude":
        return f"{cd} || true\n"
    pid = int(p["pid"])
    msg = quote(clean(f"waiting for {p['name']} to finish in iTerm2"))
    return (
        f"if kill -0 {pid} 2>/dev/null; then printf '%s\\n' {msg}; fi\n"
        f"while kill -0 {pid} 2>/dev/null; do sleep 1; done\n"
        f"{cd} && claude -r {quote(p['session_id'])}\n"
    )


def build_ghostty(layout: list[list[list[dict]]]) -> None:
    windows = [[[{"body": launcher_body(p), "name": p["name"]} for p in panes] for panes in tabs] for tabs in layout]
    try:
        open_layout(windows, "iterm-to-ghostty.")
    except GhosttyError as e:
        raise SystemExit(f"Ghostty layout failed: {e}. Nothing in iTerm2 was stopped.")


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    out = subprocess.run(["ps", "-o", "stat=,comm=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(out) and not out.startswith("Z")


def is_same_claude(entry: dict) -> bool:
    s = load_session(entry["pid"])
    if not s or s.get("sessionId") != entry["session_id"]:
        return False
    out = subprocess.run(["ps", "-o", "stat=,comm=", "-p", str(entry["pid"])], capture_output=True, text=True).stdout.split(None, 1)
    return len(out) == 2 and os.path.basename(out[1].strip()) == "claude"


def log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


def stop(entry: dict) -> None:
    pid = entry["pid"]
    os.kill(pid, signal.SIGTERM)
    log(f"stopped {entry['name']} (pid {pid}) with SIGTERM")
    end = time.monotonic() + TERM_WAIT
    while time.monotonic() < end:
        if not alive(pid):
            return
        time.sleep(0.2)
    if alive(pid) and is_same_claude(entry):
        os.kill(pid, signal.SIGKILL)
        log(f"{entry['name']} (pid {pid}) still alive after {TERM_WAIT:g} s: sent SIGKILL")


def stop_loop(state_path: Path) -> int:
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    state = json.loads(state_path.read_text())
    pending = state["sessions"]
    deadline = time.monotonic() + state["timeout_min"] * 60
    log(f"stop loop started for {len(pending)} sessions, timeout {state['timeout_min']:g} min")
    while pending:
        for entry in list(pending):
            entry["name"] = clean(entry["name"])
            if not alive(entry["pid"]):
                log(f"{entry['name']} exited in iTerm2: its Ghostty pane resumes it")
                pending.remove(entry)
                continue
            s = load_session(entry["pid"])
            status = s.get("status") if s else None
            if status == "idle" and is_same_claude(entry):
                stop(entry)
                pending.remove(entry)
        if not pending:
            break
        if time.monotonic() >= deadline:
            log("timeout: these sessions are not moved and keep running in iTerm2:")
            for e in pending:
                s = load_session(e["pid"]) or {}
                log(f"  {e['name']} ({clean(s.get('status', '?'))}) pid {e['pid']}")
            log("not moved. Their Ghostty panes keep waiting. To finish one by hand: when it is idle, type /exit in its iTerm2 pane (or run: kill <pid>).")
            state_path.unlink(missing_ok=True)
            return 1
        time.sleep(POLL)
    log("all sessions moved")
    state_path.unlink(missing_ok=True)
    return 0


def loop_running() -> bool:
    try:
        pid = json.loads(STATE.read_text())["loop_pid"]
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return isinstance(pid, int) and alive(pid)


def start_loop(entries: list[dict], timeout_min: float) -> int:
    RESTORE.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"timeout_min": timeout_min, "sessions": entries, "loop_pid": None}))
    os.replace(tmp, STATE)
    with open(LOG, "a") as logf:
        proc = subprocess.Popen(
            [sys.executable, "-I", os.path.realpath(__file__), "--stop-loop", str(STATE)],
            stdin=subprocess.DEVNULL, stdout=logf, stderr=logf, start_new_session=True,
        )
    data = json.loads(STATE.read_text())
    data["loop_pid"] = proc.pid
    STATE.write_text(json.dumps(data))
    return proc.pid


def main() -> int:
    ap = argparse.ArgumentParser(prog="iterm-to-ghostty", description="Move the iTerm2 tabs, panes and Claude Code sessions to Ghostty.")
    ap.add_argument("--dry-run", action="store_true", help="print the plan, open nothing")
    ap.add_argument("--timeout", type=float, default=30, help="minutes to wait for busy sessions (default 30)")
    ap.add_argument("--stop-loop", help=argparse.SUPPRESS)
    args = ap.parse_args()
    if args.stop_loop:
        return stop_loop(Path(args.stop_loop))
    if args.timeout <= 0:
        ap.error("--timeout must be above 0")
    if not args.dry_run and loop_running():
        print(f"A move is already running. See {LOG}.", file=sys.stderr)
        return 1

    panes = read_layout()
    if not panes:
        print("No iTerm2 panes found.", file=sys.stderr)
        return 1
    warnings = [w for p in panes for w in resolve(p)]
    layout = group(panes)
    print_plan(layout)
    for w in warnings:
        print(f"WARNING: {w}")
    if args.dry_run:
        return 0

    build_ghostty(layout)
    entries = [{"pid": p["pid"], "session_id": p["session_id"], "name": clean(p["name"])} for p in panes if p["kind"] == "claude"]
    print(f"Ghostty layout built: {len(panes)} panes.")
    if not entries:
        print("No Claude sessions to move.")
        return 0
    pid = start_loop(entries, args.timeout)
    print(f"Stop loop runs in the background (pid {pid}). It stops each iTerm2 session when it is idle.")
    print(f"Log: {LOG}")
    print("This session moves too when its turn ends. Quit iTerm2 after the log says: all sessions moved.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
