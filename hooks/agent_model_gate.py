#!/usr/bin/env python3
"""PreToolUse: set or ask for a cheaper model on an opus or fable Agent call whose description reads as cheap work."""
import fcntl
import hashlib
import json
import os
import re
import sys
import tempfile

EXPENSIVE = re.compile(r"opus|fable", re.I)
INHERITING_TYPES = {None, "", "general-purpose", "claude"}
TRANSCRIPT_TAIL = 262_144
JUDGEMENT = re.compile(r"\b(implement\w*|fix|fixes|fixed|fixing|review\w*|re-review|adversar\w*|design|designs|resolve\w*"
                       r"|conflicts?|reconcil\w*|why|debug\w*|cause)\b", re.I)
PR_TEXT = re.compile(r"\bpr\b[^,;]{0,20}?\b(descriptions?|body|bodies)\b", re.I)
BROWSER = re.compile(r"\b(browser|screenshots?|chrome)\b", re.I)
IMPLEMENTER = re.compile(r"^\s*(([A-Z]+-\d+|task\s+\w+|pr\s?\d+):?\s*)?(implement|implements|implementing|fix|fixes|fixing)\b",
                         re.I)
IMPLEMENTER_WORD = re.compile(r"\bimplementers?\b|\bfix (round|wave)s?\b", re.I)
NOT_IMPLEMENTER = re.compile(r"review|adversar|design|spec\b|check|audit|blueprint|plan\b", re.I)
NON_AUTO_MODES = {"default", "acceptEdits", "bypassPermissions", "dontAsk", "plan"}
# Outside auto mode only: there the server classifier denies a call whose input a hook changed.
REWRITE_ROLES = {"git chore", "browser"}
ROLES = [
    ("git chore", "sonnet", "", re.compile(r"\b(rebase|restack|cherry-pick)|\bopen\b.*\bstack\b", re.I)),
    ("browser", "sonnet", "", BROWSER),
    ("explore", "haiku", ' (or "sonnet" for a wide sweep)',
     re.compile(r"^\s*([A-Z]+-\d+:\s*)?(find|search|explore|locate|look for|look up|grep)\b", re.I)),
]
PR_ROLE = ("PR description", "haiku",
           ' (or "sonnet" for a PR over about 100 diff lines, a design PR or a migration)')
MESSAGE = ('Model check: "{description}" reads as {role} work, and the CLAUDE.md "Subagents" section gives '
           '{recommended} for it, not {model}. Send the Agent call again with model "{recommended}"{hint}. '
           "If the work needs {model} (judgement, a conflict, a design decision), send the same call again "
           "unchanged; it then passes.")
IMPLEMENTER_MESSAGE = ('Model check: "{description}" reads as implementation work on {model}. The CLAUDE.md '
                       '"Subagents" section gives sonnet for a straightforward, well-specified task; opus for a hard '
                       'task or one that needs design decisions. For a straightforward task, send the Agent call again '
                       'with model "sonnet". To keep {model}, send the same call again unchanged; it then passes.')
REWRITE_NOTE = ('Model check: this hook set model "{recommended}" on the Agent call "{description}" (it asked for '
                '{model}). It reads as {role} work, and the CLAUDE.md "Subagents" section gives {recommended} for it.')


def is_implementer(description, subagent_type):
    if subagent_type == "Plan" or re.search(r"review|architect", str(subagent_type), re.I):
        return False
    if IMPLEMENTER.search(description):
        return True
    return bool(IMPLEMENTER_WORD.search(description)) and not NOT_IMPLEMENTER.search(description)


def role_of(description, subagent_type):
    if subagent_type == "Explore":
        return ROLES[2][:3]
    if PR_TEXT.search(description) and not BROWSER.search(description):
        return PR_ROLE
    if is_implementer(description, subagent_type):
        return "implementation", None, ""
    if JUDGEMENT.search(description):
        return None
    for name, recommended, hint, pattern in ROLES:
        if pattern.search(description):
            return name, recommended, hint
    return None


def session_model(transcript_path):
    """The model of the last assistant turn, or None when the transcript cannot tell."""
    try:
        with open(transcript_path, "rb") as handle:
            handle.seek(max(0, os.path.getsize(transcript_path) - TRANSCRIPT_TAIL))
            lines = handle.read().decode("utf-8", "replace").splitlines()
    except (OSError, TypeError, ValueError):
        return None
    for line in reversed(lines):
        if '"assistant"' not in line:
            continue
        try:
            model = json.loads(line).get("message", {}).get("model")
        except (ValueError, AttributeError):
            continue
        if isinstance(model, str) and model:
            return model
    return None


def first_call(session, key):
    """Record the key; True when this session had not sent it before."""
    base = os.environ.get("AGENT_MODEL_GATE_STATE_DIR") or os.path.join(tempfile.gettempdir(), "agent_model_gate")
    os.makedirs(base, exist_ok=True)
    path = os.path.join(base, re.sub(r"[^A-Za-z0-9_.-]", "_", session) + ".json")
    with open(path + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            with open(path) as handle:
                seen = json.load(handle)
        except (OSError, ValueError):
            seen = []
        if not isinstance(seen, list):
            seen = []
        if key in seen:
            return False
        with open(path, "w") as handle:
            json.dump(seen + [key], handle)
    return True


def main():
    try:
        data = json.load(sys.stdin)
        if not isinstance(data, dict) or data.get("tool_name") != "Agent":
            return
        tool_input = data.get("tool_input")
        if not isinstance(tool_input, dict):
            return
        description, subagent_type = tool_input.get("description"), tool_input.get("subagent_type")
        if not isinstance(description, str) or subagent_type == "fork":
            return
        model = tool_input.get("model")
        if not model:
            if subagent_type not in INHERITING_TYPES or data.get("agent_id"):
                return
            model = session_model(data.get("transcript_path")) or "opus"
        if not isinstance(model, str) or not EXPENSIVE.search(model):
            return
        role = role_of(description, subagent_type)
        if not role:
            return
        name, recommended, hint = role
        shown = "opus" if "opus" in model.lower() else "fable"
        mode = data.get("permission_mode")
        if name in REWRITE_ROLES and mode in NON_AUTO_MODES:
            print(json.dumps({"hookSpecificOutput": {
                "hookEventName": "PreToolUse", "updatedInput": {**tool_input, "model": recommended},
                "additionalContext": REWRITE_NOTE.format(recommended=recommended, description=description,
                                                         model=shown, role=name)}}))
            return
        session = data.get("session_id")
        prompt = tool_input.get("prompt")
        digest = hashlib.sha256(str(prompt).encode()).hexdigest()[:16]
        if not first_call(session if isinstance(session, str) else "", f"{description}|{digest}"):
            return
        if recommended is None:
            text = IMPLEMENTER_MESSAGE.format(description=description, model=shown)
        else:
            text = MESSAGE.format(description=description, role=name, recommended=recommended, hint=hint, model=shown)
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": text}}))
    except Exception:
        return


if __name__ == "__main__":
    main()
