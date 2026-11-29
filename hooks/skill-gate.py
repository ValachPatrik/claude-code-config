#!/usr/bin/env python3
"""Hold a gated tool call until the user skill that governs it is loaded in this context.

PreToolUse: deny the first gated call per skill (or let it run with the skill text as context),
pass the retry with a warning (never locks a session), and always deny the hard blocks.
PostToolUse on Skill or a Read of a SKILL.md marks the skill loaded. UserPromptSubmit adds a hint
for skills that no command reveals.
"""
import glob
import json
import os
import re
import shlex
import sys

SKILLS_DIR = os.path.expanduser("~/.claude/skills")
HOOKS_DIR = os.path.realpath(os.path.expanduser("~/.claude/hooks"))
STATE_DIR = os.environ.get("SKILL_GATE_STATE") or os.path.join(os.environ.get("TMPDIR", "/tmp"), "claude-skill-gate")
# A deny reason of 40,104 characters reached the model in full (headless test, 2026-11-23).
BODY_CAP = 40000
# Claude Code moves an additionalContext over 10,000 characters to a file (headless test, 2026-11-27).
CONTEXT_CAP = 9500
# Skills whose rules can arrive with the result of the first gated call; the others must be read first.
CONTEXT_SKILLS = {"git-hygiene", "heavy-processes", "verifying-work",
                  "designing-ui-with-research", "findings-documents", "browser-driving"}
FRONTMATTER = re.compile(r"\A\ufeff?---[ \t]*\r?\n.*?\r?\n---[ \t]*\r?\n", re.S)
# Subagent types that have the Skill tool; the others could only ever be denied.
GATED_AGENT_TYPES = {"general-purpose", "claude", "fork"}

GIT = r"^git\b(?:\s+-C\s+\S+)*\s+"
COMMAND_RULES = [
    ("pull-requests", r"^gh\s+pr\s+(create|merge|edit)\b"),
    ("pull-requests", r"^gh\s+stack\s+(submit|link|merge|rebase|push|sync|restack|unstack)\b"),
    ("pull-requests", GIT + r"rebase\b"),
    ("pull-requests", GIT + r"push\b.*\s(--force(-with-lease)?|-f)(\s|=|$)"),
    ("git-hygiene", GIT + r"(add|commit|restore)\b"),
    ("git-hygiene", GIT + r"checkout\b.*\s--(\s|$)"),
    ("heavy-processes", r"^(pytest|jest|vitest)\b"),
    ("heavy-processes", r"^(python3?\s+-m\s+pytest|(poetry|uv)\s+run\s+(pytest|jest))\b"),
    ("heavy-processes", r"^(pnpm|npm|yarn)\s+(run\s+)?(test|build|typecheck)\b"),
    ("heavy-processes", r"^(npx\s+)?next\s+build\b"),
    ("heavy-processes", r"^(docker\s+(run|build|compose)|docker-compose|colima\s+start)\b"),
    ("local-serve", r"^\S*((serve|dev))\.sh\b"),
    ("local-serve", r"^((npx\s+)?next\s+(dev|start)|uvicorn|(pnpm|npm)\s+(run\s+)?(dev|start))\b"),
    ("local-serve", r"^p?kill\b"),
]
# Commands whose rules must come first, or that reach a gate slow enough to time out the hook.
PRE_CALL_COMMAND = (GIT + r"(restore\b|checkout\b.*\s--(\s|$)|add\b.*\s(-A|--all|-u|--update|\.)(\s|$)"
                    r"|commit\b.*\s-\w*a\w*(\s|$)|push\b)|^gh\s+(pr|stack)\s+(merge|create|edit|submit)\b")
HARD_BLOCKS = [
    (r"^gh\s+(pr|stack)\s+merge\b(?!.*--squash)",
     "Blocked: every merge is a squash merge. Add `--squash` (see the `pull-requests` skill)."),
    (r"^pkill\b.*\s-\w*f\b",
     "Blocked: never `pkill -f`. Kill by the recorded PID (see the `local-serve` skill)."),
]
CODE_FILE = r"\.(py|pyi|ts|tsx|js|jsx|mjs|cjs|sh|bash|sql|go|rs|java|kt|swift|rb|php)$"
IMPLEMENTER_PROMPT = r"\b(implement|edit|write|fix|create|add|change|refactor|convert|move|rewrite|update|delete|remove)\b"
CLAUSE_VERB = r"(?<![/.-])" + IMPLEMENTER_PROMPT + r"(?![/-])"
READ_ONLY_PROMPT = (r"\bread-only (task|agent|review)\b|\bread-only[:.] (do not|don't|never) (edit|change|modify)\b|\b(do not|don't|never) (edit|change|modify|write to) "
                    r"(any |the )?(repo |repository )?files?\b(?! (outside|except|other than|apart|but)\b)"
                    r"|\b(do not|don't|never) (edit|change|modify|write to) (any |the )?(repo |repository )?files? "
                    r"(outside|other than|apart from) (the |your )?(scratchpad|/(private/)?tmp/claude-)")
IMPLEMENTER_SIGNAL = (r"\bimplement(ing|er)\b|\b(integrate|rebase|restack)\b|\bworktree\b|/sdd[\w-]*/\S*brief"
                      r"|\bdo the [\w ]{0,30}section\b|\bit is your (full task|requirements)\b")
REVIEWER_DESCRIPTION = r"^\s*(re-)?review\b(?!\s+fix)"
REVIEWER_PROMPT = (r"^\s*(scoped )?(re-)?review\b|\byou are (a|an|the) ([\w-]+ )*(reviewer|adversary)\b"
                   r"|\byou are reviewing\b|\b(task|scoped|code) (re-)?review\b"
                   r"|\breview(er)? (method|instructions|template)\b|/review(er)?(-template)?\.md\b|\bread-only\s*[;:,()]")
# Subagent types that carry out changes; a dispatch of one is where subagent-driven-development applies.
IMPLEMENTER_TYPES = {None, "general-purpose", "claude", "fork"}
INLINE_CODE_FILES_FOR_SDD = 3
TDD = "superpowers:test-driven-development"
SDD = "superpowers:subagent-driven-development"
TEST_FILE = r"(^|/)(test_[^/]*\.py|[^/]*_test\.py|conftest\.py|[^/]*\.(test|spec)\.[cm]?[jt]sx?)$"
UI_FILE = r"\.(tsx|jsx|css)$"
FINDINGS_DOC = r"(report|analys|finding|handover|investigat)[^/]*\.md$"
WORK_FILE = r"-(report|brief)\.md$"
SCRATCH_PREFIXES = ("/private/tmp/claude-", "/tmp/claude-")
SCRATCHPAD = r"(/private)?/tmp/claude-\d+/[^/\s]+/[^/\s]+/scratchpad/"
LEAD_WORDS = r"^((\d+[.)]|[-*])\s+|(then|also|please|now|first|next|finally),?\s+)*"
FILE_TOKEN = r"\w\.[a-z0-9]{1,5}\b"
COMMIT_VERB = r"(?<!\bone )(?<!\bhead )(?<!\bthe )(?<!\ba )(?<!\beach )(?<!\bthis )(?<!\blast )\bcommit\b|\bcommits? (per|for each)\b"
TOOL_RULES = [
    ("browser-driving", r"^mcp__claude-in-chrome__"),
]
PROMPT_HINTS = [
    ("regressions", r"used to work|worked (before|yesterday|last week|fine)|stopped working|no longer works|broke (after|since)|regress"),
    ("mistakes-log", r"\bwrong\b|\bincorrect\b|\bbug\b|\bbroken\b|not true|\bfix\b"),
    ("review-feedback", r"review(er)?\s+comments?|requested changes|\breviewer\b|address (the )?(review|comments)"),
    ("review-checklist", r"/code-review|/security-review|orch-review|\breview\b.*\b(pr|diff|branch|#\d+)|\b(pr|diff)\b.*\breview"),
]


def segments(command):
    for seg in re.split(r"&&|\|\||[;|\n]", command):
        seg = seg.strip().lstrip("({ ").strip()
        seg = re.sub(r"^((\w+=\S*|time|nohup|exec|command)\s+)+", "", seg)
        if seg:
            yield seg


def hook_tests_only(seg, cwd):
    """A pytest run whose every target is a test file of the config repo's own hooks."""
    m = re.match(r"^(python3?\s+-m\s+)?pytest\b(.*)$", seg)
    try:
        tokens = shlex.split(m.group(2)) if m else []
    except ValueError:
        return False
    targets, skip = [], False
    for tok in tokens:
        if skip or re.match(r"^\d*[<>]", tok):
            skip = False
        elif tok in ("-k", "-m", "-p", "-c", "-o", "--tb", "--rootdir"):
            skip = True
        elif not tok.startswith("-"):
            targets.append(tok)
    for target in targets:
        path = os.path.realpath(os.path.join(cwd or "/", os.path.expanduser(target.split("::")[0])))
        if os.path.dirname(path) != HOOKS_DIR or not re.match(r"test_\w+\.py$", os.path.basename(path)):
            return False
    return bool(targets)


def is_work_file(path):
    """A task report or brief in a scratchpad or an sdd folder: a work file, not a findings document."""
    path = os.path.normpath(path)
    if not re.search(WORK_FILE, path):
        return False
    tmp = os.environ.get("TMPDIR")
    roots = [tmp, os.path.realpath(tmp)] if tmp else []
    roots = [r.rstrip("/") + "/" for r in roots if r.strip("/")]
    return path.startswith(SCRATCH_PREFIXES) or "/.superpowers/sdd/" in path or path.startswith(tuple(roots))


def in_scratchpad(path):
    return bool(re.match(SCRATCHPAD, os.path.normpath(path)))


def scratchpad_only_brief(prompt):
    """A brief that names a scratchpad file to write and gives no other edit order."""
    writes_scratchpad = False
    for clause in re.split(r"(?<=[.!?:])\s+|\n+|;\s*|,\s*then\s+", prompt):
        clause = re.sub(LEAD_WORDS, "", clause.strip())
        if re.match(r"(do not|don't|never)\b", clause):
            continue
        if re.search(COMMIT_VERB, clause):
            return False
        verbs = re.findall(CLAUSE_VERB, clause)
        if re.search(EDIT_WITH_OBJECT, clause):
            return False
        if not verbs or not re.match(CLAUSE_VERB, clause):
            continue
        rest = re.sub(SCRATCHPAD + r"\S*", "", clause)
        rest = re.sub(r"\b(using|from|following|based on)\s+(the\s+)?\S+", "", rest)
        if verbs != ["write"] or re.search(FILE_TOKEN, rest):
            return False
        writes_scratchpad = writes_scratchpad or rest != clause
    return writes_scratchpad


EDIT_WITH_OBJECT = r"(^|\b(and|then)\s+)(implement|edit|fix|create|add|change|refactor|convert|move|rewrite|delete|remove)\s+(the|a|an)\b"
VERDICT_PROMPT = r"\bverdicts?\b|\bverify\b|\bprove or disprove\b"
PR_TEXT_PROMPT = r"\bpr (description|body)\b"
CHECKER_LOOP = r"fix (each|every|all|the) (problems?|errors?|findings?)( (it|the checker|the script))? (prints|reports)\b"
VERB_NOT_NOUN = r"(?<!\bthe )(?<!\ba )(?<!\bthis )(?<!\bthat )(?<!\beach )" + CLAUSE_VERB
PUSH_OR_COMMIT_ORDER = (r"^(commit|push)\b|\b(and|then|also)\s+(commit|push)\b(?!\s+(message|log|history|list|subject)s?\b)"
                        r"|\b(commit|push)\s+(it|them|this|the (fix|change|result)s?)\b"
                        r"|\bgit\s+(commit|push)\b|\bgh\s+pr\s+(create|merge)\b")


def _clauses(prompt):
    for clause in re.split(r"(?<=[.!?:])\s+|\n+|;\s*|,\s*then\s+", prompt):
        clause = re.sub(LEAD_WORDS, "", clause.strip())
        if clause and not re.match(r"(do not|don't|never)\b", clause):
            yield clause


CLAUDE_LOG_PATH = r"/\.claude/(skills/[\w-]+/entries\.md|prompt-log-data/)"


def claude_log_brief(prompt):
    """A brief that writes ~/.claude log entries and names no code file, commit or implementer signal."""
    if not re.search(CLAUDE_LOG_PATH, prompt) or re.search(COMMIT_VERB, prompt) \
            or re.search(IMPLEMENTER_SIGNAL, prompt):
        return False
    return not re.search(r"\w" + CODE_FILE[:-1] + r"\b", prompt)


def verifier_brief(prompt):
    """A brief that asks for a verdict or a report and gives no edit, commit or push order."""
    if not re.search(VERDICT_PROMPT, prompt):
        return False
    for clause in _clauses(prompt):
        if re.search(PUSH_OR_COMMIT_ORDER, clause) or re.search(VERB_NOT_NOUN, clause):
            return False
    return True


def pr_text_brief(prompt):
    """A brief to write a PR description whose only writes are a scratchpad file or `gh pr edit --body-file`."""
    if not re.search(PR_TEXT_PROMPT, prompt):
        return False
    for clause in _clauses(prompt):
        if re.search(PUSH_OR_COMMIT_ORDER, clause):
            return False
        if re.search(r"\bgh\s+pr\s+edit\b", clause) and not re.search(r"--body-file\s+" + SCRATCHPAD, clause):
            return False
        clause = re.sub(r"\bgh\s+pr\s+edit\b", "", clause)
        if re.match(CHECKER_LOOP, clause) and not re.search(FILE_TOKEN, clause):
            continue
        verbs = re.findall(CLAUSE_VERB, clause)
        if re.search(EDIT_WITH_OBJECT, clause):
            return False
        if not verbs or not re.match(CLAUSE_VERB, clause):
            continue
        rest = re.sub(SCRATCHPAD + r"\S*", "", clause)
        rest = re.sub(r"\b(using|from|following|based on)\s+(the\s+)?(template\s+)?\S+", "", rest)
        if set(verbs) - {"write", "update"} or re.search(FILE_TOKEN, rest):
            return False
    return True


def skill_description(name):
    """The `description:` line of a skill's SKILL.md (user skill, else any plugin), or None."""
    short = name.split(":")[-1]
    paths = [os.path.join(SKILLS_DIR, short, "SKILL.md")]
    paths += sorted(glob.glob(os.path.expanduser(f"~/.claude/plugins/cache/*/*/*/skills/{short}/SKILL.md")))
    for path in paths:
        try:
            with open(path) as f:
                head = f.read(4000)
        except OSError:
            continue
        m = re.search(r"^description:\s*(.+)$", head.split("---")[1] if head.count("---") >= 2 else "", re.M)
        if m:
            value = m.group(1).strip()
            try:
                return json.loads(value) if value.startswith('"') else value.strip("'")
            except ValueError:
                return value
    return None


def skill_file(name):
    """The SKILL.md the Skill tool loads: a user skill, or the installed version of a plugin's skill."""
    short = name.split(":")[-1]
    if ":" not in name:
        path = os.path.join(SKILLS_DIR, short, "SKILL.md")
        return path if os.path.isfile(path) else None
    try:
        with open(os.path.expanduser("~/.claude/plugins/installed_plugins.json")) as f:
            installed = json.load(f)["plugins"]
        root = next(v[0]["installPath"] for k, v in installed.items() if k.startswith(name.split(":")[0] + "@"))
    except (OSError, ValueError, KeyError, IndexError, TypeError, StopIteration):
        return None
    path = os.path.join(root, "skills", short, "SKILL.md")
    return path if os.path.isfile(path) else None


def skill_text(name):
    """The skill's body as the Skill tool shows it, or None."""
    path = skill_file(name)
    try:
        with open(path) as f:
            text = f.read()
    except (OSError, TypeError, ValueError):
        return None
    text = FRONTMATTER.sub("", text, count=1)
    return f"Base directory for this skill: {os.path.dirname(path)}\n\n{text.strip()}"


def required_for(tool, tool_input, cwd, state, main_session):
    need, blocks = [], []
    if tool == "Bash":
        command = tool_input.get("command", "")
        for seg in segments(command):
            blocks += [msg for pattern, msg in HARD_BLOCKS if re.search(pattern, seg)]
            need += [skill for skill, pattern in COMMAND_RULES if re.search(pattern, seg)
                     and not (skill == "heavy-processes" and hook_tests_only(seg, cwd))]
    elif tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        path = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
        if re.search(TEST_FILE, path):
            need.append("verifying-work")
        if re.search(UI_FILE, path) and not re.search(TEST_FILE, path) and not in_scratchpad(path):
            need.append("designing-ui-with-research")
        if re.search(FINDINGS_DOC, os.path.basename(path), re.I) and not is_work_file(path):
            need.append("findings-documents")
        if re.search(CODE_FILE, path) and not in_scratchpad(path):
            need.append(TDD)
            if main_session and not re.search(TEST_FILE, path):
                edited = state.setdefault("edited", [])
                if path not in edited:
                    edited.append(path)
                if len(edited) >= INLINE_CODE_FILES_FOR_SDD:
                    need.append(SDD)
    elif tool == "Agent" and main_session:
        prompt = (tool_input.get("prompt") or "").lower()
        implements = re.search(IMPLEMENTER_PROMPT, prompt) \
            or (re.search(IMPLEMENTER_SIGNAL, prompt) and not re.search(REVIEWER_PROMPT, prompt)
                and not re.search(REVIEWER_DESCRIPTION, (tool_input.get("description") or "").lower()))
        if tool_input.get("subagent_type") in IMPLEMENTER_TYPES and implements \
                and not re.search(READ_ONLY_PROMPT, prompt) and not scratchpad_only_brief(prompt) \
                and not verifier_brief(prompt) and not pr_text_brief(prompt) and not claude_log_brief(prompt):
            need.append(SDD)
    need += [skill for skill, pattern in TOOL_RULES if re.match(pattern, tool)]
    return list(dict.fromkeys(need)), blocks


def state_path(data):
    key = data.get("session_id", "nosession") + ("-" + data["agent_id"] if data.get("agent_id") else "")
    return os.path.join(STATE_DIR, re.sub(r"[^\w.-]", "_", key) + ".json")


def load_state(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"loaded": [], "denied": []}


def save_state(path, state):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(state, f)


PENDING_CONTEXT = []


def emit(event, **fields):
    if PENDING_CONTEXT and "additionalContext" not in fields and "permissionDecision" not in fields:
        fields["additionalContext"] = ""
    if PENDING_CONTEXT and "additionalContext" in fields:
        fields["additionalContext"] = " ".join(PENDING_CONTEXT + [fields["additionalContext"]]).strip()
    PENDING_CONTEXT.clear()
    print(json.dumps({"hookSpecificOutput": {"hookEventName": event, **fields}}))


def on_post_tool(data, state, path):
    tool, tool_input = data.get("tool_name", ""), data.get("tool_input") or {}
    name = None
    if tool == "Skill":
        name = (tool_input.get("skill") or "").split(":")[-1]
    elif tool == "Read":
        m = re.match(re.escape(SKILLS_DIR) + r"/([^/]+)/SKILL\.md$", tool_input.get("file_path", ""))
        name = m and m.group(1)
    if not name:
        return
    carried = state.setdefault("carried", [])
    if tool == "Skill" and name in carried:
        carried.remove(name)
    elif tool == "Read" and name not in state["loaded"]:
        carried.append(name)
    if name not in state["loaded"]:
        state["loaded"].append(name)
    save_state(path, state)


def on_compact(state, path):
    """Compaction keeps only skills loaded with the Skill tool; the others must be sent again."""
    gone = set(state.get("carried", []))
    if gone:
        state["loaded"] = [s for s in state["loaded"] if s not in gone]
        state["denied"] = [s for s in state["denied"] if s.split(":")[-1] not in gone]
        state["carried"] = []
        save_state(path, state)


def on_pre_tool(data, state, path):
    agent_type = data.get("agent_type")
    main_session = not data.get("agent_id")
    skill_gated = main_session or agent_type in GATED_AGENT_TYPES
    edited_before = list(state.get("edited", []))
    need, blocks = required_for(data.get("tool_name", ""), data.get("tool_input") or {}, data.get("cwd"), state, main_session)
    if state.get("edited", []) != edited_before:
        save_state(path, state)
    if blocks:
        emit("PreToolUse", permissionDecision="deny", permissionDecisionReason=" ".join(blocks))
        return
    tool, tool_input = data.get("tool_name", ""), data.get("tool_input") or {}
    missing = [s for s in need if s.split(":")[-1] not in state["loaded"]]
    if not skill_gated:
        missing = []
    elif not main_session:
        hinted = state.setdefault("hinted", [])
        new = [s for s in missing if s not in hinted]
        for s in new:
            desc = skill_description(s)
            PENDING_CONTEXT.append(f"Skill gate: `{s}` governs this step. " + (desc or "Invoke it if you can."))
        hinted += new
        if new:
            save_state(path, state)
        missing = []
    fresh = [s for s in missing if s not in state["denied"]]
    names = ", ".join(f"`{s}`" for s in missing)
    if fresh:
        try:
            cap = int(os.environ.get("SKILL_GATE_BODY_CAP", BODY_CAP))
        except ValueError:
            cap = BODY_CAP
        texts = {}
        for s in fresh:
            text = skill_text(s)
            if text and sum(map(len, texts.values())) + len(text) <= cap:
                texts[s] = text
        rest = [s for s in missing if s not in texts]
        state["denied"] += fresh
        state["loaded"] += [s.split(":")[-1] for s in texts]
        state.setdefault("carried", []).extend(s.split(":")[-1] for s in texts)
        save_state(path, state)
        command = tool_input.get("command", "") if tool == "Bash" else ""
        context = "\n\n".join([f"Skill gate: the rules of {', '.join(f'`{s}`' for s in texts)} follow below and now "
                               "count as loaded, so do not invoke them with the Skill tool. Follow them from now on."]
                              + list(texts.values()))
        as_context = texts and not rest and set(texts) <= CONTEXT_SKILLS \
            and not any(re.search(PRE_CALL_COMMAND, seg) for seg in segments(command)) \
            and len(" ".join(PENDING_CONTEXT + [context])) <= CONTEXT_CAP
        if as_context:
            PENDING_CONTEXT.append(context)
            missing = []
    if fresh and not as_context:
        lines = []
        if texts:
            lines.append(f"Skill gate: the rules of {', '.join(f'`{s}`' for s in texts)} follow below and now count "
                         "as loaded, so do not invoke them with the Skill tool. Follow them, then retry this exact call.")
        if rest:
            lines.append(f"Skill gate: invoke the {', '.join(f'`{s}`' for s in rest)} skill(s) with the Skill tool "
                         "first, then retry this exact call. The skill holds the rules for this step.")
        emit("PreToolUse", permissionDecision="deny",
             permissionDecisionReason="\n\n".join([" ".join(lines)] + list(texts.values())))
        return
    if missing:
        emit("PreToolUse", additionalContext=(
            f"Skill gate: {names} is still not loaded. Follow its rules; invoke it now if you can."))


PASTED = re.compile(r"<pasted_content\b[^>]*>.*?</pasted_content(?:\s[^>]*)?>", re.S)
AGENT_MESSAGE = re.compile(r"<agent-message\b[^>]*>.*?</agent-message>", re.S)


def on_prompt(data):
    raw = data.get("prompt", "")
    typed, pasted_blocks = PASTED.subn("", raw)
    typed = AGENT_MESSAGE.sub("", typed)
    try:
        save_state(os.path.join(STATE_DIR, "last-prompt-meta.json"),
                   {"length": len(raw), "pasted_blocks": pasted_blocks})
    except OSError:
        pass
    prompt = typed.lower()
    hits = [skill for skill, pattern in PROMPT_HINTS if re.search(pattern, prompt)]
    if hits:
        names = ", ".join(f"`{s}`" for s in hits)
        emit("UserPromptSubmit", additionalContext=(
            f"Skill hint: this prompt may need the {names} skill(s). If one applies, invoke it before "
            "the step its description names."))


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return
    event = data.get("hook_event_name")
    if event == "UserPromptSubmit":
        on_prompt(data)
        return
    path = state_path(data)
    state = load_state(path)
    if event == "PostToolUse":
        on_post_tool(data, state, path)
    elif event == "SessionStart" and data.get("source") == "compact":
        on_compact(state, path)
    elif event == "PreToolUse":
        on_pre_tool(data, state, path)
        if PENDING_CONTEXT:
            emit("PreToolUse", additionalContext="")


if __name__ == "__main__":
    main()
