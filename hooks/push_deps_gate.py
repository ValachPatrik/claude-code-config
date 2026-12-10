#!/usr/bin/env python3
"""PreToolUse: before a push from a repo whose pre-push hook needs a dependency folder it lacks, add the install.

Config section `push_deps_gate`; the gate is off until app_dir, deps_dir and install_command are set.
Keys: app_dir (folder in the repo root), deps_dir (folder the hook needs inside app_dir), install_command (run in
app_dir), manifest_file (optional: a file that must exist in app_dir), hook_marker (optional: text that must
appear in .pre-commit-config.yaml).
"""
import os
import re
import shlex

import hooklib

SIDE_EFFECTS = False
REWRITES = True
FAIL_MODE = "open"

PUSH = re.compile(r"(?:^|[;&|(]\s*|\s)(?:git(?:\s+-C\s+\S+)?\s+push|gh\s+stack\s+submit)\b")
MIN_TIMEOUT_MS = 600000
DEFAULTS = {"app_dir": "", "deps_dir": "", "install_command": "", "manifest_file": "", "hook_marker": ""}


def cfg():
    return hooklib.load_config("push_deps_gate", DEFAULTS)


def note(config):
    return (f"This worktree has no {config['app_dir']}/{config['deps_dir']}, and the pre-push hook needs it. "
            f"The gate added `{config['install_command']}` in <worktree>/{config['app_dir']} as the first line "
            "of the command.")


def install_line(root, config):
    return f"(cd {shlex.quote(os.path.join(root, config['app_dir']))} && {config['install_command']}) || exit 1"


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


def needs_install(root, config):
    app = os.path.join(root, config["app_dir"])
    if config["hook_marker"]:
        try:
            with open(os.path.join(root, ".pre-commit-config.yaml")) as handle:
                if config["hook_marker"] not in handle.read():
                    return False
        except OSError:
            return False
    manifest = config["manifest_file"]
    return (not manifest or os.path.isfile(os.path.join(app, manifest))) \
        and not os.path.isdir(os.path.join(app, config["deps_dir"]))


def handle(payload, env):
    try:
        config = cfg()
        if not (config["app_dir"] and config["deps_dir"] and config["install_command"]):
            return None
        command = (payload.get("tool_input") or {}).get("command")
        if not isinstance(command, str) or not PUSH.search(command):
            return None
        root = repo_root(push_dir(command, payload.get("cwd") or "."))
        if root and needs_install(root, config):
            line = install_line(root, config)
            if line in command:
                return None
            updated = dict(payload["tool_input"], command=f"{line}\n{command}")
            timeout = updated.get("timeout")
            if not isinstance(timeout, int) or timeout < MIN_TIMEOUT_MS:
                updated["timeout"] = MIN_TIMEOUT_MS
            return {"hookSpecificOutput": {
                "hookEventName": "PreToolUse", "updatedInput": updated, "additionalContext": note(config)}}
    except Exception:
        return None
    return None


def main():
    hooklib.run(handle)


if __name__ == "__main__":
    main()
