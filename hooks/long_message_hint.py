#!/usr/bin/env python3
"""UserPromptSubmit: nudge when the last message of the previous turn had more than 15 non-empty lines."""
import json
import os
import re

import hooklib

SIDE_EFFECTS = False
REWRITES = False
FAIL_MODE = "open"

LIMIT = 15
TAIL = 512 * 1024
DETAIL = re.compile(r"\b(detail|details|detailed|explain|full|in[- ]depth|show me all)\b", re.I)


def tail_entries(path):
    with open(path, "rb") as handle:
        handle.seek(0, os.SEEK_END)
        size = handle.tell()
        handle.seek(max(0, size - TAIL))
        raw = handle.read()
    parts = raw.split(b"\n")
    if size > TAIL:
        parts = parts[1:]
    entries = []
    for part in parts:
        if not part.strip():
            continue
        try:
            entry = json.loads(part)
        except ValueError:
            continue
        if entry.get("type") in ("user", "assistant") and not entry.get("isSidechain"):
            entries.append(entry)
    return entries


def blocks(entry):
    content = (entry.get("message") or {}).get("content")
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [b for b in content or [] if isinstance(b, dict)]


def is_human(entry):
    if entry.get("type") != "user" or entry.get("isMeta"):
        return False
    if (entry.get("origin") or {}).get("kind", "human") != "human":
        return False
    return not any(b.get("type") == "tool_result" for b in blocks(entry))


def prompt_text(entry):
    return " ".join(b.get("text", "") for b in blocks(entry) if b.get("type") == "text")


def last_message(entries):
    """Return (text, prompt that started that turn) of the last assistant text after the last tool call."""
    i = len(entries) - 1
    while i >= 0 and is_human(entries[i]):
        i -= 1
    texts = []
    while i >= 0:
        entry = entries[i]
        if is_human(entry):
            break
        kinds = {b.get("type") for b in blocks(entry)}
        if entry["type"] == "assistant" and "text" in kinds and not texts:
            texts.append("\n".join(b.get("text", "") for b in blocks(entry) if b.get("type") == "text"))
        elif texts and entry["type"] == "assistant" and kinds <= {"text"}:
            texts.insert(0, "\n".join(b.get("text", "") for b in blocks(entry)))
        elif kinds & {"tool_use", "tool_result"}:
            if texts:
                break
        i -= 1
    prompt = ""
    while i >= 0:
        if is_human(entries[i]):
            prompt = prompt_text(entries[i])
            break
        i -= 1
    return "\n".join(texts), prompt


def handle(data, env):
    try:
        if data.get("agent_id") or not data.get("transcript_path"):
            return None
        message, prompt = last_message(tail_entries(data["transcript_path"]))
        count = sum(1 for line in message.splitlines() if line.strip())
        if count <= LIMIT or DETAIL.search(prompt):
            return None
        return {"hookSpecificOutput": {
            "hookEventName": data.get("hook_event_name", "UserPromptSubmit"),
            "additionalContext": (
                f"Length hint: your last message had {count} lines. The limit is {LIMIT} lines "
                "(CLAUDE.md, Messages to me). Put detail in a file and give its path."),
        }}
    except Exception:
        return None


def main():
    hooklib.run(handle)


if __name__ == "__main__":
    main()
