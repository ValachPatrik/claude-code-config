#!/usr/bin/env python3
"""PreToolUse: deny foreground polling of CI with `gh pr checks` in the main session."""
import json
import os
import re
import shlex
import tempfile
import threading
import time

import hooklib

SIDE_EFFECTS = True
REWRITES = False
FAIL_MODE = "open"

STATE_LOCK = threading.Lock()
WINDOW_SECONDS = 600
MAX_COMMAND_LEN = 100_000
MESSAGE = ("Watch CI with one background call: run `gh pr checks <n> --watch` with run_in_background, "
           "and read the result once when it exits. A second foreground check of the same PR within 10 minutes is denied.")
OPERATORS = set(";&|()")
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
PREFIXES = {"time", "nohup", "exec", "command", "then", "do", "else", "if", "while", "until", "!", "{"}


def segments(command):
    lex = shlex.shlex(command, posix=True, punctuation_chars=";&|()\n")
    lex.whitespace = " \t\r"
    lex.whitespace_split = True
    try:
        tokens = list(lex)
    except ValueError:
        tokens = command.split()
    result, current = [], []
    for token in tokens:
        if token and set(token) <= OPERATORS | {"\n"}:
            if current:
                result.append(current)
            current = []
        else:
            current.append(token)
    if current:
        result.append(current)
    return result


SHELLS = {"sh", "bash", "zsh", "dash"}
WRAPPERS = {"env": {"-u", "-C"}, "timeout": {"-s", "-k"}, "gtimeout": {"-s", "-k"}, "nice": {"-n"}, "sudo": {"-u", "-g"}}
WRAPPER_WORDS = {"timeout": 1, "gtimeout": 1}
VALUE_FLAGS = {"-R", "--repo", "-i", "--interval", "--json", "-q", "--jq", "-t", "--template"}
ROOT_VALUE_FLAGS = {"-R", "--repo"}


def strip_prefix(words):
    i = 0
    while i < len(words):
        name = os.path.basename(words[i])
        if ASSIGNMENT.match(words[i]) or words[i] in PREFIXES:
            i += 1
        elif name in WRAPPERS:
            i += 1
            while i < len(words) and words[i].startswith("-") and len(words[i]) > 1:
                i += 2 if words[i] in WRAPPERS[name] else 1
            while i < len(words) and ASSIGNMENT.match(words[i]):
                i += 1
            i += WRAPPER_WORDS.get(name, 0)
        else:
            break
    return words[i:]


def shell_inner(words):
    if not words or os.path.basename(words[0]) not in SHELLS:
        return None
    for i, word in enumerate(words[1:], 1):
        if not word.startswith("-"):
            return None
        if "c" in word[1:] and not word.startswith("--"):
            return words[i + 1] if i + 1 < len(words) else None
    return None


def simple_commands(command, depth=0):
    for words in segments(command):
        words = strip_prefix(words)
        inner = shell_inner(words)
        if inner is not None and depth < 3:
            yield from simple_commands(inner, depth + 1)
        elif words:
            yield words


def checks_call(words):
    """(is_watch, key) for a `gh pr checks` command, else None. The key is repo plus PR number."""
    if os.path.basename(words[0]) != "gh":
        return None
    repo, positional, i = "", [], 1
    while i < len(words):
        word = words[i]
        if word.split("=", 1)[0] in VALUE_FLAGS:
            name, eq, value = word.partition("=")
            if not eq:
                i += 1
                value = words[i] if i < len(words) else ""
            if name in ROOT_VALUE_FLAGS:
                repo = value
        elif not word.startswith("-"):
            positional.append(word)
        i += 1
    if positional[:2] != ["pr", "checks"]:
        return None
    flags = words[1:]
    watch = any(w == "-w" or w == "--watch" or w.startswith("--watch=") for w in flags)
    return watch, repo + "#" + (positional[2] if len(positional) > 2 else "")


def state_path(session, env):
    base = os.environ.get("CI_POLL_GATE_STATE_DIR") or os.path.join(
        env.get("TMPDIR") or tempfile.gettempdir(), "ci_poll_gate")
    os.makedirs(base, exist_ok=True)
    return os.path.join(base, re.sub(r"[^A-Za-z0-9_.-]", "_", session) + ".json")


def load(path):
    try:
        with open(path) as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def deny():
    return {"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": MESSAGE}}


def handle(payload, env):
    try:
        if not isinstance(payload, dict) or payload.get("agent_id") or payload.get("agent_type"):
            return None
        tool_input = payload.get("tool_input")
        command = tool_input.get("command") if isinstance(tool_input, dict) else None
        if not isinstance(command, str) or len(command) > MAX_COMMAND_LEN or tool_input.get("run_in_background") is True:
            return None
        calls = [c for c in map(checks_call, simple_commands(command)) if c]
        if not calls:
            return None
        if any(watch for watch, _ in calls):
            return deny()
        session = payload.get("session_id")
        path = state_path(session if isinstance(session, str) else "", env)
        now = float(os.environ.get("CI_POLL_GATE_NOW") or time.time())
        blocked = False
        with STATE_LOCK:
            seen = load(path)
            for _, pr in calls:
                last = seen.get(pr)
                if isinstance(last, (int, float)) and now - last < WINDOW_SECONDS:
                    blocked = True
                else:
                    seen[pr] = now
            if hooklib.past_deadline(env):
                return None
            with open(path, "w") as handle_file:
                json.dump(seen, handle_file)
        if blocked:
            return deny()
    except Exception:
        return None
    return None


def main():
    hooklib.run(handle)


if __name__ == "__main__":
    main()
