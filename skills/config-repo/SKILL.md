---
name: config-repo
description: "Use before you add a file to ~/.claude that is not a skill .md, CLAUDE.md, settings or a hook .py/.sh (a skill script, a new folder); before you change a plugin's files; before you replace a live hook or edit settings.json; and when `git -C ~/.claude status -sb` shows changes or commits ahead of origin/main."
---

# The ~/.claude config repo

`~/.claude` is a git repo pushed to my own private GitHub repo (for example `<user>/claude-config`).

## What is tracked

`.gitignore` is an allowlist by file type. It tracks `CLAUDE.md`, the `.md` files in my own
`skills/` folders, `hooks/*.sh` and `hooks/*.py`, `patches/`,
`settings.json` and any plugin lists you choose to track. Read `.gitignore`
for the current list.

- To track a new file, add it to the allowlist in `.gitignore` first. A skill script in another
  type needs its own allowlist line. A new top-level folder also goes into both path lists in
  `hooks/sync-config.sh`, or the hook never commits it.
- Never widen the allowlist to `projects/` or any folder that holds credentials or customer data.

## Sync

- `hooks/sync-config.sh` commits and pushes every tracked change. It runs after each Edit or
  Write, at the end of each turn, and at session start and end. Do not commit by hand.
- If `git -C ~/.claude status -sb` shows changes or commits ahead of `origin/main`, the hook
  failed. Run `~/.claude/hooks/sync-config.sh </dev/null` and read its output.

## Plugin changes

- A local change to a plugin goes into `patches/<name>.patch`, not only into the plugin cache.
- Line 1 names the plugin (`# plugin: <name>@<marketplace>`). Paths are relative to the plugin
  root.
- `hooks/apply-patches.sh` applies every patch again at session start after a plugin update.

## Changing a live hook or settings.json

Every Claude session on this laptop runs the hooks and `settings.json` the moment a change is
saved, and the sync pushes it at once.

- Build a new hook version beside the live file (`<hook>_next.py`, its test pointed at it).
  Replace the live file only after its review and its adversary have passed on the new file.
- Parse `settings.json` right after each edit (`python3 -c "import json;json.load(open(...))"`).
  Remove a hook's settings entry, check the parse, and only then delete the hook file.

