#!/usr/bin/env python3
"""PreToolUse: deny serve.sh and uvicorn that would run from a root checkout instead of a worktree."""
import json
import os
import re
import shlex
import sys

# Colon-separated root checkouts to protect; set ROOT_CHECKOUT_GUARD_ROOTS to your own repos.
ROOTS = tuple(os.path.expanduser(r) for r in os.environ.get("ROOT_CHECKOUT_GUARD_ROOTS", "~/repo").split(":") if r)
SERVERS = {"serve.sh", "uvicorn"}
SHELLS = {"bash", "sh", "zsh"}
WRAPPERS = {"nohup", "env", "exec", "time", "setsid", "timeout", "sudo", "command"} | SHELLS
OPTION_VALUES = {
    "env": {"-u", "--unset", "-C", "--chdir", "-S", "--split-string"},
    "timeout": {"-s", "--signal", "-k", "--kill-after"},
    "sudo": {"-u", "--user", "-g", "--group", "-h", "--host", "-p", "--prompt", "-C", "--close-from",
             "-D", "--chdir", "-R", "--chroot", "-T", "--command-timeout", "-U", "--other-user"},
}


def segments(command):
    """The word lists of each simple command, split on ; & | and newlines outside quotes."""
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|<>\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError:
        return [s.split() for s in re.split(r"&&|\|\||;|\n|\||(?<![<>&])&(?![>&])", command)]
    result = [[]]
    for token in tokens:
        if token and set(token) <= set(";&|\n"):
            result.append([])
        else:
            result[-1].append(token)
    return result


def inside(path, base):
    return path == base or path.startswith(base + "/")


def in_worktrees(path):
    return any(inside(path, r + "/.worktrees") for r in ROOTS)


def root_checkout(path):
    """The root checkout that holds the path outside its worktrees folder, or None."""
    path = os.path.normpath(path)
    return next((r for r in ROOTS if inside(path, r) and not inside(path, r + "/.worktrees")), None)


def server_start(parts):
    """The index of the server word in a command, a shell -c string to check, or None."""
    i = 0
    while i < len(parts):
        name = os.path.basename(parts[i])
        if "=" in parts[i]:
            i += 1
        elif name in WRAPPERS or (name == "uv" and parts[i + 1:i + 2] == ["run"]):
            i += 2 if name == "uv" else 1
            while i < len(parts) and parts[i].startswith("-"):
                if name in SHELLS and parts[i] == "-c":
                    return parts[i + 1] if i + 1 < len(parts) else None
                if name == "command" and parts[i] in ("-v", "-V"):
                    return None
                i += 2 if parts[i] in OPTION_VALUES.get(name, ()) else 1
            if name == "timeout":
                i += 1
        else:
            break
    if i >= len(parts):
        return None
    if os.path.basename(parts[i]) in SERVERS:
        return i
    if os.path.basename(parts[i]).startswith("python"):
        rest = parts[i + 1:]
        for flag, code in zip(rest, rest[1:]):
            if (flag, code) == ("-m", "uvicorn") or (flag == "-c" and "uvicorn.run" in code):
                return i
    return None


def check(command, cwd):
    directory = cwd
    for parts in segments(command):
        if not parts:
            continue
        if parts[0] == "cd" and len(parts) > 1:
            target = os.path.expanduser(parts[1])
            directory = target if os.path.isabs(target) else os.path.join(directory, target)
            continue
        position = server_start(parts)
        if isinstance(position, str):
            place = check(position, directory)
            if place:
                return place
            continue
        if position is None or any(w in ("--help", "-h") for w in parts[position + 1:]):
            continue
        if any(w.startswith("PYTHONPATH=") and in_worktrees(
                   os.path.normpath(os.path.join(directory, w[len("PYTHONPATH="):].split(":")[0])))
               for w in parts[:position]):
            continue
        script = os.path.expanduser(parts[position])
        place = script if os.path.isabs(script) else directory
        if root_checkout(place):
            return place
    return None


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return
    if data.get("tool_name") != "Bash":
        return
    command = (data.get("tool_input") or {}).get("command") or ""
    place = check(command, data.get("cwd") or os.getcwd())
    if place:
        root = root_checkout(place)
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny",
            "permissionDecisionReason": (
                f"Blocked: this would serve from the root checkout {root} ({place}). The root checkout stays "
                "on its base branch and is stale, so the server runs old code. Serve from the task worktree under "
                f"{root}/.worktrees/.")}}))


if __name__ == "__main__":
    main()
