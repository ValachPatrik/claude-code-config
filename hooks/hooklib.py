"""Shared entry for hook gates: `handle(payload, env)` returns a dict or None; `run` is the command-hook wrapper."""
import json
import os
import sys
import time

ENV_KEYS = ("TMPDIR", "CLAUDE_PROJECT_DIR", "CLAUDE_CODE_SESSION_ATTENDED")
DEADLINE = "HOOK_DEADLINE"


def read_payload():
    try:
        data = json.loads(sys.stdin.read())
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def env_from_os():
    return {key: os.environ[key] for key in ENV_KEYS if key in os.environ}


def past_deadline(env):
    deadline = env.get(DEADLINE)
    return deadline is not None and time.monotonic() >= deadline


def load_config(section, defaults):
    """Return `defaults` updated with the `section` object of the hooks config file, if it is valid."""
    path = os.environ.get("CLAUDE_HOOKS_CONFIG") or os.path.join(os.path.expanduser("~"), ".claude", "hooks", "config.json")
    merged = dict(defaults)
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return merged
    part = data.get(section) if isinstance(data, dict) else None
    if isinstance(part, dict):
        merged.update(part)
    return merged


def run(handle):
    out = handle(read_payload(), env_from_os())
    if out is not None:
        print(json.dumps(out))
    sys.exit(0)
