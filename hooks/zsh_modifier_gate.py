#!/usr/bin/env python3
"""PreToolUse: deny a Bash command with an unbraced `$name:<letter>`, which zsh reads as a history modifier."""
import re

import hooklib

SIDE_EFFECTS = False
REWRITES = False
FAIL_MODE = "open"

QUOTED_HEREDOC = re.compile(r"<<-?\s*(['\"])(\w+)\1[^\n]*\n.*?^\s*\2$", re.S | re.M)
SINGLE_QUOTED = re.compile(r"'[^']*'")
MODIFIER = re.compile(r"(?<!\\)\$([A-Za-z_][A-Za-z0-9_]*):[A-Za-z]")


def offending(command):
    text = QUOTED_HEREDOC.sub("", command)
    text = SINGLE_QUOTED.sub("''", text)
    return MODIFIER.search(text)


def handle(payload, env):
    if payload.get("tool_name") != "Bash":
        return None
    match = offending((payload.get("tool_input") or {}).get("command") or "")
    if not match:
        return None
    name = match.group(1)
    reason = (f"zsh reads `${name}:` followed by a letter as a modifier (`:r`, `:f`, `:h`, `:t`, `:e`), "
              f"so `{match.group(0)}…` loses its text. Write `${{{name}}}:` instead.")
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                   "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}


def main():
    hooklib.run(handle)


if __name__ == "__main__":
    main()
