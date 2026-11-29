#!/usr/bin/env python3
"""SessionStart: load ~/.claude/project-notes/<name>.md when the session runs inside that note's root."""
import json
import os
import re
import sys

DEFAULT_DIR = "~/.claude/project-notes"
FRONTMATTER = re.compile(r"\A---\r?\n(.*?)\r?\n---[ \t]*\r?\n?(.*)\Z", re.DOTALL)
ROOT_LINE = re.compile(r"^root:\s*(.+?)\s*$", re.MULTILINE)


def parse(text):
    match = FRONTMATTER.match(text)
    if not match:
        return None, ""
    root = ROOT_LINE.search(match.group(1))
    if not root:
        return None, ""
    return root.group(1).strip("'\""), match.group(2)


def is_inside(cwd, root):
    cwd, root = os.path.realpath(cwd), os.path.realpath(os.path.expanduser(root))
    return cwd == root or cwd.startswith(root.rstrip(os.sep) + os.sep)


def collect(cwd, notes_dir):
    parts = []
    for name in sorted(os.listdir(notes_dir)):
        if not name.endswith(".md"):
            continue
        try:
            with open(os.path.join(notes_dir, name), encoding="utf-8") as handle:
                root, body = parse(handle.read())
            if root and is_inside(cwd, root):
                parts.append(f"Project notes from ~/.claude/project-notes/{name}:\n{body.strip()}")
        except Exception:
            continue
    return "\n\n".join(parts)


def main():
    try:
        cwd = json.loads(sys.stdin.read()).get("cwd")
        if not isinstance(cwd, str) or not cwd:
            return
        notes_dir = os.path.expanduser(os.environ.get("PROJECT_NOTES_DIR") or DEFAULT_DIR)
        text = collect(cwd, notes_dir)
        if text:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}))
    except Exception:
        return


if __name__ == "__main__":
    main()
