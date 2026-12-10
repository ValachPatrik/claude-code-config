#!/usr/bin/env python3
"""PreToolUse: deny `sed -n 'N,Mp' file` when the same file was a grep or rg target a moment ago."""
import json
import os
import re
import shlex

import hooklib

SIDE_EFFECTS = False
REWRITES = False
FAIL_MODE = "open"

TAIL_BYTES = 512 * 1024
RECENT_CALLS = 3
MAX_COMMAND_LEN = 100_000
MESSAGE = ("Do not run grep and then `sed -n` on the same file. To read the lines around a match, "
           "use one `grep -n -B<n> -A<n>` call, or the Read tool with offset and limit.")
OPERATORS = set(";&|()\n")
SED_ADDRESS = re.compile(r"^\d+(,\d+)?p$")
GREPS = {"grep", "egrep", "fgrep", "rg"}


HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n.*?^\s*\2$", re.S | re.M)


def segments(command):
    command = HEREDOC.sub(lambda m: m.group(0).split("\n", 1)[0], command)
    lex = shlex.shlex(command, posix=True, punctuation_chars=";&|()\n")
    lex.whitespace = " \t\r"
    lex.whitespace_split = True
    try:
        tokens = list(lex)
    except ValueError:
        tokens = command.split()
    result, current = [], []
    for token in tokens:
        if token and set(token) <= OPERATORS:
            if current:
                result.append((current, token))
            current = []
        else:
            current.append(token)
    if current:
        result.append((current, ""))
    return result


def walk(command, cwd):
    """Each segment with the directory it runs in, after any `cd` earlier in the command."""
    cwd = cwd or ""
    for words, operator in segments(command):
        if words[0] == "cd" and len(words) == 2:
            cwd = resolve(words[1], cwd)
        yield words, operator, cwd


def grep_targets(command, cwd):
    found = []
    for words, _, here in walk(command, cwd):
        found.extend((t, here) for t in grep_words(words))
    return found


GREP_VALUE_OPTIONS = {"-A", "-B", "-C", "-m", "-d", "-D", "-g", "-t", "-T", "-j", "-M", "--max-count", "--glob",
                      "--type", "--type-not", "--context", "--after-context", "--before-context"}
PATTERN_OPTIONS = {"-e", "-f", "--regexp", "--file"}


def grep_words(words):
    """The files a grep or rg reads: its operands without the pattern, unless `-e` or `-f` gives the pattern."""
    if os.path.basename(words[0]) not in GREPS:
        return []
    operands, skip, has_pattern = [], False, False
    for word in words[1:]:
        if skip:
            skip = False
        elif word in PATTERN_OPTIONS or word.startswith(("--regexp=", "--file=")):
            has_pattern = True
            skip = word in PATTERN_OPTIONS
        elif word in GREP_VALUE_OPTIONS:
            skip = True
        elif not word.startswith("-"):
            operands.append(word)
    return operands if has_pattern else operands[1:]


REDIRECT = re.compile(r"^(1|&)?>")


def sed_words(words):
    """Files read by `sed -n '<N>[,<M>]p' file` whose output is not redirected to a file."""
    args = words[1:]
    if os.path.basename(words[0]) != "sed" or "-n" not in args or any(REDIRECT.match(w) for w in args):
        return []
    rest = [w for w in args if w != "-n"]
    if len(rest) >= 2 and SED_ADDRESS.match(rest[0]):
        return [w for w in rest[1:] if not w.startswith("-")]
    return []


def violates(command, cwd, prior):
    """True when a sed range read in the command targets a file grepped before it (earlier calls or earlier segments)."""
    targets = [(t, c) for t, c in prior]
    piped = False
    for words, operator, here in walk(command, cwd):
        for sed_file in [] if piped else sed_words(words):
            if any(resolve(sed_file, here) == resolve(t, c) for t, c in targets):
                return True
        targets.extend((t, here) for t in grep_words(words))
        piped = operator == "|"
    return False


def resolve(path, cwd):
    return os.path.normpath(os.path.join(cwd or "", os.path.expanduser(path)))


def recent_calls(transcript_path):
    with open(transcript_path, "rb") as handle:
        handle.seek(0, os.SEEK_END)
        end = handle.tell()
        handle.seek(max(0, end - TAIL_BYTES))
        data = handle.read()
    calls = []
    for raw in data.split(b"\n"):
        if b'"tool_use"' not in raw:
            continue
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        if entry.get("isSidechain"):
            continue
        content = (entry.get("message") or {}).get("content")
        for block in content if isinstance(content, list) else []:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                calls.append((block.get("name"), block.get("input") or {}, entry.get("cwd") or ""))
    return calls


def targets_of(call):
    name, tool_input, cwd = call
    if name == "Bash":
        return grep_targets(tool_input.get("command") or "", cwd)
    if name == "Grep" and tool_input.get("path"):
        return [(tool_input["path"], cwd)]
    return []


def handle(payload, env):
    try:
        command = (payload.get("tool_input") or {}).get("command") or ""
        if payload.get("tool_name") != "Bash" or len(command) > MAX_COMMAND_LEN or "sed" not in command:
            return None
        cwd = payload.get("cwd") or ""
        prior = []
        if payload.get("transcript_path"):
            calls = recent_calls(payload["transcript_path"])
            if calls and calls[-1][0] == "Bash" and calls[-1][1].get("command") == command:
                calls.pop()
            for call in calls[-RECENT_CALLS:]:
                prior.extend(targets_of(call))
        if violates(command, cwd, prior):
            return {"hookSpecificOutput": {
                "hookEventName": "PreToolUse", "permissionDecision": "deny",
                "permissionDecisionReason": MESSAGE}}
    except Exception:
        return None
    return None


def main():
    hooklib.run(handle)


if __name__ == "__main__":
    main()
