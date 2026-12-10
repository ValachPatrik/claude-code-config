#!/usr/bin/env python3
"""PreToolUse: deny an app CLI command without --production whose profile env file names the production DB.

Set PROD_DB_GUARD_CLI to the CLI name (default `app`) and PROD_DB_GUARD_HOST to the production database host.
With no host set, the guard does nothing. Config section `prod_db_guard`: env_subdirs, a list of folders in the
working directory that can also hold the env files (default none).
"""
import os
import re
import shlex

import hooklib

SIDE_EFFECTS = False
REWRITES = False
FAIL_MODE = "deny"

CLI_ENV = "PROD_DB_GUARD_CLI"
HOST_ENV = "PROD_DB_GUARD_HOST"
SUBCOMMANDS_WITH_PROFILE_ARG = {"report"}


def env_subdirs():
    return hooklib.load_config("prod_db_guard", {"env_subdirs": []})["env_subdirs"]


def segments(command):
    return [s.strip() for s in re.split(r"&&|\|\||;|\n|\|", command) if s.strip()]


def words(segment):
    try:
        return shlex.split(segment)
    except ValueError:
        return segment.split()


def cli_name():
    return os.environ.get(CLI_ENV) or "app"


def prod_host():
    return os.environ.get(HOST_ENV) or ""


def is_cli(word):
    return os.path.basename(word) == cli_name()


def cli_profiles(args):
    """Profile names a CLI invocation names, or None when it runs with --production."""
    if "--production" in args:
        return None
    profiles = []
    for i, arg in enumerate(args):
        if arg == "--profile" and i + 1 < len(args):
            profiles.append(args[i + 1])
        elif arg.startswith("--profile="):
            profiles.append(arg.split("=", 1)[1])
        elif arg in SUBCOMMANDS_WITH_PROFILE_ARG and i + 1 < len(args) and not args[i + 1].startswith("-"):
            profiles.append(args[i + 1])
    return profiles


def env_files(directory, profile):
    name = f".env.{profile}"
    return [os.path.join(directory, name)] + [os.path.join(directory, sub, name) for sub in env_subdirs()]


def production_keys(path):
    keys = []
    try:
        with open(path) as handle:
            for line in handle:
                key, _, value = line.partition("=")
                if prod_host() in value:
                    keys.append(key.strip())
    except OSError:
        return []
    return keys


def check(command, cwd):
    directory = cwd
    for segment in segments(command):
        parts = words(segment)
        if not parts:
            continue
        if parts[0] == "cd" and len(parts) > 1:
            target = os.path.expanduser(parts[1])
            directory = target if os.path.isabs(target) else os.path.join(directory, target)
            continue
        position = next((i for i, w in enumerate(parts) if "=" not in w), None)
        if position is None or not is_cli(parts[position]):
            continue
        profiles = cli_profiles(parts[position + 1:])
        for profile in profiles or []:
            for path in env_files(directory, profile):
                keys = production_keys(path)
                if keys:
                    return path, keys
    return None


def handle(payload, env):
    if payload.get("tool_name") != "Bash":
        return None
    if not prod_host():
        return None
    command = (payload.get("tool_input") or {}).get("command") or ""
    found = check(command, payload.get("cwd") or ".")
    if found:
        path, keys = found
        return {"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny",
            "permissionDecisionReason": (
                f"Blocked: {path} sets {', '.join(keys)} to {prod_host()} (production), and the {cli_name()} "
                "command has no --production. This would write to production. Load the dev env file, "
                f"or ask the user and use `{cli_name()} --production` for an approved production command.")}}
    return None


def main():
    hooklib.run(handle)


if __name__ == "__main__":
    main()
