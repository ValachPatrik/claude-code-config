#!/usr/bin/env python3
"""PreToolUse: deny a server command that would run from a root checkout instead of a worktree.

Config section `root_checkout_guard`: server_commands (program names) and server_modules (Python modules for
`python -m <module>` and `<module>.run(` in `python -c`).
"""
import os
import re
import shlex

import hooklib

SIDE_EFFECTS = False
REWRITES = False
FAIL_MODE = "deny"

DEFAULTS = {
    "server_commands": ["serve.sh", "uvicorn", "gunicorn", "hypercorn", "vite"],
    "server_modules": ["uvicorn", "gunicorn", "hypercorn"],
}
SHELLS = {"bash", "sh", "zsh"}
WRAPPERS = {"nohup", "env", "exec", "time", "setsid", "timeout", "sudo", "command"} | SHELLS
OPTION_VALUES = {
    "env": {"-u", "--unset", "-C", "--chdir", "-S", "--split-string"},
    "timeout": {"-s", "--signal", "-k", "--kill-after"},
    "sudo": {"-u", "--user", "-g", "--group", "-h", "--host", "-p", "--prompt", "-C", "--close-from",
             "-D", "--chdir", "-R", "--chroot", "-T", "--command-timeout", "-U", "--other-user"},
}


def cfg():
    return hooklib.load_config("root_checkout_guard", DEFAULTS)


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


def roots():
    """Colon-separated root checkouts to protect; set ROOT_CHECKOUT_GUARD_ROOTS to your own repos."""
    return tuple(os.path.expanduser(r) for r in os.environ.get("ROOT_CHECKOUT_GUARD_ROOTS", "~/repo").split(":") if r)


def inside(path, base):
    return path == base or path.startswith(base + "/")


def in_worktrees(path):
    return any(inside(path, r + "/.worktrees") for r in roots())


def root_checkout(path):
    """The root checkout that holds the path outside its worktrees folder, or None."""
    path = os.path.normpath(path)
    return next((r for r in roots() if inside(path, r) and not inside(path, r + "/.worktrees")), None)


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
    config = cfg()
    if os.path.basename(parts[i]) in config["server_commands"]:
        return i
    if os.path.basename(parts[i]).startswith("python"):
        rest = parts[i + 1:]
        for flag, code in zip(rest, rest[1:]):
            if (flag == "-m" and code in config["server_modules"]) or (
                    flag == "-c" and any(f"{m}.run" in code for m in config["server_modules"])):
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


def handle(payload, env):
    if payload.get("tool_name") != "Bash":
        return None
    command = (payload.get("tool_input") or {}).get("command") or ""
    place = check(command, payload.get("cwd") or ".")
    if place:
        root = root_checkout(place)
        return {"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny",
            "permissionDecisionReason": (
                f"Blocked: this would serve from the root checkout {root} ({place}). The root checkout stays "
                "on its base branch and is stale, so the server runs old code. Serve from the task worktree under "
                f"{root}/.worktrees/.")}}
    return None


def main():
    hooklib.run(handle)


if __name__ == "__main__":
    main()
