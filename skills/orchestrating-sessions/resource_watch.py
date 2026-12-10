#!/usr/bin/env python3
"""Print one line when a pane listed in waiting-for-room.txt (tab separated open-pane.sh arguments) can open.

Room uses the numbers of open-pane.sh (heavy_queue.pane_check: pressure level 1, 3 GB available) and the
load rule of the orchestrating-sessions skill (5-minute load under 3 x CPU). Run it under Monitor.
"""
import os
import shlex
import sys
import time

WAITING_FILE = os.path.expanduser("~/.claude/handovers/waiting-for-room.txt")
OPEN_PANE = os.path.expanduser("~/.claude/skills/handover/open-pane.sh")
POLL_S = 60
REPEAT_S = 600
MIN_FREE_MB = 3072
LOAD_FACTOR = 3


def parse_waiting_panes(text: str) -> list[list[str]]:
    return [line.split("\t") for line in text.splitlines() if line.strip()]


def read_waiting_panes(path: str = WAITING_FILE) -> list[list[str]]:
    try:
        with open(path) as handle:
            return parse_waiting_panes(handle.read())
    except OSError:
        return []


def pane_line(panes: list[list[str]]) -> str:
    args = panes[0]
    name = args[2] if len(args) > 2 else args[0]
    return f"pane waits for room: {name}; run: {shlex.join([OPEN_PANE, *args])}"


def has_room(pressure: int, free_mb: float, load5: float, ncpu: int) -> bool:
    return pressure <= 1 and free_mb >= MIN_FREE_MB and load5 < LOAD_FACTOR * ncpu


def main() -> None:
    sys.path.insert(0, os.path.expanduser("~/.claude/hooks"))
    import heavy_queue

    ncpu = os.cpu_count() or 1
    last_pane = 0.0
    while True:
        try:
            pressure, free_mb = heavy_queue.pane_check()
            room = has_room(pressure, free_mb, os.getloadavg()[1], ncpu)
        except Exception as err:  # a broken probe must not end the watch
            print(f"resource probe failed: {err}", flush=True)
            room = False
        now = time.time()
        panes = read_waiting_panes() if room else []
        if panes and now - last_pane >= REPEAT_S:
            print(pane_line(panes), flush=True)
            last_pane = now
        time.sleep(POLL_S)


if __name__ == "__main__":
    main()
