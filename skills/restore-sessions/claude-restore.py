#!/usr/bin/python3 -I
"""Resume the Claude Code sessions of an earlier boot and rebuild the Ghostty windows, tabs and panes."""
from __future__ import annotations

import argparse
import os
import re
import sys
import time
from datetime import datetime
from importlib import import_module
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
snapshot = import_module("claude-snapshot")
import ghostty_layout  # noqa: E402
from ghostty_layout import GhosttyError, clean, quote  # noqa: E402


def parse_pick(text: str, n: int) -> list[int]:
    text = text.strip()
    if text == "a":
        return list(range(n))
    chosen: set[int] = set()
    for part in text.replace(",", " ").split():
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if m:
            lo, hi = int(m.group(1)), int(m.group(2) or m.group(1))
            chosen.update(i - 1 for i in range(lo, hi + 1) if 1 <= i <= n)
    return sorted(chosen)


def valid_sessions(data: dict | None) -> list[dict]:
    good = []
    raw = data.get("sessions") if data else None
    for i, s in enumerate(raw if isinstance(raw, list) else [], 1):
        if isinstance(s, dict) and isinstance(s.get("sessionId"), str) and s["sessionId"] and isinstance(s.get("cwd"), str) and s["cwd"]:
            good.append(s)
        else:
            print(f"skip entry {i}: malformed")
    return good


def valid_layout(data: dict | None) -> list[list[list[dict]]]:
    """Windows > tabs > panes of the saved layout. Malformed panes are skipped with a message."""
    raw = data.get("layout") if data else None
    windows = []
    for w in raw if isinstance(raw, list) else []:
        tabs = []
        for t in (w.get("tabs") if isinstance(w, dict) else None) or []:
            panes = []
            for p in (t.get("panes") if isinstance(t, dict) else None) or []:
                ok = isinstance(p, dict) and isinstance(p.get("cwd"), str) and p["cwd"]
                if ok and p.get("kind") == "claude" and not (isinstance(p.get("sessionId"), str) and p["sessionId"]):
                    ok = False
                if ok and p.get("kind") in ("claude", "shell"):
                    panes.append(p)
                else:
                    print("skip layout pane: malformed")
            if panes:
                tabs.append(panes)
        if tabs:
            windows.append(tabs)
    return windows


def pane_label(p: dict) -> str:
    if p["kind"] == "claude":
        return clean(p.get("name") or p["sessionId"])
    return "shell" + (f" {clean(p['name'])}" if p.get("name") else f" {clean(p['cwd'])}")


def pane_body(p: dict) -> str:
    if p["kind"] == "claude":
        return ghostty_layout.claude_body(p["cwd"], p["sessionId"])
    return ghostty_layout.shell_body(p["cwd"])


def pick_source(args: argparse.Namespace, current: str) -> tuple[Path | None, str]:
    root = snapshot.RESTORE
    if args.file:
        return Path(args.file), ""
    if args.current:
        for name in ("last-nonempty.json", "snapshot.json"):
            if snapshot.has_sessions(snapshot.load(root / name)):
                return root / name, ""
        return None, ""
    if args.boot:
        path = root / f"boot-{args.boot}.json"
        return (path if re.fullmatch(r"[A-Za-z0-9-]+", args.boot) and path.exists() else None), ""
    boots = snapshot.list_boots(exclude=current)
    if boots:
        return boots[0], ""
    for name in ("last-nonempty.json", "snapshot.json"):
        data = snapshot.load(root / name)
        if snapshot.has_sessions(data) and data.get("boot") != current:
            return root / name, f"The snapshot agent has not rotated yet: using {name} from an earlier boot."
    return None, ""


def list_sources(current: str) -> int:
    rows = list(snapshot.list_boots(exclude=current))
    for name in ("last-nonempty.json", "snapshot.json"):
        data = snapshot.load(snapshot.RESTORE / name)
        if snapshot.has_sessions(data) and data.get("boot") != current:
            rows.append(snapshot.RESTORE / name)
            break
    if not rows:
        print("No earlier boots kept.", file=sys.stderr)
        return 1
    for p in rows:
        data = snapshot.load(p) or {}
        n = len(data.get("sessions") or [])
        print(f"{clean(data.get('boot', '?'))}  {clean(data.get('taken_at', '?'))}  {n} sessions  ({p.name})")
    return 0


def build_units(data: dict, sessions: list[dict]) -> tuple[list[list[list[dict]]], bool]:
    """Return the windows to open (each a list of tabs of panes) and whether the file has a layout."""
    windows = valid_layout(data)
    if not windows:
        return [[[{"kind": "claude", **s}] for s in sessions]], False
    in_layout = {p["sessionId"] for w in windows for t in w for p in t if p["kind"] == "claude"}
    extras = [[{"kind": "claude", **s}] for s in sessions if s["sessionId"] not in in_layout]
    return windows + ([extras] if extras else []), True


def main() -> int:
    ap = argparse.ArgumentParser(prog="claude-restore")
    ap.add_argument("--pick", action="store_true", help="choose panes from a numbered list")
    ap.add_argument("--current", action="store_true", help="use the last non-empty list of this boot (Ghostty quit, no reboot)")
    ap.add_argument("--dry-run", action="store_true", help="print the commands, open nothing")
    ap.add_argument("--list", action="store_true", help="list the kept earlier boots")
    ap.add_argument("--boot", help="restore this boot id instead of the newest earlier boot")
    ap.add_argument("--file", help="restore from this snapshot file, for example a .remaining.json")
    args = ap.parse_args()

    current = snapshot.boot_id()
    if args.list:
        return list_sources(current)
    src, note = pick_source(args, current)
    data = snapshot.load(src) if src else None
    if not snapshot.has_content(data):
        print(f"No sessions to restore ({src or 'no snapshot file found'}). Try --list.", file=sys.stderr)
        return 1
    if note:
        print(note)
    sessions = valid_sessions(data)
    by_id = {s["sessionId"]: s for s in sessions}
    windows, has_layout = build_units(data, sessions)

    live_ids = {s.get("sessionId") for s in snapshot.live_sessions(include_all_kinds=True)}
    todo = []
    for wi, tabs in enumerate(windows):
        for ti, panes in enumerate(tabs):
            for p in panes:
                if p["kind"] == "claude" and p["sessionId"] in live_ids:
                    print(f"skip {pane_label(p)}: already running")
                elif not os.path.isdir(p["cwd"]):
                    print(f"skip {pane_label(p)}: folder {clean(p['cwd'])} no longer exists")
                else:
                    todo.append({"w": wi, "t": ti, "pane": p})
    if not todo:
        print("Nothing to open.")
        return 1

    if args.pick:
        for i, e in enumerate(todo, 1):
            p = e["pane"]
            ms = by_id.get(p.get("sessionId"), p).get("startedAt")
            started = datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d %H:%M") if isinstance(ms, (int, float)) else "?"
            name = pane_label(p) if p["kind"] == "shell" or p.get("name") else "(unnamed)"
            print(f"{i}. {name}  {clean(p['cwd'])}  {started}")
        try:
            line = input("Resume which (e.g. 1 3 5-7, a = all, empty = none)? ")
        except EOFError:
            line = ""
        todo = [todo[i] for i in parse_pick(line, len(todo))]
        if not todo:
            print("Nothing chosen.")
            return 0

    units: list[list[list[dict]]] = []
    if has_layout:
        tabs: dict[tuple[int, int], list[dict]] = {}
        wins: dict[int, list[list[dict]]] = {}
        for e in todo:
            key = (e["w"], e["t"])
            if key not in tabs:
                tabs[key] = []
                if e["w"] not in wins:
                    wins[e["w"]] = []
                    units.append(wins[e["w"]])
                wins[e["w"]].append(tabs[key])
            tabs[key].append(e["pane"])
    else:
        units = [[[e["pane"]]] for e in todo]

    total = len(todo)
    if args.dry_run:
        for unit in units:
            for ti, tab in enumerate(unit, 1):
                for p in tab:
                    print(f"cd {quote(p['cwd'])} && claude -r {quote(p['sessionId'])}" if p["kind"] == "claude" else f"cd {quote(p['cwd'])}  # shell pane")
        return 0

    delay = float(os.environ.get("CLAUDE_RESTORE_SLEEP", "2"))
    timeout = float(os.environ.get("CLAUDE_RESTORE_OSA_TIMEOUT", "15"))
    wait = float(os.environ.get("CLAUDE_RESTORE_WAIT", "10"))
    opened, failed = 0, []
    for n, unit in enumerate(units):
        if n and delay:
            time.sleep(delay)
        spec = [[[{"body": pane_body(p), "name": p.get("name") or ""} for p in tab] for tab in unit]]
        try:
            ghostty_layout.open_layout(spec, "claude-restore.", timeout=timeout, delay=delay, front=not has_layout, wait=wait)
        except GhosttyError as e:
            failed.append(unit)
            print(f"FAILED {', '.join(pane_label(p) for tab in unit for p in tab)}: {e}", file=sys.stderr)
            continue
        for tab in unit:
            for p in tab:
                opened += 1
                print(f"opened {pane_label(p)}  {clean(p['cwd'])}")
    print(f"{opened} of {total} sessions opened.")
    if failed:
        failed_panes = [p for unit in failed for tab in unit for p in tab]
        out = {"boot": data.get("boot"), "taken_at": data.get("taken_at"),
               "sessions": [by_id.get(p["sessionId"]) or {k: p.get(k) for k in ("sessionId", "cwd", "name")} for p in failed_panes if p["kind"] == "claude"]}
        if has_layout:
            out["layout"] = [{"tabs": [{"panes": tab} for tab in unit]} for unit in failed]
        remaining = src if src.name.endswith(".remaining.json") else src.with_name(src.name + ".remaining.json")
        snapshot.write_atomic(remaining, out)
        print(f"{len(failed_panes)} not opened. Source kept. Retry with: claude-restore --file {remaining}")
        return 1
    if opened and not args.current:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        mark = [src]
        if src.name.endswith(".remaining.json"):
            mark.append(src.with_name(src.name[: -len(".remaining.json")]))
        for path in mark:
            if path.exists():
                os.replace(path, path.with_name(f"{path.stem}.restored-{stamp}.json"))
    return 0 if opened else 1


if __name__ == "__main__":
    sys.exit(main())
