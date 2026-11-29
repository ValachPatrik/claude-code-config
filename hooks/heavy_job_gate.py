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
    import colima_ondemand
except ImportError:
    colima_ondemand = None

MIN_FREE_PCT = 30
MAX_RUNNING = 2
MAX_COMMAND_LEN = 100_000
JEST_FLAGS = "--maxWorkers=4 --workerIdleMemoryLimit=512MB --coverage=false"
MAX_JEST_WORKERS = 4
MAX_JEST_PERCENT = 40
NPM_RUN = {"run", "run-script", "rum", "urn"}
EXECUTOR_VALUE_OPTIONS = {"-p", "--package", "-c", "--call"}
COUNTED = {"pytest", "jest", "next", "tsc", "databuild"}
LIGHT_KINDS = {"pytest", "jest", "tsc", "next", "uvicorn"}
HOOKS_DIR = os.path.realpath(os.path.expanduser("~/.claude/hooks"))
PYTEST_OPTIONS = {"-k", "-m", "-p", "-c", "-o", "--tb", "--rootdir"}
LIGHT_FLAGS = {"--version", "--help", "-h", "--collect-only", "--co", "--listTests", "--showConfig"}
MAX_NAMED_FILES = 3
TYPECHECK_MIN_FREE_PCT = 40
JEST_OPTIONS = {"-t", "--testNamePattern", "-c", "--config", "--selectProjects", "--rootDir", "-w"}
JEST_WIDE_FLAGS = {"--findRelatedTests", "--onlyChanged", "-o", "--changedSince", "--testPathPattern",
                   "--testPathPatterns", "--all", "--watch", "--watchAll", "--projects"}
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
DOCKER_OPTIONS = {"-c", "--context", "-H", "--host", "--config", "-l", "--log-level", "-f", "--file", "-p",
                  "--project-name", "--profile", "--env-file", "--project-directory", "--ansi", "--progress"}
SHELLS = {"sh", "bash", "zsh", "dash"}
SERVER_KINDS = {"colima", "uvicorn", "serve"}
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
JEST_PROCESS = re.compile(r"/node_modules/jest-worker/|(?:\.bin/jest|/jest/bin/jest\.js)(?:\s|$)")
APP_PREFIX = re.compile(r"(?:^|[\s;&|(])APP=([\w-]+)")
QUEUE_SCRIPT = os.path.join(os.path.dirname(os.path.realpath(__file__)), "heavy_queue.py")
WAIT_LINE = re.compile(r"^(\S+heavy_queue\.py) wait (q-\d{1,12}) \|\| exit 125$")
ENSURE_SCRIPT = os.path.join(os.path.dirname(os.path.realpath(__file__)), "colima_ondemand.py")
ENSURE_LINE = f"{shlex.quote(ENSURE_SCRIPT)} ensure || exit 125"
ENSURE_RE = re.compile(r"^(\S+colima_ondemand\.py) ensure \|\| exit 125$")
# Programs that only read or print a Postgres marker: they need no running database.
PG_INSPECTORS = {"lsof", "grep", "egrep", "fgrep", "rg", "echo", "printf", "cat", "sed", "awk", "head", "tail", "less",
                 "nc", "colima", "git", "ps", "netstat", "which", "ls", "find"}
ENSURE_TIMEOUT_MS = 600_000
ENSURE_NOTE = ("The gate added `colima_ondemand.py ensure || exit 125`: it starts the test Postgres VM (Colima) when it "
               "is stopped, and waits when memory is low. Keep the line when you send the call again.")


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
    path, name = name, os.path.basename(name)
    if name in {"pytest", "py.test"}:
        return "pytest"
    if name == "jest" or (name == "jest.js" and os.path.basename(os.path.dirname(os.path.dirname(path))) == "jest"):
        return "jest"
    if name == "tsc":
        return "tsc"
    if name == "data_build":
        return "databuild"
    if name == "uvicorn":
        return "uvicorn"
    pos = positional(rest)
    if name == "next" and pos and pos[0] in {"build", "dev", "start"}:
        return "next"
    return None


def serve_kind(script, cwd):
    """A repo's serve.sh starts `next dev` in frontend/ and uvicorn in backend/."""
    parts = os.path.normpath(os.path.join(cwd or os.getcwd(), script)).split(os.sep)
    side = parts[-3] if len(parts) >= 3 else ""
    return {"frontend": "next", "backend": "uvicorn"}.get(side, "serve")


def script_runs_jest(script, cwd):
    """False only when a readable package.json shows that the script runs something other than jest."""
    try:
        with open(os.path.join(cwd or os.getcwd(), "package.json")) as handle:
            body = json.load(handle)["scripts"][script]
    except (OSError, ValueError, KeyError, TypeError):
        return True
    if not isinstance(body, str):
        return True
    return bool(re.search(r"\bjest\b|\b(?:npm|pnpm|yarn|bun)\b", body))


def script_body(script, cwd):
    try:
        with open(os.path.join(cwd or os.getcwd(), "package.json")) as handle:
            body = json.load(handle)["scripts"][script]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return body if isinstance(body, str) else None


def script_name_kind(script, cwd=None):
    if script in {"test", "t", "tst", "jest"} or (script.startswith("test:") and not script.startswith("test:e2e")):
        return ("jest", False) if script_runs_jest(script, cwd) else (None, False)
    if script.startswith("test:e2e"):
        return "playwright", True
    known = {"build": "next", "dev": "next", "typecheck": "tsc"}.get(script)
    if known:
        return known, True
    return ("jest", False) if re.search(r"\bjest\b", script_body(script, cwd) or "") else (None, True)


def classify(words, cwd=None):
    """Return (kind, via_wrapper, args) for a command, or (None, False, [])."""
    words = strip_prefix(words)
    if not words or words[0] in NON_COMMANDS:
        return None, False, []
    prog, rest = os.path.basename(words[0]), words[1:]
    if re.match(r"^python[0-9.]*$", prog) or prog == "node":
        if prog != "node" and "-m" in rest and rest.index("-m") + 1 < len(rest):
            i = rest.index("-m")
            return script_kind(rest[i + 1], rest[i + 2:]), False, rest[i + 2:]
        pos = positional(rest)
        if pos and os.path.basename(pos[0]) in PACKAGE_MANAGERS:
            return classify(rest[rest.index(pos[0]):], cwd)
        if pos:
            tail = after(rest, pos[0])
            return script_kind(pos[0], tail), False, tail
        return None, False, []
    direct = script_kind(prog, rest)
    if direct:
        return direct, False, rest
    if prog == "serve.sh":
        return serve_kind(words[0], cwd), False, rest
    if prog in SHELLS and shell_command(words) is None:
        start = first_positional(rest, set())
        if start is not None:
            return classify(rest[start:], cwd)
    if prog in {"uv", "poetry"}:
        pos = positional(rest)
        if pos and pos[0] == "run":
            tail = after(rest, "run")
            while tail and tail[0].startswith("-"):
                tail = tail[1:]
            kind, _, args = classify(tail, cwd)
            return kind, True, args
    if prog == "uvx":
        start = first_positional(rest, UVX_OPTIONS)
        if start is not None:
            kind, _, args = classify([rest[start].split("@")[0]] + rest[start + 1:], cwd)
            return kind, True, args
    if prog in EXECUTORS:
        tail = rest
        while tail and tail[0].startswith("-"):
            tail = tail[2:] if tail[0] in EXECUTOR_VALUE_OPTIONS else tail[1:]
        kind, _, args = classify(tail, cwd)
        return kind, True, args
    if prog in PACKAGE_MANAGERS:
        pos = positional(rest, PM_OPTIONS.get(prog, OPTIONS_WITH_VALUE))
        if not pos:
            return None, False, []
        sub = pos[0]
        if sub in NPM_RUN and len(pos) > 1:
            kind, wrapped = script_name_kind(pos[1], cwd)
            return kind, wrapped, after(rest, pos[1])
        if sub in {"exec", "dlx"}:
            kind, _, args = classify(after(rest, sub), cwd)
            return kind, True, args
        kind, wrapped = script_name_kind(sub, cwd)
        if kind:
            return kind, wrapped, after(rest, sub)
    if prog in {"docker", "docker-compose"}:
        pos = positional(rest, DOCKER_OPTIONS)
        if prog == "docker" and pos[:1] in (["run"], ["start"], ["build"]):
            return "docker", False, []
        if prog == "docker" and pos[:2] == ["buildx", "build"]:
            return "docker", False, []
        if prog == "docker" and pos[:1] == ["compose"]:
            pos = pos[1:]
        elif prog == "docker":
            pos = []
        if pos[:1] in (["up"], ["start"], ["build"]):
            return "docker", False, []
    if prog == "colima" and positional(rest)[:1] == ["start"]:
        return "colima", False, []
    return None, False, []


def hook_tests_only(args, cwd):
    """Every pytest target is a test file of the config repo's own hooks."""
    targets = [a for a in positional(args, PYTEST_OPTIONS) if not re.match(r"^\d*[<>]", a)]
    for target in targets:
        path = os.path.realpath(os.path.join(cwd or "/", os.path.expanduser(target.split("::")[0])))
        if os.path.dirname(path) != HOOKS_DIR or not re.match(r"test_\w+\.py$", os.path.basename(path)):
            return False
    return bool(targets)


def targets_of(kind, args):
    """The named files or folders of a pytest or jest run, redirects left out."""
    if kind not in {"pytest", "jest"}:
        return []
    kept, skip = [], False
    for a in positional(args, PYTEST_OPTIONS if kind == "pytest" else JEST_OPTIONS):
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


def named_files_only(kind, args):
    """A pytest or jest run of at most MAX_NAMED_FILES named test files, with no worker fan-out."""
    if kind == "pytest":
        if any(a == "--pyargs" or re.match(r"^(-n|--numprocesses)", a) for a in args):
            return False
        pattern = r"\.py(::.*)?$"
    elif kind == "jest":
        if any(a.split("=")[0] in JEST_WIDE_FLAGS for a in args):
            return False
        pattern = r"\.(test|spec)\.[cm]?[jt]sx?$"
    else:
        return False
    targets = targets_of(kind, args)
    return 0 < len(targets) <= MAX_NAMED_FILES and all(re.search(pattern, t) and not re.search(r"[*?\[]", t) for t in targets)


def job_parts(command, cwd=None):
    """(heavy parts as dicts of kind, args, words, cwd; count of other simple commands, `cd` left out)."""
    result, light = [], 0
    for words in expand(command):
        if os.path.basename(words[0]) == "cd":
            target = positional(words[1:])
            if target and cwd is not None:
                cwd = os.path.join(cwd, os.path.expanduser(target[0]))
            elif target:
                cwd = os.path.expanduser(target[0])
            continue
        kind, _, args = classify(words, cwd)
        if kind and not (kind in LIGHT_KINDS and LIGHT_FLAGS & set(args)) \
                and not (kind == "pytest" and hook_tests_only(args, cwd)):
            result.append({"kind": kind, "args": args, "words": words, "cwd": cwd})
        else:
            light += 1
    return result, light


def heavy_segments(command, cwd=None):
    """(kind, args) for every heavy simple command, light invocations left out."""
    return [(p["kind"], p["args"]) for p in job_parts(command, cwd)[0]]


def small_cap(value):
    match = re.fullmatch(r"(\d+)(%?)", value or "")
    if not match:
        return False
    number = int(match.group(1))
    return 1 <= number <= (MAX_JEST_PERCENT if match.group(2) else MAX_JEST_WORKERS)


def has_worker_cap(words):
    for i, word in enumerate(words):
        match = re.fullmatch(r"(?:--maxWorkers|--max-workers|-w)(?:=(.*))?", word)
        if match and small_cap(match.group(1) if match.group(1) is not None else (words[i + 1:i + 2] or [""])[0]):
            return True
    return False


def free_percent():
    seam = os.environ.get("HEAVY_GATE_FREE_PCT")
    if seam is not None:
        try:
            return int(seam)
        except ValueError:
            return None
    try:
        out = subprocess.run(["memory_pressure", "-Q"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.search(r"free percentage:\s*(\d+)%", out.stdout)
    return int(match.group(1)) if out.returncode == 0 and match else None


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
    jobs, jest = [], None
    for pid, etime, rss, args in lines:
        try:
            words = shlex.split(args)
        except ValueError:
            words = args.split()
        if not words or shell_command(words) is not None or os.path.basename(words[0]) in FORKING_WRAPPERS:
            continue
        if JEST_PROCESS.search(args):
            kind = "jest"
        else:
            kind, wrapped, _ = classify(words)
            if wrapped and kind != "jest":
                kind = None
        if kind not in COUNTED:
            continue
        if kind == "jest":
            if jest is None:
                jest = [pid, etime, 0, args]
                jobs.append(jest)
            jest[2] += rss
        else:
            jobs.append([pid, etime, rss, args])
    return jobs


def deny(reason):
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}}))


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
    if kind in SERVER_KINDS or (kind in {"next", "docker"} and "build" not in words):
        return "server", None
    if kind in {"pytest", "jest"} and named_files_only(kind, part["args"]):
        return "light", kind
    if kind == "databuild":
        return "queue", "databuild"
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


def server_lease(data, tool_input, command, parts, roles, cwd):
    """Allow a server under the server rule, behind a wait line that claims a lease of its expected peak."""
    if wait_line_job(command) and "\n" in command:
        command = command.split("\n", 1)[1]
    session = data.get("session_id") if isinstance(data.get("session_id"), str) else None
    servers = [p for p, (r, _) in zip(parts, roles) if r == "server"]
    info = {"session": session, "agent": bool(data.get("agent_id")), "kinds": list(dict.fromkeys(p["kind"] for p in servers)),
            "targets": [], "fg": not tool_input.get("run_in_background"),
            "repo": heavy_queue.find_repo(servers[0]["cwd"] or cwd or os.getcwd()),
            "app": next(iter(APP_PREFIX.findall(command)), None), "label": command.strip().split("\n")[0]}
    result = heavy_queue.lease_server(info, command_key(session, command))
    if not result["allowed"]:
        return server_denial(result["pressure"], result["free"])
    job = result["id"]
    updated = dict(tool_input, command=f"{shlex.quote(QUEUE_SCRIPT)} wait {job} || exit 125\n{command}")
    note = (f"The heavy queue gave this server the lease {job}: its first line, `heavy_queue.py wait {job} || exit 125`, "
            "holds the server's expected memory until the server ends. Keep the line when you send the call again.")
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": updated, "additionalContext": note}}


def queue_decision(data, tool_input, command, parts, light_count, cwd):
    """The hook output for a heavy command, or None to let it run unchanged."""
    heavy = [(p["kind"], p["args"]) for p in parts]
    roles = [role(p) for p in parts]
    if any(r == "server" for r, _ in roles):
        return server_lease(data, tool_input, command, parts, roles, cwd)
    if unmeasurable(command):
        return legacy_output(heavy)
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
    targets = sorted({target_name(t) for p in (queue_parts or parts) for t in targets_of(p["kind"], p["args"])})
    info = {"session": session, "agent": agent, "kinds": kinds, "targets": targets, "fg": foreground,
            "repo": heavy_queue.find_repo(first["cwd"] or cwd or os.getcwd()),
            "scope": "suite" if queue_parts else "files", "app": next(iter(APP_PREFIX.findall(command)), None),
            "label": command.strip().split("\n")[0], "limit": heavy_queue.SUBAGENT_LIMIT if agent and foreground else None}
    if not queue_parts and heavy_queue.reserve_light(info):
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


def legacy_output(heavy):
    """The deny rules from before the queue: for background commands, a broken queue state or a queue failure."""
    free = free_percent()
    lines = ps_lines()
    if free is None or lines is None:
        return None
    jobs = running_jobs(lines)
    reasons = []
    if free < MIN_FREE_PCT:
        reasons.append(f"only {free}% of memory is free (the minimum is {MIN_FREE_PCT}%)")
    # One tsc process without workers; it waited behind other sessions' suites in four sessions.
    small = all(named_files_only(kind, args) or (kind == "tsc" and free >= TYPECHECK_MIN_FREE_PCT) for kind, args in heavy)
    if len(jobs) >= MAX_RUNNING and not small:
        reasons.append(f"{len(jobs)} heavy jobs already run (the maximum is {MAX_RUNNING - 1})")
    if not reasons:
        return None
    listing = "\n".join(f"  pid {pid}  {etime}  {rss // 1024} MB  {args[:80]}" for pid, etime, rss, args in jobs)
    return deny_output(f"Blocked: {'; '.join(reasons)}. Free memory: {free}%. Running heavy jobs:\n{listing or '  none'}\n"
                       "Wait for them to finish, or ask the user. Never kill another session's process.")


def ensure_line(line):
    match = ENSURE_RE.match(line)
    return bool(match) and os.path.realpath(os.path.expanduser(match.group(1))) == ENSURE_SCRIPT


def split_ensure(command):
    """(had an ensure line, the command without it); the line counts first, or second behind a wait line."""
    lines = command.split("\n")
    for i in (0, 1):
        if i < len(lines) - 1 and ensure_line(lines[i]) and (i == 0 or wait_line_job(lines[0])):
            return True, "\n".join(lines[:i] + lines[i + 1:])
    return False, command


def needs_postgres(command):
    if colima_ondemand is None:
        return False
    for text in [command] + nested_strings(command):
        for words in segments(strip_heredocs(text)):
            program = strip_prefix(words)
            if program and (os.path.basename(program[0]) in PG_INSPECTORS or shell_command(program) is not None):
                continue
            if colima_ondemand.needs_postgres_words(words):
                return True
    return False


def with_ensure(output, tool_input, original):
    """Put the ensure line before the command, behind a wait line; a deny stays as it is."""
    hook = (output or {}).get("hookSpecificOutput", {})
    if hook.get("permissionDecision") == "deny":
        return output
    updated = dict(hook.get("updatedInput") or tool_input)
    first, _, rest = updated["command"].partition("\n")
    if rest and wait_line_job(first):
        updated["command"] = f"{first}\n{ENSURE_LINE}\n{rest}"
    else:
        updated["command"] = f"{ENSURE_LINE}\n{updated['command']}"
    if not updated.get("run_in_background") and not (isinstance(updated.get("timeout"), int)
                                                     and updated["timeout"] >= ENSURE_TIMEOUT_MS):
        updated["timeout"] = ENSURE_TIMEOUT_MS
    if output is None and updated["command"] == original and updated == dict(tool_input, command=original):
        return None
    context = " ".join(c for c in (hook.get("additionalContext"), ENSURE_NOTE) if c)
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": updated, "additionalContext": context}}


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return
    if not isinstance(data, dict) or data.get("tool_name") != "Bash":
        return
    tool_input = data.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str) or len(command) > MAX_COMMAND_LEN:
        return
    cwd = data.get("cwd")
    cwd = cwd if isinstance(cwd, str) else None
    original = command
    had_ensure, command = split_ensure(command)
    tool_input = dict(tool_input, command=command)
    heavy = [("unknown", [])]
    output, postgres = None, False
    try:
        try:
            parts, light_count = job_parts(command, cwd)
        except RecursionError:
            deny("Blocked: the gate cannot parse this command (it nests too deep). Split it into simpler commands.")
            return
        try:
            postgres = had_ensure or needs_postgres(command)
        except Exception:  # a marker bug must not send a light command to the old deny rules
            postgres = had_ensure
        heavy = [(p["kind"], p["args"]) for p in parts]
        if not heavy:
            output = with_ensure(None, tool_input, original) if postgres else None
            if output:
                print(json.dumps(output))
            return
        if any(kind == "jest" and not has_worker_cap(args) for kind, args in heavy):
            deny(f"Blocked: jest without a worker cap of {MAX_JEST_WORKERS} or less can use every core and crash the "
                 f"laptop. Run it as: `... {JEST_FLAGS}`.")
            return
        if heavy_queue is None:
            raise RuntimeError("heavy_queue.py does not import")
        output = queue_decision(data, tool_input, command, parts, light_count, cwd)
    except Exception:  # any gate or queue bug falls back to the old deny rules, never to an unchecked pass
        try:
            output = legacy_output(heavy)
        except Exception:
            output = deny_output("Blocked: the heavy gate failed on this command. Simplify the command, or ask the user.")
    if postgres:
        output = with_ensure(output, tool_input, original)
    if output:
        print(json.dumps(output))


if __name__ == "__main__":
    main()
