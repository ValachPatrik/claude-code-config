#!/usr/bin/env python3
"""PreToolUse on mcp__linear__save_issue: deny a new issue that has no assignee, except a QA issue."""
import json
import re

import hooklib

SIDE_EFFECTS = False
REWRITES = False
FAIL_MODE = "open"

MESSAGE = ('Linear assignee: a new issue is assigned to the user by default. Send the call again with '
           'assignee "me", or with the person the user named. A QA issue (label "QA") gets no assignee. '
           'An issue that is filed and not started may set assignee null with state "Backlog".')
QA_TITLE = re.compile(r"^\s*QA\b", re.I)


def labels_of(value):
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError:
            parsed = value.split(",")
        value = parsed if isinstance(parsed, list) else [parsed]
    return [str(item).strip().lower() for item in value] if isinstance(value, list) else []


def is_qa(tool_input):
    labels = labels_of(tool_input.get("labels")) + labels_of(tool_input.get("addLabels"))
    return "qa" in labels or bool(QA_TITLE.search(str(tool_input.get("title") or "")))


def handle(data, env):
    try:
        if not isinstance(data, dict) or data.get("tool_name") != "mcp__linear__save_issue":
            return None
        tool_input = data.get("tool_input")
        if not isinstance(tool_input, dict) or tool_input.get("id") or tool_input.get("assignee"):
            return None
        if "assignee" in tool_input and tool_input["assignee"] is None \
                and str(tool_input.get("state") or "").strip().lower() == "backlog":
            return None
        if is_qa(tool_input):
            return None
        return {"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": MESSAGE}}
    except Exception:
        return None


def main():
    hooklib.run(handle)


if __name__ == "__main__":
    main()
