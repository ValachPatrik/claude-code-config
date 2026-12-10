#!/usr/bin/python3 -I
import json
import os
import subprocess
import sys
import time

APPLESCRIPT = (
    "on run argv\n"
    'tell application "Ghostty"\n'
    "repeat with t in (every terminal whose tty is item 1 of argv)\n"
    "set name override of t to item 2 of argv\n"
    "end repeat\n"
    "end tell\n"
    "end run\n"
)


def ps(column, pid):
    out = subprocess.run(["ps", "-o", column + "=", "-p", str(pid)], capture_output=True, text=True, timeout=5)
    return out.stdout.strip()


def find_claude():
    pid = os.getppid()
    for _ in range(12):
        if pid <= 1:
            return None
        if os.path.basename(ps("comm", pid)) == "claude":
            tty = ps("tty", pid)
            return (pid, "/dev/" + tty) if tty not in ("", "??") else None
        pid = int(ps("ppid", pid) or 0)
    return None


def read_name(pid):
    folder = os.environ.get("TAB_NAME_SESSIONS_DIR") or os.path.expanduser("~/.claude/sessions")
    try:
        with open(os.path.join(folder, f"{pid}.json")) as handle:
            name = json.load(handle).get("name")
    except (OSError, ValueError):
        return None
    return name if isinstance(name, str) and name else None


def apply(pid, tty):
    deadline = time.monotonic() + float(os.environ.get("TAB_NAME_WAIT_SECONDS", "3"))
    name = read_name(pid)
    while name is None and time.monotonic() < deadline:
        time.sleep(0.2)
        name = read_name(pid)
    if name is None:
        return
    cache_dir = os.environ.get("TAB_NAME_CACHE_DIR") or os.path.expanduser("~/.claude/restore/tab-names")
    cache = os.path.join(cache_dir, tty.replace("/", "_"))
    try:
        with open(cache) as handle:
            if handle.read() == name:
                return
    except OSError:
        pass
    done = subprocess.run(["osascript", "-e", APPLESCRIPT, tty, name], capture_output=True, timeout=10)
    if done.returncode == 0:
        os.makedirs(cache_dir, exist_ok=True)
        with open(cache, "w") as handle:
            handle.write(name)


def main():
    if os.environ.get("TERM_PROGRAM") != "ghostty":
        return
    found = find_claude()
    if found is None:
        return
    if os.fork() != 0:
        return
    os.setsid()
    devnull = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(devnull, fd)
    try:
        apply(*found)
    finally:
        os._exit(0)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
