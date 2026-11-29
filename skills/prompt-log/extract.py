#!/usr/bin/env python3
"""Extract the user's turns from Claude Code transcripts, with the context before each turn."""
import argparse
import collections
import glob
import json
import os
import re
import sys
import time
from datetime import datetime

PROJECTS = os.path.expanduser("~/.claude/projects")
REJECTED = "doesn't want to proceed with this tool use"
HINTS = [
    ("interrupt", re.compile(r"^\[request interrupted")),
    ("continue", re.compile(r"^(continue|go( on| ahead)?|proceed|yes|y|ok(ay)?|do it|sure|next)\W*$")),
    ("correction", re.compile(
        r"(^no\b|\bdon'?t\b|\bdo not\b|\bwhy (did|do|are|is|would)\b|\bi (said|told|asked)\b|\bwrong\b"
        r"|\bnot what\b|\bthat'?s not\b|\byou (forgot|missed|didn'?t|ignored)\b|\bstop\b)")),
    ("repeat", re.compile(r"\b(again|as i said|remember|every time|always|never)\b")),
]
PREV_CHARS = 600
TEXT_CHARS = 2000


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


def is_user_turn(r):
    if r.get("type") != "user" or r.get("isMeta") or r.get("isSidechain") or "toolUseResult" in r:
        return None
    content = r.get("message", {}).get("content")
    if isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
        return None
    text = text_of(content).strip()
    if not text or text.startswith("This session is being continued"):
        return None
    m = re.search(r"<command-name>(/?[\w:-]+)</command-name>", text)
    if m:
        return m.group(1)
    if text.startswith("<"):
        return None
    return text


def hint(text):
    if text.startswith("/"):
        return "command"
    low = text.lower().strip()
    for name, pat in HINTS:
        if pat.search(low):
            return name
    return "other"


def ts(r):
    try:
        return datetime.fromisoformat(r["timestamp"].replace("Z", "+00:00"))
    except (KeyError, ValueError, AttributeError):
        return None


def turns_of(path):
    project = os.path.basename(os.path.dirname(path))
    state = {"prev": None, "prev_ts": None, "ctx": None, "tools": 0, "rejected": 0, "errors": 0,
             "api_error": False, "loaded_at": None}
    sent = set()
    with open(path, errors="ignore") as f:
        for line in f:
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if r.get("isSidechain"):
                continue
            if r.get("type") == "attachment" and (r.get("attachment") or {}).get("type") == "instructions":
                state["loaded_at"] = r.get("timestamp")
                continue
            if r.get("type") == "assistant":
                msg = r.get("message", {})
                state["api_error"] = bool(r.get("isApiErrorMessage"))
                for b in msg.get("content") or []:
                    if b.get("type") == "tool_use":
                        state["tools"] += 1
                    elif b.get("type") == "text" and b.get("text", "").strip():
                        state["prev"] = b["text"].strip()[-PREV_CHARS:]
                u = msg.get("usage") or {}
                if u:
                    state["ctx"] = sum(u.get(k, 0) for k in (
                        "input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
                state["prev_ts"] = ts(r) or state["prev_ts"]
                continue
            if r.get("type") != "user":
                continue
            if r.get("entrypoint") == "sdk-cli":
                return
            for b in r.get("message", {}).get("content") or []:
                if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("is_error"):
                    if REJECTED in json.dumps(b.get("content")):
                        state["rejected"] += 1
                    else:
                        state["errors"] += 1
            text = is_user_turn(r)
            if text is None:
                continue
            now = ts(r)
            kind = hint(text)
            if text in sent and kind not in ("continue", "interrupt", "command"):
                kind = "resend"
            gap = int((now - state["prev_ts"]).total_seconds()) if now and state["prev_ts"] else None
            yield {
                "session": os.path.basename(path)[:-6], "project": project, "ts": r.get("timestamp"),
                "hint": kind, "text": text[:TEXT_CHARS], "prev_assistant": state["prev"],
                "tools_before": state["tools"], "rejected_before": state["rejected"],
                "errors_before": state["errors"], "api_error_before": state["api_error"],
                "instructions_loaded_at": state["loaded_at"],
                "context_tokens": state["ctx"], "reply_gap_s": gap,
            }
            state.update(tools=0, rejected=0, errors=0, api_error=False)
            sent.add(text)


def latest_session():
    project = re.sub(r"[/.]", "-", os.getcwd())
    files = glob.glob(os.path.join(PROJECTS, project, "*.jsonl"))
    return [max(files, key=os.path.getmtime)] if files else []


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--session", action="append", default=[], help="transcript path (repeatable)")
    p.add_argument("--latest", action="store_true", help="newest transcript of the current directory")
    p.add_argument("--since-days", type=float, help="every main transcript changed in the last N days")
    p.add_argument("--exclude", action="append", default=[], help="transcript path to skip")
    p.add_argument("--summary", action="store_true", help="print counts instead of JSONL")
    a = p.parse_args()

    paths = list(a.session)
    if a.latest:
        paths += latest_session()
    if a.since_days is not None:
        cut = time.time() - a.since_days * 86400
        paths += [f for f in glob.glob(os.path.join(PROJECTS, "*", "*.jsonl")) if os.path.getmtime(f) > cut]
    skip = {os.path.realpath(x) for x in a.exclude}
    paths = [x for x in dict.fromkeys(paths) if os.path.realpath(x) not in skip]
    if not paths:
        sys.exit("no transcript selected")

    counts, sessions, rejected, errors = collections.Counter(), set(), 0, 0
    for path in paths:
        for t in turns_of(path):
            if a.summary:
                counts[t["hint"]] += 1
                sessions.add(t["session"])
                rejected += t["rejected_before"]
                errors += t["errors_before"]
            else:
                print(json.dumps(t, ensure_ascii=False))
    if a.summary:
        print(f"transcripts {len(paths)} sessions {len(sessions)} turns {sum(counts.values())}")
        print(" ".join(f"{k} {v}" for k, v in counts.most_common()))
        print(f"rejected {rejected} tool_errors {errors}")


if __name__ == "__main__":
    main()
