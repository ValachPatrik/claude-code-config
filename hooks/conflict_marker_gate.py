#!/usr/bin/env python3
"""PreToolUse: deny `git commit` or `git <cherry-pick|rebase|merge|revert|am> --continue`
while a changed, staged or unmerged file still holds a conflict marker."""
import os
import re
import shlex
import subprocess

import hooklib

SIDE_EFFECTS = False
REWRITES = False
FAIL_MODE = "deny"
TIME_LIMIT = 6

CONTINUED = {"cherry-pick", "rebase", "merge", "revert", "am"}
SEPARATORS = re.compile(r"&&|\|\||[;|\n]")
ASSIGNMENT = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)")
VARIABLE = re.compile(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?")
MARKER = re.compile(rb"^(<<<<<<<|>>>>>>>)( |$)", re.MULTILINE)
MAX_BYTES = 2_000_000
TIMEOUT = 5


def git(directory, *args):
    try:
        result = subprocess.run(["git", "-C", directory, *args], capture_output=True, text=True, timeout=TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.splitlines() if result.returncode == 0 else None


def expand(word, variables):
    expanded = VARIABLE.sub(lambda m: variables.get(m.group(1), m.group(0)), word)
    return None if "$" in expanded else os.path.expanduser(expanded)


def targets(command, cwd):
    """Repo directories of the git commands that would record a commit."""
    variables, found = {}, []
    for segment in SEPARATORS.split(command):
        try:
            words = shlex.split(segment)
        except ValueError:
            continue
        while words and ASSIGNMENT.fullmatch(words[0]):
            name, value = ASSIGNMENT.fullmatch(words[0]).groups()
            variables[name] = expand(value, variables) or value
            words = words[1:]
        if not words or words[0] != "git":
            continue
        directory, rest = cwd, words[1:]
        while rest and rest[0].startswith("-"):
            if rest[0] in ("-C", "-c") and len(rest) > 1:
                if rest[0] == "-C":
                    path = expand(rest[1], variables)
                    directory = None if path is None else os.path.join(directory or cwd, path)
                rest = rest[2:]
            else:
                rest = rest[1:]
        if not rest or directory is None:
            continue
        if rest[0] == "commit" or (rest[0] in CONTINUED and "--continue" in rest[1:]):
            found.append(directory)
    return found


def marked_files(directory):
    root = git(directory, "rev-parse", "--show-toplevel")
    if not root:
        return []
    names = set()
    for args in (("diff", "--name-only", "--diff-filter=U"), ("diff", "--cached", "--name-only"), ("diff", "--name-only")):
        names.update(git(directory, *args) or [])
    marked = []
    for name in sorted(names):
        path = os.path.join(root[0], name)
        try:
            if not os.path.isfile(path) or os.path.getsize(path) > MAX_BYTES:
                continue
            with open(path, "rb") as handle:
                if MARKER.search(handle.read()):
                    marked.append(name)
        except OSError:
            continue
    return marked


def handle(payload, env):
    if payload.get("tool_name") != "Bash":
        return None
    command = (payload.get("tool_input") or {}).get("command") or ""
    cwd = payload.get("cwd") or "."
    marked = []
    for directory in targets(command, cwd):
        marked.extend(marked_files(directory))
    if marked:
        return {"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny",
            "permissionDecisionReason": (
                "Conflict markers are still in: " + ", ".join(marked[:10])
                + ". Resolve them (check the Edit succeeded) before you commit or continue."
            ),
        }}
    return None


def main():
    hooklib.run(handle)


if __name__ == "__main__":
    main()
