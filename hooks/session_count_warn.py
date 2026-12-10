#!/usr/bin/env python3
"""SessionStart: warn when more than MAX_SESSIONS Claude CLI sessions run on this machine."""
import json
import os
import re
import subprocess
import sys

MAX_SESSIONS = 8
PS_COLUMNS = "pid=,ppid=,pcpu=,etime=,rss=,comm=,args="


def read_ps():
    path = os.environ.get("SESSION_COUNT_PS_FILE")
    if path:
        with open(path, errors="replace") as handle:
            return handle.read()
    return subprocess.run(["ps", "-axo", PS_COLUMNS], capture_output=True, text=True, check=True, timeout=10).stdout


def parse(text):
    rows = []
    for line in text.splitlines():
        parts = line.split(None, 6)
        if len(parts) < 6:
            continue
        try:
            pid, ppid, rss = int(parts[0]), int(parts[1]), int(parts[4])
            cpu = float(parts[2])
        except ValueError:
            continue
        rows.append({"pid": pid, "ppid": ppid, "cpu": cpu, "etime": parts[3], "rss": rss,
                     "comm": parts[5], "args": parts[6] if len(parts) > 6 else ""})
    return rows


def sessions(rows):
    claude_pids = {r["pid"] for r in rows if r["comm"] == "claude"}
    return [r for r in rows if r["comm"] == "claude" and r["ppid"] not in claude_pids]


def resume_name(args):
    match = re.search(r"--resume[= ](\S+)", args)
    return match.group(1) if match else None


def message(found):
    total_gb = sum(r["rss"] for r in found) / 1024 / 1024
    lines = [f"{len(found)} Claude sessions run now. They use {total_gb:.1f} GB of memory together. "
             "Close idle sessions to free memory. Sessions, most idle first:"]
    for r in sorted(found, key=lambda r: r["cpu"]):
        name = resume_name(r["args"])
        lines.append(f"pid {r['pid']}, running {r['etime']}, {r['rss'] // 1024} MB"
                     + (f", --resume {name}" if name else ""))
    return "\n".join(lines)


def main():
    try:
        sys.stdin.read()
        found = sessions(parse(read_ps()))
        if len(found) > MAX_SESSIONS:
            print(json.dumps({"systemMessage": message(found)}))
    except Exception:
        return


if __name__ == "__main__":
    main()
