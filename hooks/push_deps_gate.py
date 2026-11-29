#!/usr/bin/env python3
"""PreToolUse: deny a push from a repo whose pre-push Prettier hook needs frontend/node_modules it lacks."""
import json
import os
import re
import shlex
import sys

PUSH = re.compile(r"(?:^|[;&|(]\s*|\s)(?:git(?:\s+-C\s+\S+)?\s+push|gh\s+stack\s+submit)\b")
MESSAGE = ("This worktree has no frontend/node_modules, so the pre-push Prettier hook fails "
           "(\"Cannot find package 'prettier-plugin-tailwindcss'\"). Run `pnpm install` in "
           "<worktree>/frontend first, then push.")


def repo_root(path):
    path = os.path.abspath(path)
    while True:
        if os.path.exists(os.path.join(path, ".git")):
            return path
        parent = os.path.dirname(path)
        if parent == path:
            return None
        path = parent


def push_dir(command, cwd):
    try:
        words = shlex.split(command, posix=True)
    except ValueError:
        words = command.split()
    where = cwd
    for i, word in enumerate(words):
        if word == "cd" and i + 1 < len(words):
            target = words[i + 1]
            where = target if os.path.isabs(target) else os.path.join(where, target)
        if word == "-C" and i + 1 < len(words) and i > 0 and words[i - 1] == "git":
            target = words[i + 1]
            return target if os.path.isabs(target) else os.path.join(where, target)
    return where


def needs_install(root):
    frontend = os.path.join(root, "frontend")
    try:
        with open(os.path.join(root, ".pre-commit-config.yaml")) as config:
            uses_prettier = "prettier" in config.read()
    except OSError:
        return False
    return (uses_prettier and os.path.isfile(os.path.join(frontend, "package.json"))
            and not os.path.isdir(os.path.join(frontend, "node_modules")))


def main():
    try:
        data = json.load(sys.stdin)
        command = (data.get("tool_input") or {}).get("command")
        if not isinstance(command, str) or not PUSH.search(command):
            return
        root = repo_root(push_dir(command, data.get("cwd") or os.getcwd()))
        if root and needs_install(root):
            print(json.dumps({"hookSpecificOutput": {
                "hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": MESSAGE}}))
    except Exception:
        return


if __name__ == "__main__":
    main()
