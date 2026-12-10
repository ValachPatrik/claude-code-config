#!/usr/bin/env python3
"""PreToolUse: allow `git push --force-with-lease` to my own branches, never to main, production or a tag.

The command must match a strict allowlist. Anything else gets no output, so the normal permission flow applies.
"""
import os
import re
import subprocess

import hooklib

SIDE_EFFECTS = False
REWRITES = False
FAIL_MODE = "open"

PROTECTED = {"main", "production"}
EXTRA_PROTECTED = "FORCE_PUSH_PROTECTED"  # comma-separated shared base branches, for example "dev,release"
REF_PREFIXES = {"refs", "heads", "tags", "remotes"}
SAFE_CHARS = re.compile(r"[A-Za-z0-9 ._/:=,%+-]*")
REMOTE = re.compile(r"[A-Za-z0-9._-]+")
BRANCH = re.compile(r"[A-Za-z0-9._/,-]+")
SHA = re.compile(r"[0-9a-f]{4,64}")
TIMEOUT = 5


def git(directory, *args):
    """(returncode, stdout) of a git call, or None when it cannot run."""
    try:
        result = subprocess.run(["git", "-C", directory, *args], capture_output=True, text=True, timeout=TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.returncode, result.stdout.strip()


def branch_ok(name):
    if not BRANCH.fullmatch(name) or name in ("HEAD", "@") or name.startswith(("-", "/")) or name.endswith("/"):
        return False
    segments = name.split("/")
    if any(not s or s.startswith(".") or s.endswith(".lock") for s in segments) or ".." in name:
        return False
    extra = {b.strip() for b in os.environ.get(EXTRA_PROTECTED, "").split(",") if b.strip()}
    return segments[0] not in REF_PREFIXES and segments[-1] not in PROTECTED | extra


def missing(directory, ref):
    """True when ref does not exist, False when it does, None on a git error."""
    result = git(directory, "rev-parse", "--verify", "--quiet", ref)
    if result is None or result[0] not in (0, 1):
        return None
    return result[0] == 1


def current_branch(directory):
    result = git(directory, "rev-parse", "--abbrev-ref", "HEAD")
    return result[1] if result and result[0] == 0 and result[1] else None


def default_push_is_current(directory, remote):
    push_default = git(directory, "config", "--get", "push.default")
    remote_push = git(directory, "config", "--get-all", f"remote.{remote}.push")
    if push_default is None or remote_push is None or remote_push[0] != 1:
        return False
    return push_default[0] == 1 or (push_default[0] == 0 and push_default[1] in ("simple", "current"))


def mine(directory, remote, dst):
    """True when the remote branch does not exist yet or its tip is my commit."""
    absent = missing(directory, f"refs/remotes/{remote}/{dst}")
    if absent is None:
        return False
    if absent:
        return True
    author = git(directory, "log", "-1", "--format=%ae", f"refs/remotes/{remote}/{dst}")
    me = git(directory, "config", "user.email")
    return bool(author and me and author[0] == 0 and me[0] == 0 and me[1] and author[1] == me[1])


def lease_ok(value):
    name, colon, sha = value.partition(":")
    return branch_ok(name) and (not colon or bool(SHA.fullmatch(sha)))


def pairs(refspecs, directory, remote):
    """(src, dst) of each refspec, or None when one is out of scope."""
    if not refspecs:
        return [("HEAD", "HEAD")] if default_push_is_current(directory, remote) else None
    result = []
    for spec in refspecs:
        if spec.startswith("+") or spec.count(":") > 1:
            return None
        src, colon, dst = spec.partition(":")
        result.append((src, dst if colon else src))
    return result


def allowed(src, dst, directory, remote):
    if not src or not dst:
        return False
    if dst == "HEAD":
        dst = current_branch(directory)
    if not dst or not branch_ok(dst):
        return False
    if src != "HEAD":
        if src.startswith("tags/") or (src.startswith("refs/") and not src.startswith("refs/heads/")):
            return False
        if missing(directory, f"refs/tags/{src}") is not True:
            return False
    return missing(directory, f"refs/tags/{dst}") is True and mine(directory, remote, dst)


def decide(command, cwd):
    if not SAFE_CHARS.fullmatch(command):
        return False
    parts = [p for p in command.split(" ") if p]
    directory = cwd
    if parts[:2] == ["git", "-C"] and len(parts) > 2:
        directory = os.path.join(cwd, parts[2])
        parts = ["git"] + parts[3:]
    if parts[:2] != ["git", "push"]:
        return False
    lease = False
    positional = []
    for arg in parts[2:]:
        if arg == "--force-with-lease":
            lease = True
        elif arg.startswith("--force-with-lease="):
            if not lease_ok(arg.split("=", 1)[1]):
                return False
            lease = True
        elif arg in ("-u", "--set-upstream"):
            continue
        elif arg.startswith("-"):
            return False
        else:
            positional.append(arg)
    if not lease or not positional or not REMOTE.fullmatch(positional[0]):
        return False
    remote = positional[0]
    found = pairs(positional[1:], directory, remote)
    return bool(found) and all(allowed(src, dst, directory, remote) for src, dst in found)


def handle(payload, env):
    if payload.get("tool_name") != "Bash":
        return None
    command = (payload.get("tool_input") or {}).get("command") or ""
    if decide(command, payload.get("cwd") or "."):
        return {"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "allow",
            "permissionDecisionReason": "git push --force-with-lease to my own branch, not main, production or a tag."}}
    return None


def main():
    hooklib.run(handle)


if __name__ == "__main__":
    main()
