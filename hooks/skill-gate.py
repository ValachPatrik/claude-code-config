#!/usr/bin/env python3
"""Hold a gated tool call until the user skill that governs it is loaded in this context.

PreToolUse: deny the first gated call per skill (or let it run with the skill text as context),
pass the retry with a warning (never locks a session), and always deny the hard blocks.
PostToolUse on Skill or a Read of a SKILL.md marks the skill loaded. UserPromptSubmit adds a hint
for skills that no command reveals.
"""
import contextlib
import fcntl
import glob
import json
import os
import re
import shlex
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import hooklib

SIDE_EFFECTS = True
REWRITES = False
FAIL_MODE = "open"
TIME_LIMIT = 7
CALL = threading.local()

# Colon-separated repos that ship by fast-forward, with no PRs: a plain rebase there needs no PR rules.
NO_PR_REPOS = tuple(os.path.expanduser(r) for r in os.environ.get("SKILL_GATE_NO_PR_REPOS", "").split(":") if r)
SKILLS_DIR = os.path.expanduser("~/.claude/skills")
HOOKS_DIR = os.path.realpath(os.path.expanduser("~/.claude/hooks"))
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
# Regexes of the commands that need the heavy-processes and local-serve skills; the config section `skill-gate`
# replaces either list.
CONFIG = hooklib.load_config("skill-gate", {
    "heavy_patterns": [
        r"^(pytest|jest|vitest|mocha|rspec|phpunit)\b",
        r"^(python3?\s+-m\s+pytest|(poetry|uv)\s+run\s+pytest)\b",
        r"^(npm|yarn|bun)\s+(run\s+)?(test|build)\b",
        r"^(go|cargo|dotnet|mvn|gradle)\s+(test|build|package)\b",
        r"^(docker\s+(run|build)|docker-compose)\b",
    ],
    "serve_patterns": [
        r"^(uvicorn|gunicorn|flask\s+run|rails\s+server|vite)\b",
        r"^(npm|yarn|bun)\s+(run\s+)?(dev|start)\b",
    ],
})
COMMAND_RULES = [
    ("pull-requests", r"^gh\s+pr\s+(create|merge|edit)\b"),
    ("pull-requests", r"^gh\s+stack\s+(submit|link|merge|rebase|push|sync|restack|unstack)\b"),
    ("pull-requests", GIT + r"rebase\b"),
    ("pull-requests", GIT + r"push\b.*\s(--force(-with-lease)?|-f)(\s|=|$)"),
    ("git-hygiene", GIT + r"(add|commit|restore)\b"),
    ("git-hygiene", GIT + r"checkout\b.*\s--(\s|$)"),
    *[("heavy-processes", p) for p in CONFIG["heavy_patterns"]],
    ("local-serve", r"^\S*(serve|dev)\.sh\b"),
    *[("local-serve", p) for p in CONFIG["serve_patterns"]],
    ("local-serve", r"^p?kill\b"),
]
# Commands whose rules must come first, or that reach a gate slow enough to time out the hook.
PRE_CALL_COMMAND = (GIT + r"(restore\b|checkout\b.*\s--(\s|$)|add\b.*\s(-A|--all|-u|--update|\.)(\s|$)"
                    r"|commit\b.*\s-\w*a\w*(\s|$)|push\b)|^gh\s+(pr|stack)\s+(merge|create|edit|submit)\b")
# A branch prefix that new branches must not carry, for example `jdoe/`; unset turns the check off.
USER_PREFIX = re.escape(os.environ.get("SKILL_GATE_USER_PREFIX", "")) or r"(?!)"
PREFIX_BLOCK = "Blocked: a new branch has no user prefix. Use `<issue-id>-<slug>`."
# `checkout -B`, `switch -C` or `branch -f` of a prefixed name onto its own remote branch tracks an existing PR branch.
TRACKS_OWN_REMOTE = r"\s-[BCf]\s+(" + USER_PREFIX + r"\S+)\s+(?:\S+\s+)*?origin/(\S+)(\s|$)"
HARD_BLOCKS = [
    (r"^gh\s+(pr|stack)\s+merge\b(?!.*--squash)",
     "Blocked: every merge is a squash merge. Add `--squash` (see the `pull-requests` skill)."),
    (r"^pkill\b.*\s-\w*f\b",
     "Blocked: never `pkill -f`. Kill by the recorded PID (see the `local-serve` skill)."),
    (r"^gh\s+pr\s+create\b.*\s--draft\b",
     "Blocked: open every PR ready for review, never as a draft. Remove `--draft`."),
    (GIT + r"(?:(?:checkout|switch)\b.*\s-[bBcC]|worktree\s+add\b.*\s-[bB]|branch\s+(?:(?:--no-track|-f)\s+)*)\s*"
     + USER_PREFIX,
     PREFIX_BLOCK),
    (GIT + r"worktree\s+remove\b(?=.*\s(--force|-\w*f\w*)(\s|$))(?!.*\s[\"']?(/private)?/tmp/claude-)(?!.*\s\"?\$\{?(S|SP|SCRATCH(PAD)?)\}?(/|\"|\s|$))",
     "Blocked: do not force-remove a worktree. Remove it only when it is clean and every commit is on a remote."),
]
TIMEOUT_BLOCK = (r"^(g?timeout)\s",
                 "Blocked: macOS has no `timeout` here. Use the `timeout` field of the Bash tool, or a background run.")
COMMIT_SUBJECT = r"^(Merge |Revert |(fixup|squash|amend)! )|^[a-z]+\([a-z0-9_,/ .-]+\)!?: \S"
# Comma-separated origin URL parts (`owner/repo`) whose commits need a conventional subject; unset turns it off.
COMMIT_ORIGINS = tuple(o for o in os.environ.get("SKILL_GATE_CONVENTIONAL_ORIGINS", "").split(",") if o)
COMMIT_BLOCK = ("Blocked: the commit subject must match `<type>(<scope>): <message>`, for example "
                "`fix(app): show the run id`.")


def commit_message_arg(seg):
    """The first -m message of a `git commit` segment, or None when absent or not safe to parse."""
    if "<<" in seg or "$(" in seg or "`" in seg:
        return None
    try:
        words = shlex.split(seg)
    except ValueError:
        return None
    if "commit" not in words:
        return None
    for i, word in enumerate(words):
        if word == "-F" or word.startswith("--file"):
            return None
        if word.startswith("--message="):
            return word.split("=", 1)[1]
        if (word == "--message" or re.match(r"^-\w*m$", word)) and i + 1 < len(words):
            return words[i + 1]
    return None


def commit_dir(command, seg, cwd):
    """The directory of a `git commit` segment: its `-C`, else the last `cd` before it, else cwd; None when unknown."""
    m = re.search(r"\bgit\s+-C\s+(\S+)", seg)
    if m:
        return os.path.expanduser(m.group(1))
    cur = cwd
    for other in segments(command):
        if other == seg:
            break
        c = re.match(r"^cd\s+(\S+)$", other)
        if c:
            target = os.path.expanduser(c.group(1).strip("'\""))
            cur = None if re.search(r"[$`]", target) else target if os.path.isabs(target) \
                else os.path.join(cur, target) if cur else None
    return cur


ASSIGNMENT = r"(?:^|[\s;&|(])(\w+)=(\"[^\"]*\"|'[^']*'|[^\s;&|)]+)"


def expand_vars(seg, command):
    """The segment with each `$VAR` or `${VAR}` that the command sets replaced by its value."""
    values = {name: value.strip("'\"") for name, value in re.findall(ASSIGNMENT, command)}
    return re.sub(r"\$\{?(\w+)\}?", lambda m: values.get(m.group(1), m.group(0)), seg)


def tracks_own_remote(seg):
    m = re.search(TRACKS_OWN_REMOTE, seg)
    return bool(m) and m.group(1) == m.group(2)


def origin_url(path):
    """The origin remote URL of the repo that holds path, read from its git config; "" when unknown."""
    path = os.path.abspath(path) if path else ""
    while path:
        dot_git = os.path.join(path, ".git")
        try:
            if os.path.isfile(dot_git):
                with open(dot_git) as f:
                    gitdir = os.path.join(path, f.read().split("gitdir:", 1)[1].strip())
                common = os.path.join(gitdir, "commondir")
                if os.path.isfile(common):
                    with open(common) as f:
                        gitdir = os.path.join(gitdir, f.read().strip())
            elif os.path.isdir(dot_git):
                gitdir = dot_git
            else:
                parent = os.path.dirname(path)
                path = "" if parent == path else parent
                continue
            with open(os.path.join(gitdir, "config")) as f:
                m = re.search(r'^\[remote "origin"\][^\[]*?^\s*url\s*=\s*(\S+)', f.read(), re.M)
            return m.group(1) if m else ""
        except (OSError, IndexError, ValueError):
            return ""
    return ""


def bad_commit(seg, command, cwd):
    if not re.search(GIT + r"commit\b", seg):
        return False
    subject = commit_message_arg(seg)
    return subject is not None and not re.search(COMMIT_SUBJECT, subject) \
        and any(o in origin_url(commit_dir(command, seg, cwd)) for o in COMMIT_ORIGINS)
CODE_FILE = r"\.(py|pyi|ts|tsx|js|jsx|mjs|cjs|sh|bash|sql|go|rs|java|kt|swift|rb|php)$"
IMPLEMENTER_PROMPT = r"\b(implement|edit|write|fix|create|add|change|refactor|convert|move|rewrite|update|delete|remove)\b"
CLAUSE_VERB = r"(?<![/.-])" + IMPLEMENTER_PROMPT + r"(?![/-])"
READ_ONLY_PROMPT = (r"\bread-only (task|agent|review)\b|\bread-only[:.] (do not|don't|never) (edit|change|modify)\b|\b(do not|don't|never) (edit|change|modify|write to|write) "
                    r"(any |the )?(repo |repository )?files?\b(?! (outside|except|other than|apart|but)\b)"
                    r"|\b(do not|don't|never) (edit|change|modify) (any |the )?(product |repo |repository )?code\b"
                    r"(?! (outside|in|except|other than|apart|but)\b)"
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
UI_FILE = r"\.(tsx|jsx|vue|svelte|css)$"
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


def is_work_file(path, env):
    """A task report or brief in a scratchpad or an sdd folder: a work file, not a findings document."""
    path = os.path.normpath(path)
    if not re.search(WORK_FILE, path):
        return False
    tmp = env.get("TMPDIR")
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


# A brief whose description or opening names a job that is not an implementation.
NON_IMPL_ROLE = (r"\b(pr (description|body)|descriptions?|screenshots?|shots?|retake|re-?shoot|(re-?)?review(er|s|ing)?"
                 r"|adversar(y|ial)|audit|attack|research|transcripts?|browser|chrome|verify|prove|judge|check|compare"
                 r"|measure|recon|survey|triage|share|upload|linear (issues?|mcp|bulk|tools?)|(in|to|on|from|into) linear"
                 r"|issues|analy[sz]e|investigate|find)\b")
REPO_VERB = (r"(implement|edit|fix(?!\s+(commits?|rounds?|waves?|delta)\b)|change|refactor|convert|move|rewrite|delete"
             r"|remove|rename|port(?!\s+:?\d)|merge|cherry-pick|rebase|restack|integrate|make the (change|fix|edit)s?)")
WEAK_VERB = r"(write|create|add|update|build|generate)"
ORDER = re.compile(r"(?:^|\b(?:and|then)\s+|^you\s+(?:will\s+|now\s+|then\s+)?|\b(?:your|the) (?:only )?(?:job|task|goal) is to\s+"
                   r"|\b(?:you|it|they) (?:must|should|need to)\s+)(?:(" + REPO_VERB + r")|(" + WEAK_VERB + r"))\b")
# The object of an order that lives outside the repo: GitHub, Linear, the browser, a scratch copy, a work file.
OFF_REPO_HEAD = (r"^\W*(?:(?:the|a|an|your|one|two|three|four|both|full|new|short|final|pr|block|any|only|private"
                 r"|blank|published|scratch|pull[- ]request),?\s+){0,4}")
OFF_REPO_THING = (r"pr (description|body|title)s?|descriptions?|draft|screenshots?|shots?|pngs?|artifact|linear"
                  r"|test (workspace|app)s?|cards?|block file|workspaces?|databases?|worktrees?|env (copy|file)"
                  r"|\w+ (copy|tab|database) you (made|created|opened)|mouse|pointer|cursor|[\w.+-]+@[\w-]+\.[\w.]+")
# A written work product; a repo verb on it ("fix the findings") still changes the repo.
OFF_REPO_TEXT = r"body|report|review|findings|notes|verdicts?|summary|results?|output"
# The thing is the head noun: "the draft" is off the repo, "the draft preview plan" is not.
NOUN_END = (r"(?=\s*($|[^\w\s]|(to|for|in|on|at|into|of|with|from|and|that|as|under|per|by|there|first|only|now|whose"
            r"|named|called|through|so|if|when|before|after)\b))")
OFF_REPO_OBJECT = OFF_REPO_HEAD + r"(" + OFF_REPO_THING + r")" + NOUN_END
OFF_REPO_WRITE = OFF_REPO_HEAD + r"(" + OFF_REPO_THING + r"|" + OFF_REPO_TEXT + r")" + NOUN_END
REPO_WORD = (r"\b(code|tests?|function|method|class|component|hooks?|gate|module|schema|migration|branch|commits?"
             r"|patch|endpoint|route|config|script|repo)\b")
OFF_REPO_PATH = (SCRATCHPAD + r"\S*|(/private)?/tmp/\S*|\S*/_local/\S*|\S*/\.claude/(handovers|projects)/\S*|\S*"
                 + CLAUDE_LOG_PATH + r"\S*|\b(using|from|following|based on|for)\s+(the\s+)?(template\s+|branch\s+)?\S+")
REPO_PATH_TARGET = r"\b(to|in|into)\s+`?(?![/<~$]|\.\.\.)[\w.-]+/[\w./-]*\w\.[a-z0-9]{1,5}\b"
# A commit named as a noun (a sha, its message), and a checker loop: neither orders a change.
COMMIT_NOUN = (r"\b(git )?commits? ([0-9a-f]{7,40}\b|(messages?|counts?|dates?|subjects?|log|history|range|sha|hash)\b)"
               r"|^(commit|push)s?\s*(to \w+\s*)?:")
UNTIL_CHECKER = r"[^.]{0,40}\buntil it prints\b|\s*(each|every) problem (it|the checker) prints\b|\s*\([\w-]+\):"


# A brief that hands the task over to a file; the file decides, and an unread file counts as a change.
HANDOVER = (r"/sdd[\w-]*/\S*brief|\bdo the [\w ]{0,30}section\b|\b(it|this file) (is|holds) your (full task|whole task|requirements)\b"
            r"|\bread this (file|brief) first\b")
DELEGATED = HANDOVER + r"|\bfollow (it|the brief)\b|\bread and follow\b"
BRIEF_PATH = r"(?:~|/)[^\s`'\"()<>]+\.md\b"


def delegated_change(prompt):
    """True when a brief hands over to a file that orders a repo change, or that cannot be read."""
    texts = []
    for path in dict.fromkeys(re.findall(BRIEF_PATH, prompt)):
        try:
            with open(os.path.expanduser(path)) as f:
                texts.append(f.read(200_000).lower())
        except (OSError, ValueError):
            continue
    if not texts:
        return bool(re.findall(BRIEF_PATH, prompt) or re.search(HANDOVER, prompt))
    return any(repo_change_brief(t, follow=False) for t in texts)


def repo_change_brief(prompt, follow=True):
    """True when a brief orders a change to repo files: a commit or push, or an edit verb on a repo object."""
    if re.search(r"\bimplement(ing|er)\b", prompt) and not re.search(REVIEWER_PROMPT, prompt):
        return True
    if follow and re.search(DELEGATED, prompt) and delegated_change(prompt):
        return True
    for clause in _clauses(prompt):
        clause = re.sub(COMMIT_NOUN, "", clause)
        if re.search(PUSH_OR_COMMIT_ORDER, clause) or re.search(r"\bcommits? (per|for each)\b", clause):
            return True
        if re.match(CHECKER_LOOP, clause) and not re.search(FILE_TOKEN, clause):
            continue
        orders = list(ORDER.finditer(clause))
        for m, nxt in zip(orders, orders[1:] + [None]):
            obj = clause[m.end():nxt.start() if nxt else len(clause)]
            if not re.search(r"[\w:]", obj) or re.match(r"\W*(no|nothing|none)\b", obj) or re.match(UNTIL_CHECKER, obj):
                continue
            if re.match(OFF_REPO_OBJECT if m.group(1) else OFF_REPO_WRITE, obj):
                if re.search(REPO_PATH_TARGET, re.sub(OFF_REPO_PATH, "", obj)):
                    return True
                continue
            rest = re.sub(OFF_REPO_PATH, "", obj)
            if m.group(1) or re.search(FILE_TOKEN, rest) or re.search(REPO_WORD, rest):
                return True
    return False


def off_repo_brief(prompt, description):
    """A brief for a job that is not an implementation and gives no order to change a repo file."""
    head = (description or "") + " " + prompt[:300]
    return bool(re.search(NON_IMPL_ROLE, head)) and not repo_change_brief(prompt)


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


def strip_heredoc_bodies(command):
    """The command without heredoc bodies; the rest of each `<<` line stays."""
    return re.sub(r"(<<-?\s*(['\"]?)(\w+)\2)([^\n]*)\n[\s\S]*?^\s*\3\s*$", r"\1\4", command, flags=re.M)


def hard_blocks(command, cwd):
    command = strip_heredoc_bodies(command)
    blocks = []
    for seg in segments(command):
        blocks += [msg for pattern, msg in HARD_BLOCKS if re.search(pattern, expand_vars(seg, command))
                   and not (msg == PREFIX_BLOCK and tracks_own_remote(seg))]
        m = re.search(TIMEOUT_BLOCK[0], seg)
        if m and shutil.which(m.group(1)) is None:
            blocks.append(TIMEOUT_BLOCK[1])
        if bad_commit(seg, command, cwd):
            blocks.append(COMMIT_BLOCK)
    return blocks


def required_for(tool, tool_input, cwd, state, main_session, env):
    need, blocks = [], []
    if tool == "Bash":
        command = tool_input.get("command", "")
        blocks = hard_blocks(command, cwd)
        for seg in segments(command):
            need += [skill for skill, pattern in COMMAND_RULES if re.search(pattern, seg)
                     and not (skill == "heavy-processes" and hook_tests_only(seg, cwd))
                     and not (pattern == GIT + r"rebase\b"
                              and (command_repo(command, cwd) or "").startswith(NO_PR_REPOS))]
    elif tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        path = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
        if re.search(TEST_FILE, path):
            need.append("verifying-work")
        if re.search(UI_FILE, path) and not re.search(TEST_FILE, path) and not in_scratchpad(path):
            need.append("designing-ui-with-research")
        if re.search(FINDINGS_DOC, os.path.basename(path), re.I) and not is_work_file(path, env):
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
                and not verifier_brief(prompt) and not pr_text_brief(prompt) and not claude_log_brief(prompt) \
                and not off_repo_brief(prompt, (tool_input.get("description") or "").lower()):
            need.append(SDD)
    need += [skill for skill, pattern in TOOL_RULES if re.match(pattern, tool)]
    return list(dict.fromkeys(need)), blocks


def companions(tool, tool_input, need):
    """Skills that the next calls of the same edit step need, so that one deny names them all."""
    if tool not in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        return []
    path = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
    extra = []
    if TDD in need:
        extra.append("verifying-work")
    if re.search(TEST_FILE, path) and re.search(r"\.[jt]sx$", path) and not in_scratchpad(path):
        extra.append("designing-ui-with-research")
    return [s for s in extra if s not in need]


def command_repo(command, cwd):
    """The directory a command's git step runs in: a leading `cd`, a `git -C`, else cwd."""
    first = next(segments(command), "")
    m = re.match(r"^cd\s+(\S+)$", first) or re.search(r"\bgit\s+-C\s+(\S+)", command)
    return os.path.expanduser(m.group(1)) if m else cwd


def state_dir(env):
    return os.environ.get("SKILL_GATE_STATE") or os.path.join(env.get("TMPDIR", "/tmp"), "claude-skill-gate")


def state_path(data, env):
    key = data.get("session_id", "nosession") + ("-" + data["agent_id"] if data.get("agent_id") else "")
    return os.path.join(state_dir(env), re.sub(r"[^\w.-]", "_", key) + ".json")


def load_state(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"loaded": [], "denied": []}


def save_state(path, state):
    if hooklib.past_deadline(getattr(CALL, "env", {})):
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(temp, "w") as f:
        json.dump(state, f)
    os.replace(temp, path)


@contextlib.contextmanager
def state_lock(path, env=None):
    deadline = (env or {}).get(hooklib.DEADLINE)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".lock", "a") as f:
        while deadline is not None:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("the session state lock stayed busy")
                time.sleep(0.01)
        else:
            fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def emit(event, pending, **fields):
    if pending and "additionalContext" not in fields and "permissionDecision" not in fields:
        fields["additionalContext"] = ""
    if pending and "additionalContext" in fields:
        fields["additionalContext"] = " ".join(pending + [fields["additionalContext"]]).strip()
    pending.clear()
    return {"hookSpecificOutput": {"hookEventName": event, **fields}}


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


SKIP_MARKER = "[skip deploy]"
MERGE = r"^gh\s+(pr|stack)\s+merge\b"
STACK_QUERY = ("query($o:String!,$r:String!,$n:Int!){repository(owner:$o,name:$r){pullRequest(number:$n)"
               "{stack{entries(first:100){nodes{pullRequest{number title commits(first:2)"
               "{nodes{commit{messageHeadline messageBody}}}}}}}}}}")

def commit_subject(commit):
    """The whole subject line; GitHub cuts a long headline with an ellipsis and starts the body with the rest."""
    head, body = commit["messageHeadline"], commit.get("messageBody") or ""
    if head.endswith("\u2026") and body.startswith("\u2026"):
        return head[:-1] + body.split("\n", 1)[0][1:]
    return head


OPEN_STACKS_QUERY = ("query{repository(owner:\"{o}\",name:\"{r}\"){pullRequests(states:OPEN,first:100,"
                     "orderBy:{field:CREATED_AT,direction:DESC}){nodes{stack{number entries(first:100)"
                     "{nodes{pullRequest{number}}}}}}}}")


def stack_by_number(number, cwd):
    """The PR numbers of the open stack numbered *number*; GitHub has no lookup of a stack by its number."""
    try:
        repo = subprocess.run(["gh", "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner"], cwd=cwd,
                              capture_output=True, text=True, timeout=15).stdout.strip()
        owner, name = repo.split("/")
        query = OPEN_STACKS_QUERY.replace("{o}", owner).replace("{r}", name)
        out = subprocess.run(["gh", "api", "graphql", "-f", f"query={query}"], cwd=cwd, capture_output=True,
                             text=True, timeout=15)
        for node in json.loads(out.stdout)["data"]["repository"]["pullRequests"]["nodes"]:
            stack = node.get("stack")
            if stack and stack["number"] == number:
                return [e["pullRequest"]["number"] for e in stack["entries"]["nodes"]]
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return None
    return None


def gh_lookup(kind, number, cwd, cache):
    """A PR's title and commit subjects, or a stack's PR numbers; None when GitHub cannot tell."""
    fixture = os.environ.get("SKILL_GATE_GH_FIXTURE")
    if fixture:
        with open(fixture) as f:
            return json.load(f)[kind + "s"].get(str(number))
    try:
        if kind == "pr" and number in cache:
            return cache[number]
        if kind == "pr":
            out = subprocess.run(["gh", "pr", "view", str(number), "--json", "title,commits,url"], cwd=cwd,
                                 capture_output=True, text=True, timeout=15)
            pr = json.loads(out.stdout)
            return {"title": pr["title"], "commits": [commit_subject(c) for c in pr["commits"]], "url": pr["url"]}
        pr = gh_lookup("pr", number, cwd, cache)
        if pr is None:
            return stack_by_number(number, cwd)
        owner, repo = pr["url"].split("/")[3:5]
        out = subprocess.run(["gh", "api", "graphql", "-f", f"query={STACK_QUERY}", "-f", f"o={owner}",
                              "-f", f"r={repo}", "-F", f"n={number}"], cwd=cwd, capture_output=True, text=True,
                             timeout=15)
        nodes = json.loads(out.stdout)["data"]["repository"]["pullRequest"]["stack"]["entries"]["nodes"]
        for n in nodes:
            pr = n["pullRequest"]
            if "title" in pr and "commits" in pr:
                cache[pr["number"]] = {"title": pr["title"], "url": pr.get("url", ""),
                                       "commits": [commit_subject(c["commit"]) for c in pr["commits"]["nodes"]]}
        return [n["pullRequest"]["number"] for n in nodes]
    except (OSError, ValueError, KeyError, TypeError, IndexError, subprocess.SubprocessError):
        return None


def lost_marker_gate(command, cwd):
    """Deny a squash merge whose one-commit branch would drop the title's [skip deploy].

    With one commit, GitHub titles the squash with the commit subject, and the deploy
    orchestrator reads only that subject.
    """
    # Stack members read by STACK_QUERY: the hook has 10 s, and one `gh pr view` per member took 21 s for 36 PRs.
    cache = {}
    for seg in segments(command):
        m = re.search(MERGE + r"(?:\s+--?\S+)*\s+(\d+)", seg)
        if not re.search(MERGE, seg):
            continue
        number = int(m.group(2)) if m else None
        members = [number] if number and m.group(1) == "pr" else None
        if number and m.group(1) == "stack":
            stack = gh_lookup("stack", number, cwd, cache)
            # A number outside its own list is the stack's number: every member merges.
            members = (stack[:stack.index(number) + 1] if number in stack else stack) if stack else None
        with ThreadPoolExecutor(max_workers=8) as pool:
            prs = list(zip(members or [], pool.map(lambda n: gh_lookup("pr", n, cwd, cache), members or [])))
        if not members or any(pr is None for _, pr in prs):
            return {"additionalContext": (
                f"Merge check: could not read the PRs of `{seg}`. Before merging, make sure every PR whose "
                f"title carries {SKIP_MARKER} and whose branch has one commit has the marker in that commit's "
                "subject too.")}
        lost = [f"#{n}" for n, pr in prs if SKIP_MARKER in pr["title"] and len(pr["commits"]) == 1
                and SKIP_MARKER not in pr["commits"][0]]
        if lost:
            return {"permissionDecision": "deny", "permissionDecisionReason": (
                f"Blocked: {', '.join(lost)}: each branch has one commit, so its squash takes the commit subject, "
                f"not the title, and loses {SKIP_MARKER}. Amend the commit subject to carry the marker, push, and merge "
                "again (see the `pull-requests` skill).")}
    return None


GH_MERGE = r"\bgh\s+(pr|stack)\s+merge\b"


class GhNeeded:
    """on_pre_tool stopped before the gh checks; they run with the state lock released."""

    def __init__(self, missing, names):
        self.missing, self.names, self.pending = missing, names, []


def bash_command(data):
    command = (data.get("tool_input") or {}).get("command", "") if data.get("tool_name") == "Bash" else ""
    return command if isinstance(command, str) else ""


def gh_checks(data):
    command = bash_command(data)
    return lost_marker_gate(command, data.get("cwd")) if re.search(GH_MERGE, command) else None


def on_pre_tool(data, state, path, pending, env):
    agent_type = data.get("agent_type")
    main_session = not data.get("agent_id")
    skill_gated = main_session or agent_type in GATED_AGENT_TYPES
    edited_before = list(state.get("edited", []))
    need, blocks = required_for(data.get("tool_name", ""), data.get("tool_input") or {}, data.get("cwd"), state, main_session, env)
    if state.get("edited", []) != edited_before:
        save_state(path, state)
    if blocks:
        return emit("PreToolUse", pending, permissionDecision="deny", permissionDecisionReason=" ".join(blocks))
    tool, tool_input = data.get("tool_name", ""), data.get("tool_input") or {}
    missing = [s for s in need if s.split(":")[-1] not in state["loaded"]]
    if not skill_gated:
        missing = []
    elif not main_session:
        hinted = state.setdefault("hinted", [])
        new = [s for s in missing if s not in hinted]
        for s in new:
            desc = skill_description(s)
            pending.append(f"Skill gate: `{s}` governs this step. " + (desc or "Invoke it if you can."))
        hinted += new
        if new:
            save_state(path, state)
        missing = []
    fresh = [s for s in missing if s not in state["denied"]]
    if any(s not in CONTEXT_SKILLS for s in fresh):
        extra = [s for s in companions(tool, tool_input, need)
                 if s.split(":")[-1] not in state["loaded"] and s not in state["denied"]]
        missing += extra
        fresh += extra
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
            and len(" ".join(pending + [context])) <= CONTEXT_CAP
        if as_context:
            pending.append(context)
            missing = []
    if fresh and not as_context:
        lines = []
        if texts:
            lines.append(f"Skill gate: the rules of {', '.join(f'`{s}`' for s in texts)} follow below and now count "
                         "as loaded, so do not invoke them with the Skill tool. Follow them, then retry this exact call.")
        if rest:
            lines.append(f"Skill gate: invoke the {', '.join(f'`{s}`' for s in rest)} skill(s) with the Skill tool "
                         "first, then retry this exact call. The skill holds the rules for this step.")
        return emit("PreToolUse", pending, permissionDecision="deny",
                    permissionDecisionReason="\n\n".join([" ".join(lines)] + list(texts.values())))
    if re.search(GH_MERGE, bash_command(data)):
        return GhNeeded(missing, names)
    return finish_pre_tool(data, state, path, pending, None, missing, names)


def finish_pre_tool(data, state, path, pending, marker, missing, names):
    if marker and "permissionDecision" in marker:
        return emit("PreToolUse", pending, **marker)
    if marker:
        pending.append(marker["additionalContext"])
    if missing:
        return emit("PreToolUse", pending, additionalContext=(
            f"Skill gate: {names} is still not loaded. Follow its rules; invoke it now if you can."))


PASTED = re.compile(r"<pasted_content\b[^>]*>.*?</pasted_content(?:\s[^>]*)?>", re.S)
AGENT_MESSAGE = re.compile(r"<agent-message\b[^>]*>.*?</agent-message>", re.S)


def on_prompt(data, env):
    raw = data.get("prompt", "")
    typed, pasted_blocks = PASTED.subn("", raw)
    typed = AGENT_MESSAGE.sub("", typed)
    try:
        save_state(os.path.join(state_dir(env), "last-prompt-meta.json"),
                   {"length": len(raw), "pasted_blocks": pasted_blocks})
    except OSError:
        pass
    prompt = typed.lower()
    hits = [skill for skill, pattern in PROMPT_HINTS if re.search(pattern, prompt)]
    if hits:
        names = ", ".join(f"`{s}`" for s in hits)
        return emit("UserPromptSubmit", [], additionalContext=(
            f"Skill hint: this prompt may need the {names} skill(s). If one applies, invoke it before "
            "the step its description names."))


def handle(payload, env):
    CALL.env = env
    try:
        event = payload.get("hook_event_name")
        if event == "UserPromptSubmit":
            return on_prompt(payload, env)
        path = state_path(payload, env)
        with state_lock(path, env):
            out = on_state_event(event, payload, path, env)
        if isinstance(out, GhNeeded):
            checks = gh_checks(payload)
            with state_lock(path, env):
                state = load_state(path)
                out = with_pending(finish_pre_tool(payload, state, path, out.pending, checks, out.missing, out.names),
                                   out.pending)
        return out
    finally:
        CALL.env = {}


def with_pending(out, pending):
    return emit("PreToolUse", pending, additionalContext="") if out is None and pending else out


def on_state_event(event, payload, path, env):
    state = load_state(path)
    if event == "PostToolUse":
        on_post_tool(payload, state, path)
    elif event == "SessionStart" and payload.get("source") == "compact":
        on_compact(state, path)
    elif event == "PreToolUse":
        pending = []
        out = on_pre_tool(payload, state, path, pending, env)
        if isinstance(out, GhNeeded):
            out.pending = pending
            return out
        return with_pending(out, pending)
    return None


def main():
    hooklib.run(handle)


if __name__ == "__main__":
    main()
