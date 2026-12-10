#!/usr/bin/env python3
"""PreToolUse: put a heavy command (tests, builds) behind a heavy_queue.py wait line; deny what it cannot hold."""
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
try:
    import heavy_queue
except ImportError:
    heavy_queue = None
try:
    import vm_ondemand
except ImportError:
    vm_ondemand = None
import hooklib  # noqa: E402

SIDE_EFFECTS = True
REWRITES = True
FAIL_MODE = "deny"
TIME_LIMIT = 6
MIN_AVAILABLE_MB = 2048
MAX_RUNNING = 2
MAX_COMMAND_LEN = 100_000
# A tool is {"kind", "program" (regex that must match the whole program name), "sub" (optional list: the first
# positional word must be one of them)}; the first match wins. Kinds: test, typecheck, build, server, vm, exclusive.
DEFAULT_TOOLS = [
    {"kind": "test", "program": "pytest|py\\.test|jest|vitest|mocha|rspec|phpunit"},
    {"kind": "test", "program": "go|cargo|dotnet|mvnw?|gradlew?", "sub": ["test"]},
    {"kind": "typecheck", "program": "tsc|mypy|pyright"},
    {"kind": "typecheck", "program": "cargo", "sub": ["check"]},
    {"kind": "server", "program": "next", "sub": ["dev", "start"]},
    {"kind": "server", "program": "webpack", "sub": ["serve"]},
    {"kind": "build", "program": "next|vite", "sub": ["build"]},
    {"kind": "build", "program": "webpack"},
    {"kind": "build", "program": "go|cargo", "sub": ["build"]},
    {"kind": "build", "program": "mvnw?", "sub": ["package"]},
    {"kind": "build", "program": "gradlew?", "sub": ["build"]},
    {"kind": "server", "program": "uvicorn|gunicorn|vite"},
    {"kind": "server", "program": "flask", "sub": ["run"]},
    {"kind": "server", "program": "manage\\.py", "sub": ["runserver"]},
    {"kind": "server", "program": "rails", "sub": ["server", "s"]},
    {"kind": "server", "program": "go|cargo", "sub": ["run"]},
]
# Settings of the section "heavy_job_gate" in the hooks config file; each key replaces its default.
#   tools, script_kinds (package script name -> kind), test_scripts, e2e_script_prefix, light_flags, server_kinds,
#   container_tools, container_scripts, serve_script (a script name) and serve_dirs (folder name -> kind),
#   named_files, worker_caps, merged_job, db_probe.
#   named_files: [{"tool": regex or "", "scripts": bool, "pattern": regex of one test file, "value_options": [...],
#     "wide_flags": [...], "wide_prefixes": [...], "hook_tests": regex}]: a run of at most 3 such files is light.
#   worker_caps: [{"tool": regex, "scripts": bool, "flag": regex, "max": n, "max_percent": n, "hint": text}]: a
#     matching run without a flag value of at most max is denied; the hint shows the right form.
#   merged_job: {"tool": regex, "scripts": bool, "process": regex}: running processes of that tool, and processes that
#     match the process regex (worker processes), count together as one job.
#   db_probe: {"command": one shell line with {port}, "note": text with {port}}; the port comes from vm_ondemand.
CONFIG = hooklib.load_config("heavy_job_gate", {
    "tools": DEFAULT_TOOLS,
    "script_kinds": {"build": "build", "dev": "server", "typecheck": "typecheck"},
    "test_scripts": ["test", "t", "tst"], "e2e_script_prefix": "test:e2e",
    "light_flags": ["--version", "--help", "-h"], "server_kinds": ["server", "vm"],
    "container_tools": ["docker", "docker-compose", "podman", "podman-compose"], "container_scripts": [],
    "serve_script": "", "serve_dirs": {}, "named_files": [], "worker_caps": [], "merged_job": {},
    "db_probe": {"command": "", "note": "The gate added a check that the test database answers on port {port}; "
                 "exit 125 means it is down. Keep the line when you send the call again."},
})
NPM_RUN = {"run", "run-script", "rum", "urn"}
EXECUTOR_VALUE_OPTIONS = {"-p", "--package", "-c", "--call"}
COUNTED = {"test", "build", "typecheck", "exclusive"}
LIGHT_KINDS = {"test", "typecheck", "build", "server"}
HOOKS_DIR = os.path.realpath(os.path.expanduser("~/.claude/hooks"))
LIGHT_FLAGS = set(CONFIG["light_flags"])
MAX_NAMED_FILES = 3
TYPECHECK_MIN_AVAILABLE_MB = 3072
PACKAGE_MANAGERS = {"pnpm", "npm", "yarn", "bun"}
EXECUTORS = {"npx", "pnpx", "bunx"}
OPTIONS_WITH_VALUE = {"-C", "--dir", "--filter", "-F", "--prefix", "-w", "--workspace"}
PM_OPTIONS = {"pnpm": {"-C", "--dir", "--filter", "-F"}}
UVX_OPTIONS = {
    "--from", "--with", "-w", "--with-editable", "--with-requirements", "-c", "--constraints", "-b", "--build-constraints",
    "--overrides", "--env-file", "--python-platform", "--torch-backend", "--index", "--default-index", "-i", "--index-url",
    "--extra-index-url", "-f", "--find-links", "--index-strategy", "--keyring-provider", "-P", "--upgrade-package",
    "--upgrade-group", "--resolution", "--prerelease", "--prerelease-package", "--fork-strategy", "--exclude-newer",
    "--exclude-newer-package", "--no-sources-package", "--reinstall-package", "--link-mode", "-C", "--config-setting",
    "--config-settings-package", "--no-build-isolation-package", "--no-build-package", "--no-binary-package", "--cache-dir",
    "--refresh-package", "-p", "--python", "--color", "--allow-insecure-host", "--directory", "--project", "--config-file",
}
CONTAINER_OPTIONS = {"-c", "--context", "-H", "--host", "--config", "-l", "--log-level", "-f", "--file", "-p",
                  "--project-name", "--profile", "--env-file", "--project-directory", "--ansi", "--progress"}
SHELLS = {"sh", "bash", "zsh", "dash"}
SERVER_KINDS = set(CONFIG["server_kinds"])
SIMPLE_PREFIXES = {"time", "nohup", "exec", "command", "builtin", "if", "then", "do", "else", "elif", "while",
                   "until", "!", "{"}
# name -> (options that take a value, positional words before the command)
WRAPPERS = {
    "env": ({"-u", "--unset", "-C", "--chdir"}, 0),
    "timeout": ({"-s", "--signal", "-k", "--kill-after"}, 1),
    "gtimeout": ({"-s", "--signal", "-k", "--kill-after"}, 1),
    "nice": ({"-n", "--adjustment"}, 0),
    "caffeinate": ({"-t", "-w"}, 0),
    "sudo": ({"-u", "-g", "-p", "-C", "-D", "-U", "-r", "-t", "-T", "-h"}, 0),
}
FORKING_WRAPPERS = {"timeout", "gtimeout", "caffeinate", "sudo", "time"}
NON_COMMANDS = {"for", "case", "select", "function"}
OPERATORS = set(";&|()")
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
HEREDOC = re.compile(r"(?<!<)<<(-?)[ \t]*(?:'([^']*)'|\"([^\"]*)\"|\\?([A-Za-z_][\w.-]*))")
MERGED_TOOL = CONFIG["merged_job"].get("tool")
MERGED_PROCESS = re.compile(CONFIG["merged_job"]["process"]) if CONFIG["merged_job"].get("process") else None
APP_PREFIX = re.compile(r"(?:^|[\s;&|(])APP=([\w-]+)")
QUEUE_SCRIPT = os.path.join(os.path.dirname(os.path.realpath(__file__)), "heavy_queue.py")
WAIT_LINE = re.compile(r"^(\S+heavy_queue\.py) wait (q-\d{1,12}) \|\| exit 125$")
ENSURE_SCRIPT = os.path.join(os.path.dirname(os.path.realpath(__file__)), "vm_ondemand.py")
ENSURE_RE = re.compile(r"^(\S+vm_ondemand\.py) ensure \|\| exit 125$")
# Programs that only read or print a database marker: they need no running database.
DB_INSPECTORS = {"lsof", "grep", "egrep", "fgrep", "rg", "echo", "printf", "cat", "sed", "awk", "head", "tail", "less",
                 "nc", "git", "ps", "netstat", "which", "ls", "find"}
CONTAINER_TOOLS = set(CONFIG["container_tools"])
DB_COMMAND = CONFIG["db_probe"].get("command") or ""


def probe_line(at_port):
    return DB_COMMAND.replace("{port}", str(at_port))


def db_port():
    return vm_ondemand.port() if vm_ondemand else 0


PROBE_NOTE = CONFIG["db_probe"].get("note") or ""


def strip_heredocs(command):
    kept, pending = [], []
    for line in command.split("\n"):
        if pending:
            strip_tabs, word = pending[0]
            if (line.lstrip("\t") if strip_tabs else line) == word:
                pending.pop(0)
            continue
        kept.append(line)
        pending.extend((m.group(1) == "-", next(g for g in m.groups()[1:] if g is not None))
                       for m in HEREDOC.finditer(line))
    return "\n".join(kept)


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


def shell_command(words):
    """The string a `sh -c STR` style call runs, or None."""
    if not words or os.path.basename(words[0]) not in SHELLS:
        return None
    for i, word in enumerate(words[1:], 1):
        if not word.startswith("-"):
            return None
        if "c" in word[1:] and not word.startswith("--"):
            return words[i + 1] if i + 1 < len(words) else None
    return None


def expand(command, depth=0):
    """Every simple command in a command line, with `sh -c` strings parsed in place."""
    result = []
    for words in segments(strip_heredocs(command)):
        words = strip_prefix(words)
        inner = shell_command(words)
        if inner is not None and depth < 3:
            result.extend(expand(inner, depth + 1))
        elif words:
            result.append(words)
    return result


def nested_strings(command, depth=0):
    """The `sh -c` strings inside a command line, at the depths that expand() opens."""
    result = []
    for words in segments(strip_heredocs(command)):
        inner = shell_command(strip_prefix(words))
        if inner is not None and depth < 3:
            result.append(inner)
            result.extend(nested_strings(inner, depth + 1))
    return result


def strip_prefix(words):
    i = 0
    while i < len(words):
        word, name = words[i], os.path.basename(words[i])
        if ASSIGNMENT.match(word) or word in SIMPLE_PREFIXES:
            i += 1
        elif name in WRAPPERS:
            takes_value, count = WRAPPERS[name]
            i += 1
            while i < len(words) and words[i].startswith("-") and len(words[i]) > 1:
                i += 2 if words[i] in takes_value else 1
            while ASSIGNMENT.match(words[i] if i < len(words) else ""):
                i += 1
            i += count
        else:
            break
    return words[i:]


def positional(args, options=OPTIONS_WITH_VALUE):
    """Arguments that are not options or option values."""
    result, skip = [], False
    for arg in args:
        if skip:
            skip = False
        elif arg in options:
            skip = True
        elif not arg.startswith("-"):
            result.append(arg)
    return result


def first_positional(args, options=OPTIONS_WITH_VALUE):
    """The index of the first argument that is not an option or option value."""
    skip = False
    for i, arg in enumerate(args):
        if skip:
            skip = False
        elif arg in options:
            skip = True
        elif not arg.startswith("-"):
            return i
    return None


def after(args, word):
    return args[args.index(word) + 1:]


def script_kind(name, rest):
    """(kind, tool name) of a program or script name with its arguments, or (None, None)."""
    path, base = name, os.path.basename(name)
    stem = re.sub(r"\.[cm]?js$", "", base)
    pos = positional(rest)
    for tool in CONFIG["tools"]:
        direct = re.fullmatch(tool["program"], base)
        via_js = base != stem and re.fullmatch(tool["program"], stem) \
            and os.path.basename(os.path.dirname(os.path.dirname(path))) == stem
        if (direct or via_js) and ("sub" not in tool or (pos and pos[0] in tool["sub"])):
            return tool["kind"], stem if via_js else base
    return None, None


def serve_kind(script, cwd):
    """The kind of a repo's serve script, by the name of the folder two levels above it (config serve_dirs)."""
    parts = os.path.normpath(os.path.join(cwd or "/", script)).split(os.sep)
    side = parts[-3] if len(parts) >= 3 else ""
    return CONFIG["serve_dirs"].get(side, "server")


def test_tool_words():
    return "|".join(t["program"] for t in CONFIG["tools"] if t["kind"] == "test" and "sub" not in t) or "(?!)"


def script_runs_test(script, cwd):
    """False only when a readable package.json shows that the script runs something other than a test tool."""
    try:
        with open(os.path.join(cwd or "/", "package.json")) as handle:
            body = json.load(handle)["scripts"][script]
    except (OSError, ValueError, KeyError, TypeError):
        return True
    if not isinstance(body, str):
        return True
    return bool(re.search(rf"\b(?:{test_tool_words()})\b|\b(?:npm|pnpm|yarn|bun)\b", body))


def script_body(script, cwd):
    try:
        with open(os.path.join(cwd or "/", "package.json")) as handle:
            body = json.load(handle)["scripts"][script]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return body if isinstance(body, str) else None


def script_name_kind(script, cwd=None):
    prefix = CONFIG["e2e_script_prefix"]
    if script in CONFIG["test_scripts"] or (script.startswith("test:") and not (prefix and script.startswith(prefix))):
        return ("test", False) if script_runs_test(script, cwd) else (None, False)
    if prefix and script.startswith(prefix):
        return "e2e", True
    known = CONFIG["script_kinds"].get(script)
    if known:
        return known, True
    return ("test", False) if re.search(rf"\b(?:{test_tool_words()})\b", script_body(script, cwd) or "") else (None, True)


def classify(words, cwd=None):
    """Return (kind, via_wrapper, args) for a command, or (None, False, [])."""
    return classify_tool(words, cwd)[:3]


def classify_tool(words, cwd=None):
    """Return (kind, via_wrapper, args, tool) for a command; tool is the program name, or None for a package script."""
    words = strip_prefix(words)
    if not words or words[0] in NON_COMMANDS:
        return None, False, [], None
    prog, rest = os.path.basename(words[0]), words[1:]
    if re.match(r"^python[0-9.]*$", prog) or prog == "node":
        if prog != "node" and "-m" in rest and rest.index("-m") + 1 < len(rest):
            i = rest.index("-m")
            kind, tool = script_kind(rest[i + 1], rest[i + 2:])
            return kind, False, rest[i + 2:], tool
        pos = positional(rest)
        if pos and os.path.basename(pos[0]) in PACKAGE_MANAGERS:
            return classify_tool(rest[rest.index(pos[0]):], cwd)
        if pos:
            tail = after(rest, pos[0])
            kind, tool = script_kind(pos[0], tail)
            return kind, False, tail, tool
        return None, False, [], None
    direct, tool = script_kind(prog, rest)
    if direct:
        return direct, False, rest, tool
    if CONFIG["serve_script"] and prog == CONFIG["serve_script"]:
        return serve_kind(words[0], cwd), False, rest, None
    if prog in SHELLS and shell_command(words) is None:
        start = first_positional(rest, set())
        if start is not None:
            return classify_tool(rest[start:], cwd)
    if prog in {"uv", "poetry"}:
        pos = positional(rest)
        if pos and pos[0] == "run":
            tail = after(rest, "run")
            while tail and tail[0].startswith("-"):
                tail = tail[1:]
            kind, _, args, tool = classify_tool(tail, cwd)
            return kind, True, args, tool
    if prog == "uvx":
        start = first_positional(rest, UVX_OPTIONS)
        if start is not None:
            kind, _, args, tool = classify_tool([rest[start].split("@")[0]] + rest[start + 1:], cwd)
            return kind, True, args, tool
    if prog in EXECUTORS:
        tail = rest
        while tail and tail[0].startswith("-"):
            tail = tail[2:] if tail[0] in EXECUTOR_VALUE_OPTIONS else tail[1:]
        kind, _, args, tool = classify_tool(tail, cwd)
        return kind, True, args, tool
    if prog in PACKAGE_MANAGERS:
        pos = positional(rest, PM_OPTIONS.get(prog, OPTIONS_WITH_VALUE))
        if not pos:
            return None, False, [], None
        sub = pos[0]
        if sub in NPM_RUN and len(pos) > 1:
            kind, wrapped = script_name_kind(pos[1], cwd)
            return kind, wrapped, after(rest, pos[1]), None
        if sub in {"exec", "dlx"}:
            kind, _, args, tool = classify_tool(after(rest, sub), cwd)
            return kind, True, args, tool
        kind, wrapped = script_name_kind(sub, cwd)
        if kind:
            return kind, wrapped, after(rest, sub), None
        direct, tool = script_kind(sub, after(rest, sub))
        if direct:
            return direct, False, after(rest, sub), tool
    if prog in CONTAINER_TOOLS:
        compose_style = prog.endswith("-compose")
        pos = positional(rest, CONTAINER_OPTIONS)
        if not compose_style and (pos[:1] in (["run"], ["start"], ["build"]) or pos[:2] == ["buildx", "build"]):
            return "container", False, [], None
        if not compose_style and pos[:1] == ["compose"]:
            pos = pos[1:]
        elif not compose_style:
            pos = []
        if pos[:1] in (["up"], ["start"], ["build"]):
            return "container", False, [], None
    return None, False, [], None


def named_rule(part):
    """The named_files setting for a heavy part, or None."""
    tool = part.get("tool")
    for rule in CONFIG["named_files"]:
        if (tool is None and rule.get("scripts")) or (tool is not None and re.fullmatch(rule.get("tool") or "(?!)", tool)):
            return rule
    return None


def hook_tests_only(part):
    """Every test target is a test file of the config repo's own hooks."""
    rule = named_rule(part)
    if not rule or not rule.get("hook_tests"):
        return False
    targets = [a for a in positional(part["args"], set(rule.get("value_options", ()))) if not re.match(r"^\d*[<>]", a)]
    for target in targets:
        path = os.path.realpath(os.path.join(part["cwd"] or "/", os.path.expanduser(target.split("::")[0])))
        if os.path.dirname(path) != HOOKS_DIR or not re.match(rule["hook_tests"], os.path.basename(path)):
            return False
    return bool(targets)


def targets_of(part):
    """The named files or folders of a test run, redirects left out."""
    rule = named_rule(part)
    if not rule:
        return []
    kept, skip = [], False
    for a in positional(part["args"], set(rule.get("value_options", ()))):
        if skip:
            skip = False
        elif re.fullmatch(r"\d*(>>?|<)", a):
            skip = True
        elif not re.match(r"^\d*[<>]", a):
            kept.append(a)
    return kept


def target_name(target):
    """A file or folder name as it is; any other argument value only as a hash, so no secret reaches a file."""
    if "://" not in target and re.fullmatch(r"[\w./@+-]+(::[\w\[\]./ -]*)?", target) and re.search(r"[/.]", target):
        return target
    return "#" + hashlib.sha256(target.encode()).hexdigest()[:12]


def named_files_only(part):
    """A test run of at most MAX_NAMED_FILES named test files, with no worker fan-out."""
    rule = named_rule(part)
    if not rule:
        return False
    args = part["args"]
    wide = set(rule.get("wide_flags", ()))
    prefixes = rule.get("wide_prefixes", ())
    if any(a.split("=")[0] in wide or any(a.startswith(x) for x in prefixes) for a in args):
        return False
    targets = targets_of(part)
    return 0 < len(targets) <= MAX_NAMED_FILES and all(
        re.search(rule["pattern"], t) and not re.search(r"[*?\[]", t.split("::")[0]) for t in targets)


def job_parts(command, cwd=None):
    """(heavy parts as dicts of kind, args, words, cwd, tool; count of other simple commands, `cd` left out)."""
    result, light = [], 0
    for words in expand(command):
        if os.path.basename(words[0]) == "cd":
            target = positional(words[1:])
            if target and cwd is not None:
                cwd = os.path.join(cwd, os.path.expanduser(target[0]))
            elif target:
                cwd = os.path.expanduser(target[0])
            continue
        kind, _, args, tool = classify_tool(words, cwd)
        part = {"kind": kind, "args": args, "words": words, "cwd": cwd, "tool": tool}
        if kind and not (kind in LIGHT_KINDS and LIGHT_FLAGS & set(args)) and not hook_tests_only(part):
            result.append(part)
        else:
            light += 1
    return result, light


def heavy_segments(command, cwd=None):
    """(kind, args) for every heavy simple command, light invocations left out."""
    return [(p["kind"], p["args"]) for p in job_parts(command, cwd)[0]]


def small_cap(value, rule):
    match = re.fullmatch(r"(\d+)(%?)", value or "")
    if not match:
        return False
    number = int(match.group(1))
    limit = rule.get("max_percent", 0) if match.group(2) else rule["max"]
    return 1 <= number <= limit


def has_worker_cap(words, rule):
    for i, word in enumerate(words):
        match = re.fullmatch(rf"(?:{rule['flag']})(?:=(.*))?", word)
        if match and small_cap(match.group(1) if match.group(1) is not None else (words[i + 1:i + 2] or [""])[0], rule):
            return True
    return False


def uncapped_rule(part):
    """The worker_caps setting that a heavy part breaks, or None."""
    tool = part.get("tool")
    for rule in CONFIG["worker_caps"]:
        applies = (rule.get("scripts") and part["kind"] == "test") if tool is None else re.fullmatch(rule["tool"], tool)
        if applies and not has_worker_cap(part["args"], rule):
            return rule
    return None


def available_mb():
    """Total memory minus Activity Monitor's Memory Used (heavy_queue.vm_used_mb), or None."""
    seam = os.environ.get("HEAVY_GATE_AVAILABLE_MB")
    if seam is not None:
        try:
            return int(seam)
        except ValueError:
            return None
    if heavy_queue is None:
        return None
    used = heavy_queue.vm_used_mb()
    return None if used is None else heavy_queue.total_mb() - used


def ps_lines():
    seam = os.environ.get("HEAVY_GATE_PS_FILE")
    try:
        if seam is not None:
            with open(seam) as handle:
                text = handle.read()
        else:
            out = subprocess.run(["ps", "-axo", "pid=,etime=,rss=,args="], capture_output=True, text=True, timeout=5)
            if out.returncode != 0:
                return None
            text = out.stdout
    except (OSError, subprocess.SubprocessError):
        return None
    lines = []
    for line in text.splitlines():
        parts = line.split(None, 3)
        if len(parts) == 4 and parts[0].isdigit() and parts[2].isdigit() and re.match(r"^[\d:.-]+$", parts[1]):
            lines.append((parts[0], parts[1], int(parts[2]), parts[3]))
    return lines or None


def running_jobs(lines):
    jobs, merged = [], None
    for pid, etime, rss, args in lines:
        try:
            words = shlex.split(args)
        except ValueError:
            words = args.split()
        if not words or shell_command(words) is not None or os.path.basename(words[0]) in FORKING_WRAPPERS:
            continue
        merge = bool(MERGED_PROCESS and MERGED_PROCESS.search(args))
        kind = "test"
        if not merge:
            kind, wrapped, _, tool = classify_tool(words)
            merge = bool(kind in COUNTED and (re.fullmatch(MERGED_TOOL, tool) if tool and MERGED_TOOL
                                              else tool is None and kind == "test" and CONFIG["merged_job"].get("scripts")))
            if wrapped and not merge:
                kind = None
        # A server is not a job; its memory counts in the memory rule.
        if kind not in COUNTED:
            continue
        if merge:
            if merged is None:
                merged = [pid, etime, 0, args]
                jobs.append(merged)
            merged[2] += rss
        else:
            jobs.append([pid, etime, rss, args])
    return jobs




def wait_line_job(command):
    """The job id when the first line is exactly this queue's wait line, else None."""
    match = WAIT_LINE.match(command.split("\n", 1)[0])
    if not match or os.path.realpath(os.path.expanduser(match.group(1))) != QUEUE_SCRIPT:
        return None
    return match.group(2)


def background(text):
    """An unquoted `&` that sends a command to the background: also `&|`, `&!`, `& >file` and `&` at a line end.
    `&&`, `&>`, `>&`, `<&` and `|&` are not."""
    quote, i = None, 0
    while i < len(text):
        c = text[i]
        if quote == "'":
            quote = None if c == "'" else quote
        elif quote == '"':
            if c == "\\":
                i += 1
            elif c == '"':
                quote = None
        elif c == "\\":
            i += 1
        elif c in "'\"":
            quote = c
        elif c == "#" and (i == 0 or text[i - 1] in " \t\n;&|()"):
            while i < len(text) and text[i] != "\n":
                i += 1
            continue
        elif c == "&":
            if text[i + 1:i + 2] == "&":
                i += 2
                continue
            if text[i + 1:i + 2] != ">" and not (i and text[i - 1] in "<>|"):
                return True
        i += 1
    return False


def unmeasurable(command):
    """A command with a background `&`, or one that does not parse, also inside a `sh -c` string: the queue
    cannot follow it."""
    for text in [command] + nested_strings(command):
        text = strip_heredocs(text)
        lex = shlex.shlex(text, posix=True, punctuation_chars=";&|()\n")
        lex.whitespace = " \t\r"
        lex.whitespace_split = True
        try:
            list(lex)
        except ValueError:
            return True
        if background(text):
            return True
    return False


def role(part):
    """("server" | "light" | "queue", queue kind) for one heavy part."""
    kind, words = part["kind"], part["words"]
    if kind in SERVER_KINDS or (kind == "container" and "build" not in words):
        return "server", None
    if named_files_only(part):
        return "light", kind
    return "queue", kind


def server_denial(level, free):
    if level >= heavy_queue.CRITICAL_PRESSURE:
        why = f"the memory pressure level is {level} (4 is critical)"
    elif level > heavy_queue.NORMAL_PRESSURE:
        why = f"the memory pressure level is {level} (2 is warn) and a queue job runs"
    else:
        why = f"less than 2 GB of memory stays free ({free / 1024:.1f} GB)"
    return deny_output(f"Blocked: {why}. This command does not end, so the heavy queue cannot hold it. Wait, or ask "
                       "the user. `heavy_queue.py status` shows the queue. Never kill another session's process.")


def server_lease(data, tool_input, command, parts, roles, cwd, env):
    """Allow a server under the server rule, behind a wait line that claims a lease of its expected peak."""
    session = data.get("session_id") if isinstance(data.get("session_id"), str) else None
    existing = wait_line_job(command)
    if existing and "\n" in command:
        command = command.split("\n", 1)[1]
        if session and heavy_queue.job_of(existing, session, command_key(session, command)):
            return None
    servers = [p for p, (r, _) in zip(parts, roles) if r == "server"]
    info = {"session": session, "agent": bool(data.get("agent_id")), "kinds": list(dict.fromkeys(p["kind"] for p in servers)),
            "targets": [], "fg": not tool_input.get("run_in_background"),
            "repo": heavy_queue.find_repo(servers[0]["cwd"] or cwd),
            "app": next(iter(APP_PREFIX.findall(command)), None), "label": command.strip().split("\n")[0]}
    if hooklib.past_deadline(env):
        return None
    result = heavy_queue.lease_server(info, command_key(session, command))
    if not result["allowed"]:
        return server_denial(result["pressure"], result["free"])
    job = result["id"]
    updated = dict(tool_input, command=f"{shlex.quote(QUEUE_SCRIPT)} wait {job} || exit 125\n{command}")
    note = (f"The heavy queue gave this server the lease {job}: its first line, `heavy_queue.py wait {job} || exit 125`, "
            "holds the server's expected memory until the server ends. Keep the line when you send the call again.")
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": updated, "additionalContext": note}}


def queue_decision(data, tool_input, command, parts, light_count, cwd, env):
    """The hook output for a heavy command, or None to let it run unchanged."""
    heavy = [(p["kind"], p["args"]) for p in parts]
    roles = [role(p) for p in parts]
    if any(r == "server" for r, _ in roles):
        return server_lease(data, tool_input, command, parts, roles, cwd, env)
    if unmeasurable(command):
        return legacy_output(parts)
    session = data.get("session_id") if isinstance(data.get("session_id"), str) else None
    agent = bool(data.get("agent_id"))
    foreground = not tool_input.get("run_in_background")
    existing = wait_line_job(command)
    if existing and session and "\n" in command:
        entry = heavy_queue.job_of(existing, session, command_key(session, command.split("\n", 1)[1]))
        if entry:
            return resend_output(tool_input, entry)
        if job_gone(existing):
            command = command.split("\n", 1)[1]
            parts, light_count = job_parts(command, cwd)
    kinds = list(dict.fromkeys(k for _, k in roles))
    queue_parts = [p for p, (r, _) in zip(parts, roles) if r == "queue"]
    first = (queue_parts or parts)[0]
    targets = sorted({target_name(t) for p in (queue_parts or parts) for t in targets_of(p)})
    info = {"session": session, "agent": agent, "kinds": kinds, "targets": targets, "fg": foreground,
            "repo": heavy_queue.find_repo(first["cwd"] or cwd),
            "scope": "suite" if queue_parts else "files", "app": next(iter(APP_PREFIX.findall(command)), None),
            "label": command.strip().split("\n")[0], "limit": heavy_queue.SUBAGENT_LIMIT if agent and foreground else None}
    if hooklib.past_deadline(env):
        return None
    if not queue_parts and heavy_queue.reserve_light(info):
        return None
    if hooklib.past_deadline(env):
        return None
    result = heavy_queue.enqueue(info, command_key(session, command))
    job = result["id"]
    updated = dict(tool_input, command=f"{shlex.quote(QUEUE_SCRIPT)} wait {job} || exit 125\n{command}")
    minutes = heavy_queue.minutes
    notes = []
    if result["too_large"]:
        notes.append(f"The heavy queue rejects job {job}: Too large for this laptop (needs {result['peak'] / 1024:.1f} GB). "
                     "The call exits with code 125. Ask the user.")
    elif result["admitted"]:
        notes.append(f"The heavy queue admitted this command as job {job}. Its first line, `heavy_queue.py wait {job} "
                     "|| exit 125`, holds the place; your command runs unchanged after it, in the same shell. Exit "
                     "code 125 with a `heavy-queue:` message on stderr is a queue failure.")
    elif agent and foreground:
        updated["timeout"] = heavy_queue.SUBAGENT_LIMIT * 1000
        notes.append(f"Queued as job {job}, position {result['position']}, {minutes(result['eta'])}. This call waits "
                     "in the foreground, then runs your command unchanged in the same shell. If it exits with code 125 "
                     "and \"Still queued\", send the same command again: the job keeps its place for 5 minutes.")
    else:
        updated["run_in_background"] = True
        notes.append(f"Queued as job {job}, position {result['position']}, {minutes(result['eta'])}. You get a "
                     "notification when it ends. Keep working. Do not poll: a waiting job is not a running job.")
    if agent and foreground and not result["too_large"] \
            and result["dur"] + heavy_queue.LIMIT_MARGIN > heavy_queue.SUBAGENT_LIMIT:
        notes.append(f"Its expected run time ({minutes(result['dur'])}) is over the 10-minute limit of this call. "
                     "Ask the main session to run it.")
    if light_count and queue_parts:
        notes.append("The whole command waits in the queue, also its light parts.")
    if result["urgent"] and not result["admitted"]:
        notes.append(f"Urgent session(s) go first: {', '.join(s[:8] for s in result['urgent'])}.")
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": updated,
                                   "additionalContext": " ".join(notes)}}


def job_gone(job_id):
    """True when the queue has no entry with this id, for example a park that prune-parked removed."""
    try:
        path = heavy_queue.home()
        with heavy_queue.locked(path, 2):
            state = heavy_queue.load_state(path)
    except Exception:
        return False
    return heavy_queue.find(state, job_id) is None


def command_key(session, command):
    return hashlib.sha256(f"{session}\0{command}".encode()).hexdigest()[:24]


def resend_output(tool_input, entry):
    """A resent call that already carries its own wait line: run it unchanged, with the same timing as before."""
    updates = {}
    if entry.get("limit"):
        if not isinstance(tool_input.get("timeout"), int) or tool_input["timeout"] < heavy_queue.SUBAGENT_LIMIT * 1000:
            updates["timeout"] = heavy_queue.SUBAGENT_LIMIT * 1000
    elif entry["state"] in ("waiting", "parked") and not tool_input.get("run_in_background"):
        updates["run_in_background"] = True
    if not updates:
        return None
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": dict(tool_input, **updates)}}


def deny_output(reason):
    return {"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}}


def legacy_output(parts):
    """The deny rules from before the queue: for background commands, a broken queue state or a queue failure."""
    available = available_mb()
    lines = ps_lines()
    if available is None or lines is None:
        return None
    jobs = running_jobs(lines)
    reasons = []
    if available < MIN_AVAILABLE_MB:
        reasons.append(f"only {available / 1024:.1f} GB of memory is available (the minimum is {MIN_AVAILABLE_MB / 1024:g} GB)")
    # One tsc process without workers; it waited behind other sessions' suites in four sessions.
    small = all(named_files_only(part) or (part["kind"] == "typecheck" and available >= TYPECHECK_MIN_AVAILABLE_MB) for part in parts)
    if len(jobs) >= MAX_RUNNING and not small:
        reasons.append(f"{len(jobs)} heavy jobs already run (the maximum is {MAX_RUNNING - 1})")
    if not reasons:
        return None
    listing = "\n".join(f"  pid {pid}  {etime}  {rss // 1024} MB  {args[:80]}" for pid, etime, rss, args in jobs)
    return deny_output(f"Blocked: {'; '.join(reasons)}. Available memory: {available / 1024:.1f} GB. Running heavy jobs:\n{listing or '  none'}\n"
                       "Wait for them to finish, or ask the user. Never kill another session's process.")


def ensure_line(line):
    match = ENSURE_RE.match(line)
    return bool(match) and os.path.realpath(os.path.expanduser(match.group(1))) == ENSURE_SCRIPT


def vm_program(name):
    return any(t["kind"] == "vm" and re.fullmatch(t["program"], os.path.basename(name)) for t in CONFIG["tools"])


def container_use(command):
    for words in expand(command):
        names = [words[0]]
        if os.path.basename(words[0]) in SHELLS:
            names += [w for w in words[1:] if not w.startswith("-")][:1]
        if any(os.path.basename(n) in CONTAINER_TOOLS or vm_program(n) or n.endswith(tuple(CONFIG["container_scripts"]))
               for n in names):
            return True
    return False


def is_probe(line):
    return bool(DB_COMMAND) and bool(re.match("^" + re.escape(DB_COMMAND).replace(re.escape("{port}"), r"\d+") + "$", line))


def split_ensure(command):
    """The command without old ensure lines and probe lines at its head, or behind a wait line; container work keeps
    its ensure lines."""
    lines = command.split("\n")
    head = i = 1 if wait_line_job(command) else 0
    while i < len(lines) - 1 and (ensure_line(lines[i]) or is_probe(lines[i])):
        i += 1
    kept = [line for line in lines[head:i] if not is_probe(line)] if container_use("\n".join(lines[i:])) else []
    return "\n".join(lines[:head] + kept + lines[i:])


def needs_database(command):
    if vm_ondemand is None or not DB_COMMAND:
        return False
    for text in [command] + nested_strings(command):
        for words in segments(strip_heredocs(text)):
            program = strip_prefix(words)
            if program and (os.path.basename(program[0]) in DB_INSPECTORS or vm_program(program[0]) or shell_command(program) is not None):
                continue
            if vm_ondemand.needs_database_words(words):
                return True
    return False


def with_probe(output, tool_input, original, database):
    """Put the probe line before the command, behind a wait line, when it uses the test database; a deny stays as it is."""
    hook = (output or {}).get("hookSpecificOutput", {})
    if hook.get("permissionDecision") == "deny":
        return output
    updated = dict(hook.get("updatedInput") or tool_input)
    first, _, rest = updated["command"].partition("\n")
    at_port = db_port()
    line = probe_line(at_port) if database else None
    if database and rest and wait_line_job(first):
        updated["command"] = f"{first}\n{line}\n{rest}"
    elif database:
        updated["command"] = f"{line}\n{updated['command']}"
    if output is None and updated["command"] == original and updated == dict(tool_input, command=original):
        return None
    context = " ".join(c for c in (hook.get("additionalContext"), PROBE_NOTE.replace("{port}", str(at_port)) if database else None) if c)
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": updated, "additionalContext": context}}


def handle(data, env):
    if not isinstance(data, dict) or data.get("tool_name") != "Bash":
        return None
    tool_input = data.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str) or len(command) > MAX_COMMAND_LEN:
        return None
    cwd = data.get("cwd")
    cwd = cwd if isinstance(cwd, str) else None
    original = command
    command = split_ensure(command)
    tool_input = dict(tool_input, command=command)
    parts = [{"kind": "unknown", "args": [], "words": [], "cwd": None, "tool": None}]
    output, database = None, False
    try:
        try:
            parts, light_count = job_parts(command, cwd)
        except RecursionError:
            return deny_output("Blocked: the gate cannot parse this command (it nests too deep). Split it into simpler commands.")
        try:
            database = needs_database(command)
        except Exception:  # a marker bug must not send a light command to the old deny rules
            database = False
        if not parts:
            return with_probe(None, tool_input, original, database)
        broken = next((r for r in map(uncapped_rule, parts) if r), None)
        if broken:
            return deny_output(f"Blocked: {broken.get('label') or 'this test run'} without a worker cap of "
                               f"{broken['max']} or less can use every core and crash the laptop. "
                               f"Run it as: `... {broken.get('hint', '')}`.")
        if heavy_queue is None:
            raise RuntimeError("heavy_queue.py does not import")
        output = queue_decision(data, tool_input, command, parts, light_count, cwd, env)
    except Exception:  # any gate or queue bug falls back to the old deny rules, never to an unchecked pass
        try:
            output = legacy_output(parts)
        except Exception:
            output = deny_output("Blocked: the heavy gate failed on this command. Simplify the command, or ask the user.")
    if database or (output is None and command != original):
        output = with_probe(output, tool_input, original, database)
    return output or None


def main():
    hooklib.run(handle)


if __name__ == "__main__":
    main()
