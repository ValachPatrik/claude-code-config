#!/usr/bin/env python3
"""UserPromptSubmit and PostToolUse: propose a handover each time the main session's context passes another 100k from 300k."""
import json
import os
import threading

import hooklib

SIDE_EFFECTS = True
REWRITES = False
FAIL_MODE = "open"

STATE_LOCK = threading.Lock()
THRESHOLD = 300_000
STEP = 100_000
CHUNK = 1 << 20
MAX_SCAN = 64 << 20


def last_context(path):
    with open(path, "rb") as handle:
        handle.seek(0, os.SEEK_END)
        end = handle.tell()
        pos, tail = end, b""
        while pos > 0 and end - pos < MAX_SCAN:
            step = min(CHUNK, pos)
            pos -= step
            handle.seek(pos)
            lines = (handle.read(step) + tail).split(b"\n")
            tail = lines.pop(0) if pos > 0 else b""
            for line in reversed(lines):
                if b'"assistant"' not in line or b'"usage"' not in line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if entry.get("type") != "assistant" or entry.get("isSidechain"):
                    continue
                usage = (entry.get("message") or {}).get("usage")
                if usage:
                    return sum(usage.get(k) or 0 for k in
                               ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
    return None


def handle(data, env):
    try:
        if data.get("agent_id") or not data.get("transcript_path"):
            return None
        context = last_context(data["transcript_path"])
        if context is None:
            return None
        step = context // STEP
        state_dir = os.environ.get("CONTEXT_HINT_STATE") or os.path.join(env.get("TMPDIR", "/tmp"), "claude-context-hint")
        os.makedirs(state_dir, exist_ok=True)
        state = os.path.join(state_dir, data.get("session_id", "nosession"))
        with STATE_LOCK:
            try:
                with open(state) as handle_file:
                    last = int(handle_file.read().strip() or 0)
            except (OSError, ValueError):
                last = 0
            if hooklib.past_deadline(env):
                return None
            with open(state, "w") as handle_file:
                handle_file.write(str(step))
        if context < THRESHOLD or step <= last:
            return None
        return {"hookSpecificOutput": {
            "hookEventName": data.get("hook_event_name", "UserPromptSubmit"),
            "additionalContext": (
                f"Context hint: this session's context is {context // 1000}k tokens (hand-over threshold "
                f"{THRESHOLD // 1000}k). Finish the current step, push, then invoke the `handover` skill. "
                "Do not ask. If the user already said to continue in this session, continue."),
        }}
    except Exception:
        return None


def main():
    hooklib.run(handle)


if __name__ == "__main__":
    main()
