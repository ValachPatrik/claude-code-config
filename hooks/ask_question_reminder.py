#!/usr/bin/env python3
"""PreToolUse: remind Claude to research before it asks the user a question. Adds context, no decision."""
import hooklib

SIDE_EFFECTS = False
REWRITES = False
FAIL_MODE = "open"

REMINDER = (
    "Before you ask: name what you checked in main, the open PRs and the docs. "
    "Ask only what research cannot answer: intent, priorities, decisions."
)


def handle(payload, env):
    if isinstance(payload, dict) and payload.get("tool_name") == "AskUserQuestion":
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": REMINDER}}
    return None


def main():
    hooklib.run(handle)


if __name__ == "__main__":
    main()
