#!/usr/bin/env python3
"""PreToolUse: on an Agent call, deny a brief with no final-message limit, and set or ask for a cheaper model
on an opus or fable call whose description reads as cheap work."""
import fcntl
import hashlib
import json
import os
import re
import tempfile

import hooklib

SIDE_EFFECTS = True
REWRITES = True
FAIL_MODE = "open"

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
# A number with a size unit, "\u2264N", an N-word adjective, a one-line reply, or the format of a skill template
# (subagent-driven-development implementer, task reviewer and re-review) that sets its own report.
LIMIT = re.compile(r"\d+\s*[-\u2013]?\s*(words?|lines?|sentences?|bullets?|chars|characters)\b|\u2264\s*\d"
                   r"|\b(one|single|1)[- ](line|sentence|word)\b|\bnothing else\b|\breply with only\b"
                   r"|## Report Format|Spec Compliance|Task quality|NEEDS_CONTEXT|DONE_WITH_CONCERNS", re.I)
LIMIT_MESSAGE = ('Reply limit: the brief for "{description}" sets no limit on the size of the final message. The '
                 'CLAUDE.md "Subagents" section requires one. Add a line such as "Final message: at most 200 words: '
                 'the verdict, the open items and the file paths. Put details in a file." Then send the Agent call again.')
FILE_PATH = re.compile(r"(?:~|/)[^\s`'\"()<>,;]+")


def file_sets_limit(prompt):
    """True when the brief names a readable file (a brief, common rules, a template) that sets the limit."""
    for path in list(dict.fromkeys(FILE_PATH.findall(prompt)))[:20]:
        path = os.path.expanduser(path.rstrip(".:"))
        try:
            if not os.path.isfile(path):
                continue
            with open(path, encoding="utf-8", errors="replace") as handle:
                if LIMIT.search(handle.read(200_000)):
                    return True
        except (OSError, ValueError):
            continue
    return False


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


def first_call(session, key, env):
    """Record the key; True when this session had not sent it before."""
    base = os.environ.get("AGENT_MODEL_GATE_STATE_DIR") or os.path.join(env.get("TMPDIR") or tempfile.gettempdir(), "agent_model_gate")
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
        if key in seen or hooklib.past_deadline(env):
            return False
        with open(path, "w") as handle:
            json.dump(seen + [key], handle)
    return True


def handle(data, env):
    try:
        if not isinstance(data, dict) or data.get("tool_name") != "Agent":
            return None
        tool_input = data.get("tool_input")
        if not isinstance(tool_input, dict):
            return None
        description, subagent_type = tool_input.get("description"), tool_input.get("subagent_type")
        if not isinstance(description, str) or subagent_type == "fork":
            return None
        prompt = tool_input.get("prompt")
        if isinstance(prompt, str) and not LIMIT.search(prompt) and not file_sets_limit(prompt):
            return {"hookSpecificOutput": {
                "hookEventName": "PreToolUse", "permissionDecision": "deny",
                "permissionDecisionReason": LIMIT_MESSAGE.format(description=description)}}
        model = tool_input.get("model")
        if not model:
            if subagent_type not in INHERITING_TYPES or data.get("agent_id"):
                return None
            model = session_model(data.get("transcript_path")) or "opus"
        if not isinstance(model, str) or not EXPENSIVE.search(model):
            return None
        role = role_of(description, subagent_type)
        if not role:
            return None
        name, recommended, hint = role
        shown = "opus" if "opus" in model.lower() else "fable"
        mode = data.get("permission_mode")
        if name in REWRITE_ROLES and mode in NON_AUTO_MODES:
            return {"hookSpecificOutput": {
                "hookEventName": "PreToolUse", "updatedInput": {**tool_input, "model": recommended},
                "additionalContext": REWRITE_NOTE.format(recommended=recommended, description=description,
                                                         model=shown, role=name)}}
        session = data.get("session_id")
        digest = hashlib.sha256(str(prompt).encode()).hexdigest()[:16]
        if not first_call(session if isinstance(session, str) else "", f"{description}|{digest}", env):
            return None
        if recommended is None:
            text = IMPLEMENTER_MESSAGE.format(description=description, model=shown)
        else:
            text = MESSAGE.format(description=description, role=name, recommended=recommended, hint=hint, model=shown)
        return {"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": text}}
    except Exception:
        return None


def main():
    hooklib.run(handle)


if __name__ == "__main__":
    main()
