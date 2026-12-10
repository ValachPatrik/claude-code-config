#!/usr/bin/env python3
"""PreToolUse: deny a Bash command that skips or redirects git hooks (`--no-verify`, `-n`, `-c core.hooksPath=`).

Port of ecc 2.2.3 scripts/hooks/block-no-verify.js with its shell scanner (scripts/hooks/lib/shell-scan.js).
"""
import re

import hooklib

SIDE_EFFECTS = False
REWRITES = False
FAIL_MODE = "deny"

WS = " \t\n\v\f\r                 　﻿"
WS_CLASS = re.escape(WS)
DOT = r"[^\n\r  ]"
IS_WS = re.compile("[" + WS_CLASS + "]")
DELIMITER_END = re.compile("[" + WS_CLASS + r";|&()<>]")
REGION_SEP = re.compile("[" + WS_CLASS + r";|&()]")
BRACE_NEXT = re.compile("[" + WS_CLASS + r";&|]")
PARAM_START = re.compile(r"[A-Za-z0-9_@*#?$!{-]")
SHELL_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\+?=")
GIT_ENV_NAME = re.compile(r"GIT_CONFIG_(?:COUNT|PARAMETERS|(?:KEY|VALUE)_[0-9]+)\Z")
INCLUDEIF = re.compile(r"includeif\." + DOT + r"*\.path\Z")
CONFIG_COUNT = re.compile(r"[ \t\r\n\v\f]*\+?[0-9]+\Z")


class BudgetExceeded(Exception):
    pass


class UnsupportedEnvSplitEscape(Exception):
    pass


class UnsupportedSedEscape(Exception):
    pass


class Obj:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class Budget:
    def __init__(self, length):
        self.remaining = 24 * (length + 1) + 4096

    def spend(self, amount=1):
        self.remaining -= amount
        if self.remaining < 0:
            raise BudgetExceeded()


def at(s, i):
    return s[i] if 0 <= i < len(s) else ""


def inc(chars, c):
    return c != "" and c in chars


# --- shell scanner (shell-scan.js) ---


def continuation_end(s, i):
    if at(s, i) != "\\":
        return i
    if at(s, i + 1) == "\n":
        return i + 2
    if at(s, i + 1) == "\r" and at(s, i + 2) == "\n":
        return i + 3
    return i


def skip_comment(s, start, budget):
    i = start
    while i < len(s) and s[i] != "\n":
        budget.spend()
        i += 1
    return i


def skip_delimiter_blanks(s, start, budget):
    i = start
    while i < len(s):
        budget.spend()
        if s[i] in " \t\r":
            i += 1
            continue
        continued = continuation_end(s, i)
        if continued == i:
            break
        i = continued
    return i


def delimiter_escape(s, i, word):
    continued = continuation_end(s, i)
    if continued != i:
        return continued - 1
    word.began = True
    word.quoted = True
    nxt = at(s, i + 1)
    if nxt == "":
        word.value += "\\"
        return i
    if word.quote == '"' and nxt not in '"$`\\':
        word.value += "\\"
    word.value += nxt
    return i + 1


def read_delimiter_word(s, start, budget):
    word = Obj(value="", quote=None, began=False, quoted=False, end=start)
    i = start
    while i < len(s):
        budget.spend()
        c = s[i]
        if word.quote == "'":
            if c == "'":
                word.quote = None
            else:
                word.value += c
            i += 1
            continue
        if c == "\\":
            i = delimiter_escape(s, i, word) + 1
            continue
        if word.quote == '"':
            if c == '"':
                word.quote = None
            else:
                word.value += c
            i += 1
            continue
        if c in "'\"":
            word.quote = c
            word.began = True
            word.quoted = True
            i += 1
            continue
        if DELIMITER_END.match(c) or (not word.began and c == "#"):
            break
        word.began = True
        word.value += c
        i += 1
    word.end = i
    return word


def heredoc_delimiter(s, start, budget):
    if s.startswith("<<", start) is False or at(s, start + 2) == "<":
        return None
    operator = "<<-" if at(s, start + 2) == "-" else "<<"
    word = read_delimiter_word(s, skip_delimiter_blanks(s, start + len(operator), budget), budget)
    if not word.began:
        return None
    return Obj(operator=operator, word=Obj(value=word.value, quoted=word.quoted), end=word.end)


def heredoc_line(s, start, join_continuations, budget):
    parts = []
    i = start
    fragment = start
    while i < len(s) and s[i] != "\n":
        budget.spend()
        if join_continuations and s[i] == "\\":
            continued = continuation_end(s, i)
            if continued != i:
                budget.spend(i - fragment + 1)
                parts.append(s[fragment:i])
                i = continued
                fragment = i
                continue
            if i + 1 < len(s):
                i += 2
                continue
        i += 1
    budget.spend(3 * (i - start + 1))
    parts.append(s[fragment:i])
    newline = i < len(s)
    return Obj(text="".join(parts), newline=newline, end=i + 1 if newline else i)


def heredoc_body(s, start, redirect, budget):
    lines = []
    length = 0
    i = start
    while i < len(s):
        line = heredoc_line(s, i, not redirect.word.quoted, budget)
        budget.spend(2 * (len(line.text) + 1))
        text = re.sub(r"\A\t+", "", line.text) if redirect.operator == "<<-" else line.text
        i = line.end
        if re.sub(r"\r\Z", "", text) == redirect.word.value:
            break
        lines.append(text)
        length += len(text)
        if line.newline:
            lines.append("\n")
            length += 1
    budget.spend(length + 1)
    return Obj(body="".join(lines), end=i)


def legacy_region(s, start, budget):
    decoded = []
    i = start + 1
    while i < len(s):
        budget.spend()
        c = s[i]
        if c == "`":
            break
        if c == "\\" and inc("$`\\\n", at(s, i + 1) or "\u0000"):
            i += 1
            nxt = s[i]
            if nxt != "\n":
                decoded.append(nxt)
        else:
            decoded.append(c)
        i += 1
    budget.spend(len(decoded) + 1)
    return Obj(text="".join(decoded), end=i + 1 if i < len(s) else i)


def region_frame():
    return Obj(quote=None, depth=1, cases=[], word="", quotedWord=False, commandStart=True, heredocs=[])


def end_region_word(state):
    if not state.word:
        return
    phase = state.cases[-1] if state.cases else None
    if not state.quotedWord and state.word == "esac" and (state.commandStart or phase == "pattern"):
        if state.cases:
            state.cases.pop()
    elif not state.quotedWord and state.word == "case" and state.commandStart:
        state.cases.append("subject")
    elif phase == "subject":
        state.cases[-1] = "in"
    elif not state.quotedWord and state.word == "in" and phase == "in":
        state.cases[-1] = "pattern"
    state.commandStart = False
    state.word = ""
    state.quotedWord = False


def region_quoted_end(state, s, i):
    c = s[i]
    if state.quote == "$'" and c == "\\" and i + 1 < len(s):
        return i + 1
    if c == "'":
        state.quote = None
    return i


def region_substitution(state, stack, s, i, budget):
    c = s[i]
    if c == "\\":
        state.word += at(s, i + 1)
        state.quotedWord = True
        return i + 1
    if c == "$" and at(s, i + 1) == "(":
        state.word += "$()"
        state.quotedWord = True
        stack.append(region_frame())
        return i + 1
    if c == "`":
        region = legacy_region(s, i, budget)
        state.word += "`"
        state.quotedWord = True
        return region.end - 1
    return None


def open_region_quote(state, s, i):
    c = s[i]
    if c == "$" and at(s, i + 1) == "'":
        state.quote = "$'"
        state.word += "$'"
        state.quotedWord = True
        return i + 1
    if c in "\"'":
        state.quote = c
        state.word += c
        state.quotedWord = True
        return i
    return None


def region_heredoc_operator(state, s, i, budget):
    if s[i] != "<":
        return None
    if s.startswith("<<<", i):
        end_region_word(state)
        return i + 2
    if at(s, i + 1) == "<" and at(s, i + 2) != "<":
        end_region_word(state)
        delimiter = heredoc_delimiter(s, i, budget)
        if delimiter:
            state.heredocs.append(delimiter)
            return delimiter.end - 1
    return None


def region_heredoc_bodies(state, s, i, budget):
    end_region_word(state)
    nxt = i + 1
    for redirect in state.heredocs:
        nxt = heredoc_body(s, nxt, redirect, budget).end
    state.heredocs.clear()
    state.commandStart = True
    return nxt - 1


def case_phase_step(state, s, i):
    c = s[i]
    phase = state.cases[-1] if state.cases else None
    if c == ")" and phase == "pattern":
        state.cases[-1] = "body"
        state.commandStart = True
        return i
    if c == "(" and phase == "pattern":
        return i
    if c == ";" and at(s, i + 1) == ";" and phase == "body":
        state.cases[-1] = "pattern"
        state.commandStart = True
        return i + 1
    return None


def close_region_paren(stack, state, c):
    if c in ";|&\n":
        state.commandStart = True
    if c == "(":
        state.depth += 1
    if c != ")":
        return False
    state.depth -= 1
    if state.depth != 0:
        return False
    stack.pop()
    return len(stack) == 0


def execution_region(s, start, budget):
    if s[start] == "`":
        return legacy_region(s, start, budget)
    frm = start + 2
    stack = [region_frame()]
    i = frm
    while i < len(s):
        budget.spend()
        state = stack[-1]
        c = s[i]
        if state.quote in ("'", "$'"):
            i = region_quoted_end(state, s, i) + 1
            continue
        substituted = region_substitution(state, stack, s, i, budget)
        if substituted is not None:
            i = substituted + 1
            continue
        if state.quote == '"':
            if c == '"':
                state.quote = None
            i += 1
            continue
        opened = open_region_quote(state, s, i)
        if opened is not None:
            i = opened + 1
            continue
        if c == "#" and REGION_SEP.match(s[i - 1] if i - 1 >= 0 else " "):
            i = skip_comment(s, i, budget)
            continue
        redirected = region_heredoc_operator(state, s, i, budget)
        if redirected is not None:
            i = redirected + 1
            continue
        if c == "\n" and state.heredocs:
            i = region_heredoc_bodies(state, s, i, budget) + 1
            continue
        if REGION_SEP.match(c):
            end_region_word(state)
        else:
            state.word += c
        stepped = case_phase_step(state, s, i)
        if stepped is not None:
            i = stepped + 1
            continue
        if close_region_paren(stack, state, c):
            budget.spend(i - frm + 1)
            return Obj(text=s[frm:i], end=i + 1)
        i += 1
    budget.spend(len(s) - frm + 1)
    return Obj(text=s[frm:], end=len(s))


def has_expansion(s, i, process_substitution=False):
    c = at(s, i)
    return c == "`" or (c == "$" and at(s, i + 1) == "(") or (
        process_substitution and inc("<>", c) and at(s, i + 1) == "(")


def scan_expansions(s, budget):
    nested = []
    i = 0
    while i < len(s):
        budget.spend()
        if s[i] == "\\" and inc("$`\\\r\n", at(s, i + 1)):
            continued = continuation_end(s, i)
            i = continued if continued != i else i + 2
            continue
        if has_expansion(s, i):
            region = execution_region(s, i, budget)
            nested.append(region.text)
            i = region.end
        else:
            i += 1
    return nested


COMPOUND_KEYWORDS = ["if", "then", "elif", "else", "while", "until", "do", "case", "for", "select", "function"]


def new_command(scan, pipe_from):
    return Obj(words=[], redirects=[], pipeFrom=pipe_from, nested=[], scope=scan.scope,
               pipeTo=None, background=None, closedScope=None, scopeExit=None)


def create_scan(s, budget):
    root = Obj(parent=None, isolated=False, conditional=False)
    scan = Obj(input=s, budget=budget, commands=[], nested=[], pendingHeredocs=[], rootScope=root,
               scope=root, current=None, word=None, quote=None, pendingRedirect=None, i=0)
    scan.current = new_command(scan, None)
    return scan


def begin_word(scan):
    if not scan.word:
        scan.word = Obj(value="", start=scan.i, end=scan.i, quoted=False, literal=True, dynamic=False, raw="")


def flush_word(scan):
    word = scan.word
    if not word:
        return
    word.end = scan.i
    word.raw = scan.input[word.start:scan.i]
    if scan.pendingRedirect:
        redirect = Obj(operator=scan.pendingRedirect, word=word, body="")
        scan.current.redirects.append(redirect)
        if scan.pendingRedirect in ("<<", "<<-"):
            scan.pendingHeredocs.append(Obj(redirect=redirect, owner=scan.current))
        scan.pendingRedirect = None
    else:
        scan.current.words.append(word)
    scan.word = None


def flush_command(scan, pipe=False, background=False):
    flush_word(scan)
    previous = scan.current
    previous.pipeTo = pipe
    previous.background = background
    if previous.closedScope and (pipe or background):
        previous.closedScope.isolated = True
        previous.closedScope.pipelineLast = False
    first = previous.words[0] if previous.words else None
    if first and not first.quoted and first.value in COMPOUND_KEYWORDS:
        scan.scope.conditional = True
    if previous.words or previous.redirects:
        scan.commands.append(previous)
    scan.current = new_command(scan, previous if pipe else None)
    scan.pendingRedirect = None


def consume_heredocs(scan):
    for pending in scan.pendingHeredocs:
        redirect = pending.redirect
        region = heredoc_body(scan.input, scan.i, redirect, scan.budget)
        redirect.body = region.body
        scan.i = region.end
        if not redirect.word.quoted:
            for text in scan_expansions(redirect.body, scan.budget):
                scan.budget.spend()
                scan.nested.append(text)
                pending.owner.nested.append(text)
    scan.pendingHeredocs.clear()


def scan_quoted_char(scan):
    c = scan.input[scan.i]
    if scan.quote == "$'" and c == "\\" and scan.i + 1 < len(scan.input):
        nxt = scan.input[scan.i + 1]
        scan.word.value += nxt if nxt in "'\\" else c + nxt
        scan.i += 2
        return
    if c == "'":
        scan.quote = None
    else:
        scan.word.value += c
    scan.i += 1


def scan_double_quoted_char(scan, c):
    if c == '"':
        scan.quote = None
    else:
        scan.word.value += c
    scan.i += 1


def scan_escape(scan):
    begin_word(scan)
    scan.word.quoted = True
    nxt = at(scan.input, scan.i + 1)
    if nxt == "":
        scan.word.value += "\\"
        scan.i += 1
        return
    if scan.quote == '"' and nxt not in '"$`\\':
        scan.word.value += "\\"
    scan.word.value += nxt
    scan.i += 2


def scan_substitution(scan):
    begin_word(scan)
    scan.word.literal = False
    scan.word.dynamic = True
    region = execution_region(scan.input, scan.i, scan.budget)
    scan.nested.append(region.text)
    scan.current.nested.append(region.text)
    scan.word.value += "\u0000"
    scan.i = region.end


def mark_parameter_expansion(scan, c):
    if c == "$" and PARAM_START.match(at(scan.input, scan.i + 1) or "\u0000") and at(scan.input, scan.i + 1):
        begin_word(scan)
        scan.word.dynamic = True


def open_quote(scan, c):
    if c == "$" and at(scan.input, scan.i + 1) == "'":
        begin_word(scan)
        scan.word.quoted = True
        scan.quote = "$'"
        scan.i += 2
        return True
    if c in "\"'":
        begin_word(scan)
        scan.word.quoted = True
        scan.quote = c
        scan.i += 1
        return True
    return False


def is_brace_keyword(scan, c):
    return c in "{}" and not scan.word and len(scan.current.words) == 0 and bool(
        BRACE_NEXT.match(at(scan.input, scan.i + 1) or " "))


def mark_function_definition(scan):
    flush_word(scan)
    words = scan.current.words
    if len(words) == 1 and not words[0].quoted and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", words[0].value):
        scan.scope.conditional = True


def open_scope(scan, c, incoming_pipe):
    scan.scope = Obj(parent=scan.scope, isolated=c == "(" or incoming_pipe, conditional=False,
                     pipelineLast=c == "{" and incoming_pipe)
    scan.current.scope = scan.scope


def close_scope(scan):
    closed = scan.scope
    scan.scope = closed.parent
    scan.current.scope = scan.scope
    scan.current.closedScope = closed
    marker = new_command(scan, None)
    marker.scopeExit = closed
    scan.commands.append(marker)


def scan_operator(scan, c, brace_keyword):
    doubled = c in "&|" and at(scan.input, scan.i + 1) == c
    pipe = c == "|" and not doubled
    background = c == "&" and not doubled
    if doubled:
        scan.scope.conditional = True
    incoming_pipe = bool(scan.current.pipeFrom)
    if c == "(":
        mark_function_definition(scan)
    flush_command(scan, pipe, background)
    if c == "(" or (brace_keyword and c == "{"):
        open_scope(scan, c, incoming_pipe)
    elif (c == ")" or (brace_keyword and c == "}")) and scan.scope.parent:
        close_scope(scan)
    scan.i += 2 if doubled else 1
    if c == "\n":
        consume_heredocs(scan)


def drop_descriptor_word(scan):
    if scan.word and re.fullmatch(r"[0-9]+", scan.word.value):
        scan.word = None


def queue_heredoc(scan, delimiter):
    drop_descriptor_word(scan)
    flush_word(scan)
    redirect = Obj(operator=delimiter.operator, word=delimiter.word, body="")
    scan.current.redirects.append(redirect)
    scan.pendingHeredocs.append(Obj(redirect=redirect, owner=scan.current))
    scan.i = delimiter.end
    scan.pendingRedirect = None


def redirect_operator(s, i, c):
    operator = c
    if at(s, i + 1) == c:
        operator += c
    if operator == "<<" and at(s, i + 2) == "<":
        operator = "<<<"
    elif operator == "<<" and at(s, i + 2) == "-":
        operator = "<<-"
    elif at(s, i + 1) == "&":
        operator += "&"
    return operator


def scan_redirect(scan, c):
    s = scan.input
    if c == "<" and at(s, scan.i + 1) == "<" and at(s, scan.i + 2) != "<":
        delimiter = heredoc_delimiter(s, scan.i, scan.budget)
        if delimiter:
            queue_heredoc(scan, delimiter)
            return
    drop_descriptor_word(scan)
    flush_word(scan)
    scan.pendingRedirect = redirect_operator(s, scan.i, c)
    scan.i += len(scan.pendingRedirect)


def scan_shell(s, budget):
    scan = create_scan(s, budget)
    while scan.i < len(s):
        budget.spend()
        if scan.quote in ("'", "$'"):
            scan_quoted_char(scan)
            continue
        continued = continuation_end(s, scan.i)
        if continued != scan.i:
            scan.i = continued
            continue
        c = s[scan.i]
        if c == "\\":
            scan_escape(scan)
            continue
        if has_expansion(s, scan.i, scan.quote is None):
            scan_substitution(scan)
            continue
        mark_parameter_expansion(scan, c)
        if scan.quote == '"':
            scan_double_quoted_char(scan, c)
            continue
        if open_quote(scan, c):
            continue
        if c == "#" and not scan.word:
            scan.i = skip_comment(s, scan.i, budget)
            continue
        brace_keyword = is_brace_keyword(scan, c)
        if brace_keyword or c in "\n;&|()":
            scan_operator(scan, c, brace_keyword)
            continue
        if c in "<>":
            scan_redirect(scan, c)
            continue
        if IS_WS.match(c):
            flush_word(scan)
            scan.i += 1
            continue
        begin_word(scan)
        scan.word.value += c
        scan.i += 1
    flush_command(scan)
    return Obj(commands=scan.commands, nested=scan.nested, rootScope=scan.rootScope)


# --- git hook-bypass check (block-no-verify.js) ---


def is_hook_redirect_config_key(key):
    n = key.lower()
    return n == "core.hookspath" or n == "include.path" or bool(INCLUDEIF.match(n))


def is_hook_redirect_setting(setting):
    return is_hook_redirect_config_key(setting.split("=", 1)[0])


COMMIT_OPTIONS_WITH_VALUE = {"-m", "--message", "-F", "--file", "-C", "--reuse-message", "-c", "--reedit-message",
                             "--author", "--date", "--template", "--fixup", "--squash", "--pathspec-from-file"}
COMMIT_OPTIONS_WITH_INLINE_VALUE = ("--message=", "--file=", "--reuse-message=", "--reedit-message=", "--author=",
                                    "--date=", "--template=", "--fixup=", "--squash=", "--pathspec-from-file=")
COMMIT_SHORT_OPTIONS_WITH_VALUE = {"m", "F", "C", "c", "t"}
COMMIT_SHORT_OPTIONS_WITH_OPTIONAL_VALUE = {"u", "S"}


def commit_option_consumes_next_value(value):
    if is_commit_no_verify_short_flag(value):
        return False
    if value in COMMIT_OPTIONS_WITH_VALUE:
        return True
    option = get_commit_short_value_option(value)
    return bool(option and option.consumesNextValue)


def commit_option_contains_inline_value(value):
    if is_commit_no_verify_short_flag(value):
        return False
    if value.startswith(COMMIT_OPTIONS_WITH_INLINE_VALUE):
        return True
    option = get_commit_short_value_option(value)
    return bool(option and option.containsInlineValue)


def get_commit_short_value_option(value):
    if not value.startswith("-") or value.startswith("--") or value == "-":
        return None
    options = value[1:]
    for i, ch in enumerate(options):
        if ch in COMMIT_SHORT_OPTIONS_WITH_VALUE:
            return Obj(consumesNextValue=i == len(options) - 1, containsInlineValue=i < len(options) - 1)
    return None


def is_commit_no_verify_short_flag(value):
    if not value.startswith("-") or value.startswith("--") or value == "-":
        return False
    for ch in value[1:]:
        if ch == "n":
            return True
        if ch in COMMIT_SHORT_OPTIONS_WITH_VALUE or ch in COMMIT_SHORT_OPTIONS_WITH_OPTIONAL_VALUE:
            return False
    return False


def is_no_verify_long_flag(value):
    return len(value) >= len("--no-v") and "--no-verify".startswith(value)


PROTECTED_GIT_COMMANDS = {"commit", "push", "merge", "cherry-pick", "rebase", "am"}
GIT_GLOBAL_VALUES = {"-c", "-C", "--config-env", "--work-tree", "--git-dir", "--namespace", "--super-prefix"}
SHELLS = {"sh", "bash", "dash", "zsh", "ksh"}
DATA_COMMANDS = {"echo", "printf", "cat", "tee", "grep", "head", "tail", "wc", "sort", "uniq", ":", "true", "false"}
CONTROL_WORDS = {"!", "if", "then", "elif", "while", "until", "do", "else"}


def basename(value):
    return value.replace("\\", "/").split("/")[-1]


def is_git_executable(value):
    return basename(value).lower() in ("git", "git.exe")


def git_environment_override(environment, budget):
    count = environment.get("GIT_CONFIG_COUNT") or ""
    budget.spend(len(count) + len(environment) + 1)
    configured = int(count) if CONFIG_COUNT.match(count) else 0
    if 0 < configured <= 0x7FFFFFFF and configured <= len(environment) / 2:
        override = False
        complete = True
        for i in range(configured):
            budget.spend()
            key = environment.get(f"GIT_CONFIG_KEY_{i}")
            if key is None or f"GIT_CONFIG_VALUE_{i}" not in environment:
                complete = False
                break
            budget.spend(len(key) + 1)
            override = override or is_hook_redirect_config_key(key)
        if complete and override:
            return True
    parameters = environment.get("GIT_CONFIG_PARAMETERS")
    if parameters:
        budget.spend(len(parameters) + 1)
        for command in scan_shell(parameters, budget).commands:
            for word in command.words:
                budget.spend(len(word.value) + 1)
                if is_hook_redirect_setting(word.value):
                    return True
    return False


def git_global_option_redirects_hooks(words, index, value, budget):
    if value in ("-c", "--config-env"):
        setting = words[index + 1].value if index + 1 < len(words) else ""
        budget.spend(len(setting) + 1)
        return is_hook_redirect_setting(setting)
    if value.startswith("-c"):
        return is_hook_redirect_setting(value[2:])
    if value.startswith("--config-env="):
        return is_hook_redirect_setting(value[len("--config-env="):])
    return False


def scan_git_global_options(words, budget, start, environment_override):
    index = start + 1
    override = environment_override
    while index < len(words):
        value = words[index].value
        budget.spend(len(value) + 1)
        if not value.startswith("-"):
            break
        if value == "--":
            index += 1
            break
        if git_global_option_redirects_hooks(words, index, value, budget):
            override = True
        if value in GIT_GLOBAL_VALUES:
            index += 1
        index += 1
    return index, override


def find_git_bypass_flag(words, budget, start, command):
    skip_next = False
    for index in range(start, len(words)):
        value = words[index].value
        budget.spend(len(value) + 1)
        if skip_next:
            skip_next = False
            continue
        if value == "--":
            break
        if command == "commit":
            if commit_option_consumes_next_value(value):
                skip_next = True
                continue
            if commit_option_contains_inline_value(value):
                continue
        if is_no_verify_long_flag(value) or (command == "commit" and is_commit_no_verify_short_flag(value)):
            return True
    return False


def check_git_words(words, budget, start=0, environment_override=False):
    index, override = scan_git_global_options(words, budget, start, environment_override)
    command = words[index].value if index < len(words) else None
    budget.spend((len(command) if command else 0) + 1)
    if command not in PROTECTED_GIT_COMMANDS:
        return None
    if override:
        return ("hooks_path", command)
    if find_git_bypass_flag(words, budget, index + 1, command):
        return ("no_verify", command)
    return None


def assignment_values(prior, operand, append, dynamic, budget):
    base = "" if prior is None else prior
    budget.spend((len(base) if append else 0) + len(operand) + 1)
    values = [base + operand if append else operand]
    if dynamic:
        for extra in ([prior] if prior is not None else []) + [base if append else ""]:
            if extra not in values:
                values.append(extra)
    return values


def validate_env_split_escapes(payload, budget):
    quote = None
    for index, character in enumerate(payload):
        budget.spend()
        if character == "\\" and (quote != "'" or at(payload, index + 1) in ("\\", "'")):
            raise UnsupportedEnvSplitEscape()
        if character == "'" and quote != '"':
            quote = None if quote == "'" else "'"
        elif character == '"' and quote != "'":
            quote = None if quote == '"' else '"'


ENV_VALUE_OPTIONS = {"-u", "--unset", "-C", "--chdir"}
ENV_FLAG_OPTIONS = {"-i", "--ignore-environment", "-0", "--null"}
SUDO_VALUE_OPTIONS = {"-u", "--user", "-g", "--group", "-h", "--host", "-p", "--prompt", "-C", "-T", "-R", "-D"}
SUDO_FLAG_OPTIONS = {"-n", "-E", "-H", "-S", "-k", "-K", "-b"}


def is_env_split_flag(flag):
    return flag in ("-S", "--split-string") or flag.startswith("--split-string=") or flag.startswith("-S")


def has_attached_operand(flag, values):
    for value in values:
        if value.startswith("--"):
            if flag.startswith(value + "="):
                return True
        elif flag.startswith(value) and len(flag) > len(value):
            return True
    return False


def is_literal_word_list(scan):
    if len(scan.commands) != 1:
        return False
    command = scan.commands[0]
    return not command.nested and not command.redirects and not any(w.dynamic for w in command.words)


def executable_words(words, budget, inherited=None, caller_values=None):
    if inherited is None:
        inherited = {}
    if caller_values is None:
        caller_values = inherited
    budget.spend(len(inherited) + 1)
    environments = [dict(inherited)]
    prefix_assignments = {}
    dynamic_assignments = set()
    st = Obj(local=True, assignment_only=True, assignments=True, environment_assignments=False, i=0, words=words)

    def result(values):
        return Obj(words=values, environments=environments, prefixAssignments=prefix_assignments, local=st.local,
                   assignmentOnly=st.assignment_only, dynamicAssignments=dynamic_assignments)

    def suffix(start):
        budget.spend(len(st.words) - start)
        st.assignment_only = False
        return result(st.words[start:])

    def assignment(token):
        value = token.value
        dynamic = token.dynamic
        equals = value.find("=")
        append = not st.environment_assignments and equals > 0 and value[equals - 1] == "+"
        key = value[:equals - 1 if append else equals]
        if GIT_ENV_NAME.match(key):
            operand = value[equals + 1:]
            count = len(environments)
            budget.spend(count + 1)
            for n in range(count):
                environment = environments[n]
                prior = environment.get(key) if key in prefix_assignments and key in environment \
                    else caller_values.get(key)
                values = assignment_values(prior, operand, append, dynamic, budget)
                for alternative in values[1:]:
                    budget.spend(len(environment) + 1)
                    variant = dict(environment)
                    variant[key] = alternative
                    environments.append(variant)
                environment[key] = values[0]
            prefix_assignments.setdefault(key, []).append(Obj(value=operand, append=append, dynamic=dynamic))
            if dynamic:
                dynamic_assignments.add(key)

    def reset_environment(name=None):
        budget.spend(len(environments) + 1)
        for environment in environments:
            if name is None:
                environment.clear()
            else:
                environment.pop(name, None)

    def flag_at(i):
        return i < len(st.words) and st.words[i].value.startswith("-")

    def command_builtin(token):
        st.assignment_only = False
        st.local = st.local and token.value == "command"
        st.i += 1
        while flag_at(st.i):
            flag = st.words[st.i].value
            st.i += 1
            budget.spend(len(flag) + 1)
            if flag == "--":
                break
            if re.fullmatch(r"-[pvV]+", flag) and re.search(r"[vV]", flag):
                return result([])
            if not re.fullmatch(r"-p+", flag):
                return suffix(st.i - 1)
        st.assignments = False
        return None

    def exec_builtin():
        st.assignment_only = False
        st.local = False
        st.i += 1
        while flag_at(st.i):
            flag = st.words[st.i].value
            st.i += 1
            budget.spend(len(flag) + 1)
            if flag == "--":
                break
            if re.fullmatch(r"-[cl]*a", flag):
                st.i += 1
            elif not re.fullmatch(r"-(?:[cl]*a" + DOT + r"+|[cl]+)", flag):
                return suffix(st.i - 1)
            if "c" in flag[1:].split("a", 1)[0]:
                reset_environment()
        st.assignments = False
        return None

    def env_split_string(flag):
        separated = flag in ("-S", "--split-string")
        if separated:
            payload = st.words[st.i + 1].value if st.i + 1 < len(st.words) else ""
        else:
            payload = flag[len("--split-string=") if flag.startswith("--split-string=") else 2:]
        budget.spend(len(payload) + 1)
        validate_env_split_escapes(payload, budget)
        scan = scan_shell(payload, budget)
        if not is_literal_word_list(scan):
            return suffix(st.i - 1)
        budget.spend(2 * len(st.words) + len(scan.commands[0].words))
        st.words = st.words[:st.i] + scan.commands[0].words + st.words[st.i + (2 if separated else 1):]
        return None

    def env_reset_flag(flag):
        if flag in ("-i", "--ignore-environment"):
            reset_environment()
        if flag in ("-u", "--unset"):
            reset_environment(st.words[st.i + 1].value if st.i + 1 < len(st.words) else "")
        elif flag.startswith("--unset="):
            reset_environment(flag[len("--unset="):])
        elif flag.startswith("-u"):
            reset_environment(flag[2:])

    def env_wrapper(name):
        st.assignment_only = False
        st.local = False
        env = name == "env"
        values = ENV_VALUE_OPTIONS if env else SUDO_VALUE_OPTIONS
        flags = ENV_FLAG_OPTIONS if env else SUDO_FLAG_OPTIONS
        st.i += 1
        while flag_at(st.i):
            flag = st.words[st.i].value
            budget.spend(len(flag) + 1)
            if flag == "--":
                st.i += 1
                break
            if env and is_env_split_flag(flag):
                stop = env_split_string(flag)
                if stop:
                    return stop
                continue
            if env:
                env_reset_flag(flag)
            if flag in values:
                st.i += 2
            elif flag in flags or has_attached_operand(flag, values):
                st.i += 1
            else:
                return suffix(st.i - 1)
        st.assignments = True
        st.environment_assignments = True
        return None

    while st.i < len(st.words):
        token = st.words[st.i]
        budget.spend(len(token.value) + len(token.raw) + 1)
        if st.assignments and SHELL_ASSIGNMENT.match(token.value if st.environment_assignments else token.raw):
            assignment(token)
            st.i += 1
            continue
        if not token.quoted and token.value in CONTROL_WORDS:
            st.i += 1
            continue
        name = basename(token.value)
        if name == "command":
            stop = command_builtin(token)
        elif name == "exec":
            stop = exec_builtin()
        elif name in ("env", "sudo", "doas"):
            stop = env_wrapper(name)
        else:
            return suffix(st.i)
        if stop:
            return stop
    return result([])


SHELL_LONG_FLAGS = ["--noprofile", "--norc", "--posix", "--restricted", "--verbose", "--login"]


def opaque_shell():
    return Obj(kind="opaque", stdin=True, code=None, parts=None)


def classify_shell_flag(flag, shell):
    if flag in ("o", "O") and shell not in ("bash", "zsh"):
        return "opaque"
    if flag == "c":
        return "code"
    if flag == "s":
        return "stdin"
    if shell == "zsh" and flag == "o":
        return "zshOption"
    if shell == "zsh" and flag in ("O", "b"):
        return "opaque"
    if flag in ("o", "O"):
        return "operand"
    return "plain" if flag in "abefhiklmnprtuvxBCEHPTD" else "opaque"


def scan_shell_option_cluster(option, words, start, shell, budget):
    cluster = Obj(next=start + 1, code=False, stdin=False)
    for j in range(1, len(option)):
        budget.spend()
        kind = classify_shell_flag(option[j], shell)
        if kind == "opaque":
            return None
        if kind == "code":
            cluster.code = True
        elif kind == "stdin":
            cluster.stdin = True
        elif kind == "zshOption":
            if j + 1 == len(option) and cluster.next < len(words):
                cluster.next += 1
            return cluster
        elif kind == "operand" and cluster.next < len(words):
            cluster.next += 1
    return cluster


def shell_role(words, budget, shell):
    i = 1
    stdin = False
    code = False
    while i < len(words):
        option = words[i].value
        budget.spend(len(option) + 1)
        if option in ("--", "-"):
            i += 1
            break
        if not re.match(r"[+-]", option):
            break
        if option in ("--rcfile", "--init-file"):
            i += 2
            continue
        if option.startswith("--"):
            if option not in SHELL_LONG_FLAGS:
                return opaque_shell()
            i += 1
            continue
        cluster = scan_shell_option_cluster(option, words, i, shell, budget)
        if not cluster:
            return opaque_shell()
        code = code or cluster.code
        stdin = stdin or cluster.stdin
        i = cluster.next
    if code:
        return Obj(kind="shell", code=words[i].value if i < len(words) else None, stdin=False, parts=None)
    return Obj(kind="shell", stdin=stdin or i == len(words), code=None, parts=None)


def skip_sed_address(script, i, budget):
    n = len(script)

    def one(i):
        if i >= n:
            return -1
        c = script[i]
        if c == "$":
            return i + 1
        if c in "0123456789":
            j = i
            while j < n and script[j] in "0123456789":
                budget.spend()
                j += 1
            return j
        delim = "/" if c == "/" else (at(script, i + 1) if c == "\\" else "")
        if delim:
            j = i + 1 if c == "/" else i + 2
            while j < n:
                budget.spend()
                if script[j] == "\\":
                    j += 2
                    continue
                if script[j] == delim:
                    return j + 1
                if script[j] == "\n":
                    return -1
                j += 1
            return -1
        return -1

    first = one(i)
    if first == -1:
        return i
    j = first
    if at(script, j) == ",":
        second = one(j + 1)
        if second == -1:
            return -1
        j = second
    if at(script, j) == "!":
        j += 1
    return j


def read_sed_delimited(script, start, delim, budget):
    j = start
    while j < len(script):
        budget.spend()
        if script[j] == "\\":
            j += 2
            continue
        if script[j] == delim:
            return j
        if script[j] == "\n":
            return -1
        j += 1
    return -1


def parse_sed_substitution(script, i, budget, transliterate=False):
    delim = at(script, i + 1)
    if delim == "" or re.match(r"[a-zA-Z0-9\\" + WS_CLASS + "]", delim):
        return None
    pattern_end = read_sed_delimited(script, i + 2, delim, budget)
    if pattern_end == -1:
        return None
    replacement_end = read_sed_delimited(script, pattern_end + 1, delim, budget)
    if replacement_end == -1:
        return None
    replacement = script[pattern_end + 1:replacement_end]
    j = replacement_end + 1
    if transliterate:
        return Obj(end=j, replacement="", exec=False)
    execute = False
    while j < len(script) and script[j] in "0123456789gGpPiImMe":
        budget.spend()
        if script[j] == "e":
            execute = True
        j += 1
    if at(script, j) == "w":
        while j < len(script) and script[j] != "\n":
            budget.spend()
            j += 1
    return Obj(end=j, replacement=replacement, exec=execute)


def assert_sed_literal(text):
    if "\\" in text:
        raise UnsupportedSedEscape()


def read_sed_execute(script, i, budget):
    j = i + 1
    while j < len(script) and script[j] in " \t":
        budget.spend()
        j += 1
    if j < len(script) and script[j] not in "\n;":
        end = j
        while end < len(script) and script[end] != "\n":
            budget.spend()
            end += 1
        operand = script[j:end]
        assert_sed_literal(operand)
        return Obj(end=end, parts=[operand], stdinExec=True)
    return Obj(end=j, parts=[], stdinExec=True)


def read_sed_line_operand(script, i, budget):
    end = i + 1
    while end < len(script) and script[end] != "\n":
        budget.spend()
        end += 1
    return Obj(end=end, parts=[], stdinExec=False)


def read_sed_label(script, i, budget):
    end = i + 1
    while end < len(script) and script[end] not in ";\n":
        budget.spend()
        end += 1
    return Obj(end=end, parts=[], stdinExec=False)


def read_sed_command(script, i, budget):
    letter = script[i]
    if letter == "s":
        sub = parse_sed_substitution(script, i, budget)
        if not sub:
            return None
        if not sub.exec:
            return Obj(end=sub.end, parts=[], stdinExec=False)
        assert_sed_literal(sub.replacement)
        return Obj(end=sub.end, parts=[sub.replacement] if sub.replacement else [], stdinExec=True)
    if letter == "y":
        sub = parse_sed_substitution(script, i, budget, True)
        return Obj(end=sub.end, parts=[], stdinExec=False) if sub else None
    if letter == "e":
        return read_sed_execute(script, i, budget)
    if letter in "btT:":
        return read_sed_label(script, i, budget)
    if letter in "acirwWqQ":
        return read_sed_line_operand(script, i, budget)
    if letter in "dDgGhHlnNpPxFzv=":
        return Obj(end=i + 1, parts=[], stdinExec=False)
    return None


def sed_exec_parts(script, budget):
    if "\u0000" in script:
        return None
    parts = []
    std_in_exec = False
    i = 0
    while i < len(script):
        budget.spend()
        c = script[i]
        if c in " \t\n;{}":
            i += 1
            continue
        if c == "#":
            while i < len(script) and script[i] != "\n":
                budget.spend()
                i += 1
            continue
        if c == "\\":
            return None
        addressed = skip_sed_address(script, i, budget)
        if addressed == -1:
            return None
        if addressed >= len(script):
            break
        step = read_sed_command(script, addressed, budget)
        if not step or step.end <= addressed:
            return None
        parts.extend(step.parts)
        std_in_exec = std_in_exec or step.stdinExec
        i = step.end
    return Obj(parts=parts, stdinExec=std_in_exec)


SED_LONG_FLAGS = ["--quiet", "--silent", "--null-data", "--zero-terminated", "--posix", "--regexp-extended",
                  "--sandbox", "--separate", "--unbuffered", "--follow-symlinks"]


def sed_script_parts(words, budget):
    scripts = []
    positionals = []
    i = 1
    while i < len(words):
        raw = words[i].value
        budget.spend(len(raw) + 1)
        if raw == "--":
            i += 1
            while i < len(words):
                positionals.append(words[i].value)
                budget.spend(len(words[i].value) + 1)
                i += 1
            break
        if raw == "--expression":
            if i + 1 >= len(words):
                return None
            scripts.append(words[i + 1].value)
            i += 2
            continue
        if raw.startswith("--expression="):
            scripts.append(raw[len("--expression="):])
            i += 1
            continue
        if raw.startswith("--"):
            if raw in SED_LONG_FLAGS:
                i += 1
                continue
            return None
        if raw.startswith("-") and len(raw) > 1:
            if raw == "-e":
                if i + 1 >= len(words):
                    return None
                scripts.append(words[i + 1].value)
                i += 2
                continue
            if raw == "-f":
                return None
            if re.fullmatch(r"-l[0-9]+", raw) or re.fullmatch(r"-[nsEruzb]+", raw):
                i += 1
                continue
            return None
        positionals.append(raw)
        i += 1
    if not scripts:
        if not positionals:
            return None
        scripts.append(positionals[0])
    return scripts


def command_role(words, budget):
    if not words:
        return Obj(kind="data", code=None, stdin=False, parts=None)
    budget.spend(len(words[0].value) + 1)
    name = basename(words[0].value)
    if is_git_executable(words[0].value):
        return Obj(kind="git", code=None, stdin=False, parts=None)
    if name in SHELLS:
        return shell_role(words, budget, name)
    if name == "eval":
        for word in words:
            budget.spend(len(word.value) + 3)
        skip = 2 if len(words) > 1 and words[1].value == "--" else 1
        return Obj(kind="shell", code=" ".join(w.value for w in words[skip:]), stdin=False, parts=None)
    if name == "sed":
        scripts = sed_script_parts(words, budget)
        if scripts is None:
            return opaque_shell()
        parts = []
        std_in_exec = False
        for script in scripts:
            parsed = sed_exec_parts(script, budget)
            if parsed is None:
                return opaque_shell()
            parts.extend(parsed.parts)
            std_in_exec = std_in_exec or parsed.stdinExec
        if parts or std_in_exec:
            return Obj(kind="sedExec", stdin=True, parts=parts, code=None)
        return Obj(kind="data", code=None, stdin=False, parts=None)
    if name in DATA_COMMANDS:
        return Obj(kind="data", code=None, stdin=False, parts=None)
    return opaque_shell()


def pipeline_sources(command, budget):
    sources = []
    current = command
    while current:
        budget.spend(len(current.words) + 1)
        words = executable_words(current.words, budget).words
        for word in words:
            budget.spend(len(word.value) + 3)
        name = basename(words[0].value if words else "")
        if name == "echo":
            sources.append(Obj(text=" ".join(w.value for w in words[1:] if not re.fullmatch(r"-[neE]+", w.value)),
                               opaque=False))
        if name == "printf":
            fmt = words[1].value if len(words) > 1 else ""
            if fmt != "-v":
                if fmt in ("%s", "%s\\n"):
                    text = "\n".join(w.value for w in words[2:])
                else:
                    text = " ".join(w.value for w in words[1:])
                sources.append(Obj(text=text, opaque=False))
        if name not in DATA_COMMANDS:
            text = " ".join(w.value for w in words)
            budget.spend(2 * len(text) + 1)
            sources.append(Obj(text=re.sub(r"[^A-Za-z0-9_$=.+\-]", " ", text), opaque=True))
        for redirect in current.redirects:
            if redirect.operator == "<<<":
                sources.append(Obj(text=redirect.word.value, opaque=False))
            elif redirect.operator in ("<<", "<<-"):
                sources.append(Obj(text=redirect.body, opaque=False))
        current = current.pipeFrom
    return sources


DECLARATIONS = {"export", "declare", "typeset", "readonly", "unset"}


def shell_state(environment, budget):
    budget.spend(2 * len(environment) + 1)
    return Obj(variables=dict(environment), exported=set(environment.keys()), readonly=set())


def copy_shell_state(state, budget):
    budget.spend(len(state.variables) + len(state.exported) + len(state.readonly) + 1)
    return Obj(variables=dict(state.variables), exported=set(state.exported), readonly=set(state.readonly))


def copy_shell_context(context, budget):
    budget.spend(len(context.states) + 1)
    return Obj(states=[copy_shell_state(state, budget) for state in context.states])


def exported_environment(state, budget):
    environment = {}
    budget.spend(len(state.exported) + 1)
    for name in state.exported:
        if name in state.variables:
            environment[name] = state.variables[name]
    return environment


def update_shell_state(state, normalized, budget):
    words = normalized.words
    prefix_assignments = normalized.prefixAssignments
    states = [state]

    def result(handled, changed, uncertain=False):
        return Obj(handled=handled, changed=changed, uncertain=uncertain, states=states)

    if not normalized.local:
        return result(False, False)

    def assign(name, value, dynamic=False, append=False):
        count = len(states)
        budget.spend(count + 1)
        for n in range(count):
            current = states[n]
            if name in current.readonly:
                continue
            values = assignment_values(current.variables.get(name), value, append, dynamic, budget)
            for alternative in values[1:]:
                variant = copy_shell_state(current, budget)
                variant.variables[name] = alternative
                states.append(variant)
            current.variables[name] = values[0]

    def assign_prefixes():
        budget.spend(len(prefix_assignments) + 1)
        for key, operations in prefix_assignments.items():
            budget.spend(len(operations) + 1)
            for operation in operations:
                assign(key, operation.value, operation.dynamic, operation.append)

    if normalized.assignmentOnly:
        assign_prefixes()
        return result(True, len(prefix_assignments) > 0, len(normalized.dynamicAssignments) > 0)
    name = words[0].value if words else None
    if name not in DECLARATIONS:
        return result(False, False)
    declaration = parse_declaration_flags(name, words, budget, len(normalized.dynamicAssignments) > 0)
    if declaration.passive and not declaration.uncertain:
        return result(True, False)
    changed = len(prefix_assignments) > 0
    assign_prefixes()
    for i in range(declaration.index, len(words)):
        value = words[i].value
        budget.spend(2 * len(value) + 1)
        equals = value.find("=")
        append = equals > 0 and value[equals - 1] == "+"
        key = value if equals < 0 else value[:equals - 1 if append else equals]
        if not GIT_ENV_NAME.match(key):
            continue
        changed = True
        if name != "unset" and equals >= 0:
            assign(key, value[equals + 1:], words[i].dynamic, append)
        budget.spend(len(states) + 1)
        for current in states:
            apply_declaration(current, key, equals, declaration)
    return result(True, changed, declaration.uncertain)


def apply_declaration_flag(declaration, flag):
    name = declaration.name
    if name == "export" and re.fullmatch(r"-[npf]+", flag):
        if "n" in flag:
            declaration.exported = False
        declaration.passive = declaration.passive or "f" in flag
        return
    if name in ("declare", "typeset") and re.fullmatch(r"[+-][xrgpf]+", flag):
        if "x" in flag:
            declaration.exported = flag[0] == "-"
        if flag[0] == "-" and "r" in flag:
            declaration.readonly = True
        declaration.passive = declaration.passive or bool(re.search(r"[pf]", flag))
        return
    if name == "readonly" and re.fullmatch(r"-[pf]+", flag):
        declaration.passive = declaration.passive or "f" in flag
        return
    if name == "unset" and re.fullmatch(r"-[vf]+", flag):
        declaration.passive = declaration.passive or "f" in flag
        return
    declaration.uncertain = True


def parse_declaration_flags(name, words, budget, uncertain):
    declaration = Obj(name=name, exported=True if name == "export" else None, readonly=name == "readonly",
                      passive=False, uncertain=uncertain, index=1)
    while declaration.index < len(words):
        flag = words[declaration.index].value
        budget.spend(len(flag) + 1)
        if flag == "--":
            declaration.index += 1
            break
        if not re.match(r"[+-]", flag):
            break
        apply_declaration_flag(declaration, flag)
        declaration.index += 1
    return declaration


def apply_declaration(current, key, equals, declaration):
    if declaration.name == "unset":
        if equals < 0 and key not in current.readonly:
            current.variables.pop(key, None)
            current.exported.discard(key)
        return
    if declaration.exported is True or declaration.uncertain:
        current.exported.add(key)
    elif declaration.exported is False:
        current.exported.discard(key)
    if declaration.readonly or declaration.uncertain:
        current.readonly.add(key)


def check_command(text_input):
    """Return None when the command is fine, else a tuple (kind, git subcommand or None)."""
    budget = Budget(len(text_input))
    pending = [{"text": text_input, "opaque": False, "context": Obj(states=[shell_state({}, budget)])}]

    def enqueue(text, opaque=False, context=None):
        if not text:
            return
        if context is None:
            context = Obj(states=[shell_state({}, budget)])
        budget.spend(len(text) + 1)
        pending.append({"text": text, "opaque": opaque, "context": context})

    def inspect_opaque(words, text, environment):
        for index, word in enumerate(words):
            budget.spend(len(word.value) + 1)
            if is_git_executable(word.value):
                reason = check_git_words(words, budget, index, git_environment_override(environment, budget))
                if reason:
                    return reason
            if word.value != text and re.search("git", word.value, re.I) and re.search(
                    "[" + WS_CLASS + "'\"()]", word.value):
                enqueue(word.value, True, Obj(states=[shell_state(environment, budget)]))
        return None

    def expand_text(task):
        scan = scan_shell(task["text"], budget)
        contexts = {scan.rootScope: task["context"]}
        budget.spend(len(scan.commands) + 1)
        for i in range(len(scan.commands) - 1, -1, -1):
            pending.append({**task, "command": scan.commands[i], "contexts": contexts})

    def exit_scope(command, contexts):
        closing = command.scopeExit
        exited = contexts.get(closing)
        enclosing = contexts.get(closing.parent)
        if getattr(closing, "pipelineLast", False) and exited and enclosing:
            budget.spend(len(exited.states) + 1)
            enclosing.states.extend(exited.states)

    def resolve_scope(command, contexts):
        missing = []
        scope = command.scope
        while scope not in contexts:
            budget.spend()
            missing.append(scope)
            scope = scope.parent
        while missing:
            scope = missing.pop()
            parent = contexts[scope.parent]
            contexts[scope] = copy_shell_context(parent, budget) if scope.isolated else parent
        return contexts[command.scope]

    def is_conditional(scope):
        conditional = False
        current = scope
        while current:
            budget.spend()
            conditional = conditional or current.conditional
            current = current.parent
        return conditional

    def collect_stdin_sources(frame, role, environment):
        opaque = role.kind == "opaque"
        for redirect in frame.command.redirects:
            if redirect.operator == "<<<":
                frame.childEnvironments.append(Obj(code=redirect.word.value, opaque=opaque, environment=environment))
            elif redirect.operator in ("<<", "<<-"):
                frame.childEnvironments.append(Obj(code=redirect.body, opaque=opaque, environment=environment))
        if frame.command.pipeFrom:
            for source in pipeline_sources(frame.command.pipeFrom, budget):
                frame.childEnvironments.append(
                    Obj(code=source.text, opaque=source.opaque or opaque, environment=environment))

    def inspect_environment(frame, role, normalized, environment):
        task = frame.task
        command = frame.command
        words = normalized.words
        if task["opaque"] or role.kind == "opaque":
            reason = inspect_opaque(command.words, task["text"], environment)
        elif role.kind == "git":
            reason = check_git_words(words, budget, 0, git_environment_override(environment, budget))
        else:
            reason = None
        if reason:
            return reason
        if role.code:
            if normalized.local and words and words[0].value == "eval":
                frame.sameShellCode = role.code
            else:
                frame.childEnvironments.append(Obj(code=role.code, opaque=False, environment=environment))
        if role.kind == "sedExec":
            for part in role.parts:
                budget.spend(len(part) + 1)
                frame.childEnvironments.append(Obj(code=part, opaque=False, environment=environment))
        if role.stdin:
            collect_stdin_sources(frame, role, environment)
        return None

    def inspect_state(frame, state):
        command = frame.command
        normalized = executable_words(command.words, budget, exported_environment(state, budget), state.variables)
        words = normalized.words
        environments = normalized.environments
        nxt = copy_shell_state(state, budget)
        eval_prefix = normalized.local and bool(words) and words[0].value == "eval" and len(
            normalized.prefixAssignments) > 0
        if eval_prefix:
            normalized_for_update = Obj(**{**normalized.__dict__, "assignmentOnly": True})
        else:
            normalized_for_update = normalized
        mutation = update_shell_state(nxt, normalized_for_update, budget)
        if eval_prefix:
            frame.alternatives.append(state)
            budget.spend(len(mutation.states) * (len(normalized.prefixAssignments) + 1))
            for variant in mutation.states:
                for name in normalized.prefixAssignments.keys():
                    variant.exported.add(name)
        budget.spend(len(mutation.states) + 1)
        frame.alternatives.extend(mutation.states)
        if mutation.changed and (frame.conditional or mutation.uncertain):
            frame.alternatives.append(state)
        frame.changed = frame.changed or mutation.changed
        if mutation.handled and not eval_prefix:
            return None
        role = command_role(words, budget)
        budget.spend(len(environments) + 1)
        for environment in environments:
            reason = inspect_environment(frame, role, normalized, environment)
            if reason:
                return reason
        return None

    def finish_command(frame):
        command = frame.command
        frame.context.states = frame.alternatives
        if command.pipeFrom and not command.pipeTo and not command.background and (
                frame.changed or frame.sameShellCode):
            pending.append({"mergeInto": frame.parent, "context": frame.context})
        for child in frame.childEnvironments:
            enqueue(child.code, child.opaque, Obj(states=[shell_state(child.environment, budget)]))
        if frame.sameShellCode:
            evaluated = copy_shell_context(frame.context, budget) if frame.conditional else frame.context
            if frame.conditional:
                pending.append({"mergeInto": frame.context, "context": evaluated})
            enqueue(frame.sameShellCode, False, evaluated)

    def process_command(task):
        command = task["command"]
        contexts = task["contexts"]
        if command.scopeExit:
            exit_scope(command, contexts)
            return None
        parent = resolve_scope(command, contexts)
        isolated = command.pipeFrom or command.pipeTo or command.background
        context = task.get("commandContext") or (copy_shell_context(parent, budget) if isolated else parent)
        if not task.get("nestedDone") and command.nested:
            pending.append({**task, "nestedDone": True, "commandContext": context})
            budget.spend(len(command.nested) + 1)
            for i in range(len(command.nested) - 1, -1, -1):
                enqueue(command.nested[i], False, copy_shell_context(context, budget))
            return None
        frame = Obj(task=task, command=command, context=context, parent=parent,
                    conditional=is_conditional(command.scope), alternatives=[], childEnvironments=[],
                    sameShellCode=None, changed=False)
        budget.spend(len(context.states) + 1)
        for state in context.states:
            reason = inspect_state(frame, state)
            if reason:
                return reason
        finish_command(frame)
        return None

    try:
        while pending:
            task = pending.pop()
            if "mergeInto" in task:
                budget.spend(len(task["context"].states) + 1)
                task["mergeInto"].states.extend(task["context"].states)
                continue
            if "command" not in task:
                expand_text(task)
                continue
            reason = process_command(task)
            if reason:
                return reason
    except UnsupportedEnvSplitEscape:
        return ("env_split_escape", None)
    except UnsupportedSedEscape:
        return ("sed_escape", None)
    except BudgetExceeded:
        return ("budget", None)
    return None


REASONS = {
    "no_verify": "A flag that skips git hooks is not allowed with git {cmd}. Git hooks must run.",
    "hooks_path": "A setting that redirects git hooks (core.hooksPath) is not allowed with git {cmd}. Git hooks must run.",
    "env_split_escape": "The check cannot read an escape in this env -S text, so it cannot prove that git hooks run. Git hooks must run.",
    "sed_escape": "The check cannot read an escape in this sed script, so it cannot prove that git hooks run. Git hooks must run.",
    "budget": "This command is too complex for the check to prove that git hooks run. Use a simpler command. Git hooks must run.",
}


def handle(payload, env):
    if payload.get("tool_name") not in ("Bash", "Monitor"):
        return None
    command = (payload.get("tool_input") or {}).get("command")
    if not isinstance(command, str):
        return None
    try:
        found = check_command(command)
    except Exception as error:
        return deny(f"The no-verify check failed ({type(error).__name__}), so it cannot prove that git hooks run. "
                    "Git hooks must run.")
    if not found:
        return None
    kind, git_command = found
    return deny(REASONS[kind].format(cmd=git_command))


def deny(reason):
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}


def main():
    hooklib.run(handle)


if __name__ == "__main__":
    main()
