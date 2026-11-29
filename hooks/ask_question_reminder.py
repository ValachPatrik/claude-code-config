#!/usr/bin/env python3
"""PreToolUse: remind Claude to research before it asks the user a question. Adds context, no decision."""
import json
import sys

REMINDER = (
    "Before you ask: name what you checked in main, the open PRs and the docs. "
    "Ask only what research cannot answer: intent, priorities, decisions."
)


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return
    if data.get("tool_name") == "AskUserQuestion":
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": REMINDER}}))


if __name__ == "__main__":
    main()
