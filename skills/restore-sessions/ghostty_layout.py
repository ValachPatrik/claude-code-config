"""Shared Ghostty parts: launcher files, the AppleScript layout builder and pane naming."""
from __future__ import annotations

import os
import re
import shlex
import subprocess
import tempfile
import time
from pathlib import Path

quote = shlex.quote
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")

# argv: markers W (new window), T (tab in the current window), F (tab in the front window, or a new window),
# D <seconds> (wait), then pairs <command> <pane name>. A pane after a pair splits right.
GHOSTTY_SCRIPT = """on run argv
  if application "Ghostty" is not running then return "no-ghostty"
  tell application "Ghostty"
    set curWin to missing value
    set lastTerm to missing value
    set nextKind to ""
    set made to 0
    set i to 1
    repeat while i is less than or equal to (count of argv)
      set a to item i of argv
      if a is "W" or a is "T" or a is "F" then
        if lastTerm is not missing value then perform action "equalize_splits" on lastTerm
        set nextKind to a
        set i to i + 1
      else if a is "D" then
        delay ((item (i + 1) of argv) as number)
        set i to i + 2
      else
        set paneName to item (i + 1) of argv
        set cfg to new surface configuration
        set command of cfg to a
        if nextKind is "W" then
          set curWin to new window with configuration cfg
          set lastTerm to focused terminal of selected tab of curWin
        else if nextKind is "F" then
          if (count of windows) is 0 then
            set curWin to new window with configuration cfg
            set lastTerm to focused terminal of selected tab of curWin
          else
            set curWin to front window
            set newTab to new tab in curWin with configuration cfg
            set lastTerm to focused terminal of newTab
          end if
        else if nextKind is "T" then
          set newTab to new tab in curWin with configuration cfg
          set lastTerm to focused terminal of newTab
        else
          set lastTerm to split lastTerm direction right with configuration cfg
        end if
        if paneName is not "" then set name override of lastTerm to paneName
        set nextKind to ""
        set made to made + 1
        set i to i + 2
      end if
    end repeat
    if lastTerm is not missing value then perform action "equalize_splits" on lastTerm
    return "ok " & made
  end tell
end run
"""


class GhosttyError(RuntimeError):
    pass


def clean(text: object) -> str:
    return CONTROL.sub("?", str(text))


def osascript(script: str, args: list[str], timeout: float = 60) -> tuple[str, str]:
    try:
        p = subprocess.run(["osascript", "-", *args], input=script, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return "", f"osascript timed out after {timeout:g} s (a permission prompt may wait for you)"
    return p.stdout.rstrip("\n"), p.stderr.strip()


def write_launcher(body: str, prefix: str) -> str:
    fd, path = tempfile.mkstemp(prefix=prefix, dir=os.environ.get("TMPDIR", "/tmp"))
    with os.fdopen(fd, "w") as f:
        f.write(f'rm -f -- "$0"\n{body}exec "${{SHELL:-/bin/zsh}}" -l\n')
    return path


def claude_body(cwd: str, session_id: str) -> str:
    return f"cd {quote(cwd)} && claude -r {quote(session_id)}\n"


def shell_body(cwd: str) -> str:
    return f"cd {quote(cwd)} || true\n"


def open_layout(
    windows: list[list[list[dict]]],
    prefix: str,
    timeout: float = 120,
    delay: float = 0,
    front: bool = False,
    wait: float | None = None,
) -> None:
    """Build windows > tabs > panes ({"body", "name"}) in Ghostty. Raise GhosttyError and leave no launcher on failure."""
    args: list[str] = []
    launchers: list[str] = []
    first = True
    try:
        for wi, tabs in enumerate(windows):
            for ti, panes in enumerate(tabs):
                args.append(("F" if front and wi == 0 else "W") if ti == 0 else "T")
                for p in panes:
                    if delay and not first:
                        args += ["D", f"{delay:g}"]
                    first = False
                    path = write_launcher(p["body"], prefix)
                    launchers.append(path)
                    args += [f"/bin/zsh -li {quote(path)}", clean(p["name"])]
    except BaseException:
        _drop(launchers)
        raise
    if wait is None:
        wait = float(os.environ.get("CLAUDE_GHOSTTY_WAIT", os.environ.get("ITG_GHOSTTY_WAIT", "10")))
    deadline = time.monotonic() + wait
    launched = False
    while True:
        reply, err = osascript(GHOSTTY_SCRIPT, args, timeout=timeout + delay * len(launchers))
        if reply.startswith("ok"):
            return
        if reply != "no-ghostty" or time.monotonic() > deadline:
            break
        if not launched:
            subprocess.run(["open", "-a", "Ghostty"])
            launched = True
        time.sleep(1)
    _drop(launchers)
    raise GhosttyError(clean(err or reply or "empty reply"))


def _drop(paths: list[str]) -> None:
    for path in paths:
        Path(path).unlink(missing_ok=True)
