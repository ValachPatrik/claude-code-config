#!/usr/bin/env python3
"""PreToolUse: deny Bash commands that print the contents of .env files or secret variables."""
import json
import os
import re
import shlex
import sys

READERS = {"cat", "less", "more", "head", "tail", "grep", "egrep", "fgrep", "rg", "ag", "sed", "awk", "gawk",
           "cut", "sort", "uniq", "strings", "xxd", "od", "nl", "tac", "diff", "bat"}
GREP_LIKE = {"grep", "egrep", "fgrep", "rg", "ag"}
WRAPPERS = {"sudo", "command", "builtin", "exec", "nohup", "time"}
SAFE_ENV_SUFFIX = (".example", ".sample", ".template")
SECRET_VAR = re.compile(r"\$\{?\w*(PASSWORD|SECRET|TOKEN|KEY|DSN|CONN|DB_URL|URL)", re.I)
NAME_ATOM = r"(?:[A-Za-z0-9_]|\[(?:A-Z|a-z|0-9|[A-Za-z0-9_ ])+\]|\\?\([A-Za-z0-9_]+(?:\\?\|[A-Za-z0-9_]+)*\\?\))[*+?]?"
NAME_ALT = re.compile(rf"\^(?:{NAME_ATOM})*=?")
GREP_SAFE_SHORT = set("oEhHinRswqclL")
SED_SUBST = re.compile(r"s(.)\^([A-Za-z_]\w*)=(?:\\.|(?!\1)[^\\])*\1\2=(?:(?!\1)[^\\&])*\1[gI]*")
HARMLESS_EXPANSION = re.compile(r"\\\\|\\\$|\$[?!$#]|\$\{\w+:?\+[^${}`]*\}")
PYTHON = re.compile(r"python[\d.]*")
ENV_LITERAL = re.compile(r"['\"][\w./~-]*\.env(\.[\w-]+)?['\"]")
REASON = ("Blocked: this command can print a secret from an env file or the environment. "
          "To list key names, use `grep -o '^[A-Z_]*=' <file>`. "
          "Pass a secret to a child process through its environment, never print it.")


def split_segments(command):
    """Split on ; & | and newlines outside quotes."""
    segs, cur, quote, i = [], "", None, 0
    while i < len(command):
        c = command[i]
        if quote:
            cur += c
            if c == "\\" and quote == '"' and i + 1 < len(command):
                i += 1
                cur += command[i]
            elif c == quote:
                quote = None
        elif c in "'\"":
            quote = c
            cur += c
        elif c == "\\" and i + 1 < len(command):
            cur += c + command[i + 1]
            i += 1
        elif c == "&" and (cur.endswith((">", "<")) and not cur.endswith(("\\>", "\\<")) or command[i + 1:i + 2] == ">"):
            cur += c
        elif c in ";&|\n":
            segs.append(cur)
            cur = ""
        else:
            cur += c
        i += 1
    segs.append(cur)
    return [s.strip().lstrip("({ ").strip() for s in segs if s.strip()]


def tokens(seg):
    try:
        return shlex.split(seg)
    except ValueError:
        return seg.split()


def is_env_file(token):
    token = token.lstrip("<>").split("=")[-1] if token.startswith(("<", "--")) else token.lstrip("<>")
    base = os.path.basename(token).rstrip("*?.")
    if base.endswith(SAFE_ENV_SUFFIX):
        return False
    return bool(re.fullmatch(r"\.env(\.[\w.-]+)?|[\w.-]+\.env", base))


def mentions_env_file(token):
    return any(is_env_file(part) for part in re.split(r"[\s'\"()=,;]+", token) if part) or is_env_file(token)


def command_word(toks):
    i = 0
    while i < len(toks) and (re.fullmatch(r"\w+=.*", toks[i]) or toks[i] in WRAPPERS):
        i += 1
    return (os.path.basename(toks[i]) if i < len(toks) else ""), toks[i + 1:] if i < len(toks) else []


def names_only_grep(args):
    flags = [a for a in args if a.startswith("-") and not a.startswith("--")]
    short = "".join(f.lstrip("-") for f in flags)
    if set(short) & set("qclL") and "o" not in short:
        return True
    if "o" not in short or set(short) - GREP_SAFE_SHORT or any(a.startswith("--") for a in args):
        return False
    pats, i = [], 0
    while i < len(args):
        a = args[i]
        if a.startswith("-") and not a.startswith("--") and a.endswith("e"):
            pats.append(args[i + 1] if i + 1 < len(args) else "")
            i += 2
            continue
        i += 1
    if not pats:
        pats = [a for a in args if not a.startswith("-")][:1]
    return bool(pats) and all(names_only_pattern(p, "i" not in short) for p in pats)


def names_only_pattern(pat, case_sensitive=True):
    alts, depth, cur, i = [], 0, "", 0
    while i < len(pat):
        if pat[i] == "\\" and pat[i + 1:i + 2] == "|" and depth == 0:
            alts.append(cur)
            cur, i = "", i + 2
            continue
        if pat[i] == "|" and depth == 0:
            alts.append(cur)
            cur, i = "", i + 1
            continue
        depth += pat[i] == "("
        depth -= pat[i] == ")"
        cur += pat[i]
        i += 1
    alts.append(cur)
    return all(NAME_ALT.fullmatch(a) and (a.endswith("=") or case_sensitive and keyword_only(a)) for a in alts)


def keyword_only(alt):
    classes_upper = all(re.fullmatch(r"(?:A-Z|[A-Z_])+", c) for c in re.findall(r"\[([^\]]*)\]", alt))
    return classes_upper and bool(re.search(r"\w{2}", re.sub(r"\[[^\]]*\]", "", alt)))


def substitution_in_place(args):
    if "-i" not in args or args.count("-i") > 1 or args[args.index("-i") + 1:args.index("-i") + 2] != [""]:
        return False
    scripts, rest, i = [], [], 0
    while i < len(args):
        a = args[i]
        if a == "-i":
            i += 2
            continue
        if a == "-e":
            scripts.append(args[i + 1] if i + 1 < len(args) else "")
            i += 2
            continue
        if a.startswith("-") and a not in ("-E", "-r", "-i"):
            return False
        if not a.startswith("-"):
            rest.append(a)
        i += 1
    if not scripts:
        scripts = rest[:1]
    return bool(scripts) and all(SED_SUBST.fullmatch(s) for s in scripts)


def strip_file_redirects(seg, assigned):
    out, quote, i = "", None, 0
    while i < len(seg):
        c = seg[i]
        if c == "\\" and quote != "'":
            out += seg[i:i + 2]
            i += 2
            continue
        if quote:
            quote = None if c == quote else quote
        elif c in "'\"":
            quote = c
        elif c == "$" and seg[i + 1:i + 2] == "{":
            j = seg.find("}", i)
            j = len(seg) if j < 0 else j + 1
            out += seg[i:j]
            i = j
            continue
        elif c == ">":
            m = re.match(r">>?\s*((?:[\w./~-]|\$[A-Za-z_]\w*)+)(?=[\s;&|)]|$)", seg[i:])
            if m and not m.group(1).startswith("/dev/") and all(v in assigned for v in re.findall(r"\$(\w+)", m.group(1))):
                i += m.end()
                continue
        out += c
        i += 1
    return out


def check_segment(seg, sources_env, assigned=frozenset()):
    toks = tokens(seg)
    cmd, args = command_word(toks)
    if cmd in ("git", "") or seg.startswith("#"):
        return None
    if cmd in READERS and any(mentions_env_file(t) for t in args):
        if cmd in GREP_LIKE and names_only_grep(args):
            return None
        if cmd == "sed" and substitution_in_place(args):
            return None
        return "reads an env file"
    if PYTHON.fullmatch(os.path.basename(cmd)):
        if mentions_env_file(seg) or re.search(r"\.env\b", seg):
            return "reads an env file from Python"
    if cmd in ("env", "printenv") and not args:
        return "prints the whole environment"
    if cmd == "set" and not args:
        return "prints all shell variables"
    if cmd == "printenv" and any(SECRET_VAR.search("$" + a) for a in args):
        return "prints a secret variable"
    shown = HARMLESS_EXPANSION.sub("", strip_file_redirects(seg, assigned))
    if cmd in ("echo", "printf") and SECRET_VAR.search(shown):
        return "prints a secret variable"
    if sources_env and (cmd == "env" or cmd == "printenv" or (cmd in ("echo", "printf") and "$" in shown)):
        return ("prints variables after sourcing an env file; to save a PID, use a literal path "
                "or set the path variable after the source")
    return None


def check(command):
    segs = split_segments(command)
    sources_env = False
    for seg in segs:
        cmd, args = command_word(tokens(seg))
        if cmd in ("source", ".") and any(mentions_env_file(a) for a in args):
            sources_env = True
    assigned = set()
    for seg in segs:
        why = check_segment(seg, sources_env, frozenset(assigned))
        if why:
            return why
        cmd, _ = command_word(tokens(seg))
        if cmd in ("source", ".", "eval"):
            assigned.clear()
        assigned = {n for n in assigned if not re.search(rf"(?<![\w$]){n}\b", seg)}
        m = re.fullmatch(r"([A-Za-z_]\w*)=[\w./~:-]*", seg)
        if m and not SECRET_VAR.search("$" + m.group(1)):
            assigned.add(m.group(1))
    for seg in segs:
        cmd, args = command_word(tokens(seg))
        if PYTHON.fullmatch(os.path.basename(cmd)) and "-" in args and "<<" in seg:
            if ENV_LITERAL.search(command):
                return "reads an env file from Python"
    return None


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return
    if data.get("tool_name") != "Bash":
        return
    command = (data.get("tool_input") or {}).get("command") or ""
    try:
        why = check(command)
    except Exception as e:
        why = f"the guard failed to parse the command: {type(e).__name__}"
    if why:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny",
            "permissionDecisionReason": f"{REASON} ({why})"}}))


if __name__ == "__main__":
    main()
