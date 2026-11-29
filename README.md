# claude-code-config

My global setup for [Claude Code](https://docs.claude.com/en/docs/claude-code): the
instructions, skills, hooks and plugin patches that I use every day for agent-driven software
work.

This is a public copy of a private config, with the personal and employer-specific parts taken
out. It is not a framework. Take the parts that are useful to you.

## What is inside

| Path | What it is |
|---|---|
| [`CLAUDE.md`](CLAUDE.md) | Global instructions that load in every session. "I" is the user, "you" is the agent. |
| [`skills/`](skills/) | 25 user skills. Each `SKILL.md` has a description that names the moment the skill applies. |
| [`hooks/`](hooks/) | Python and shell hooks that enforce the rules. Each Python hook has a pytest test next to it. |
| [`settings.example.json`](settings.example.json) | The hook wiring and permission rules. Merge the parts you want into your `~/.claude/settings.json`. |
| [`patches/`](patches/) | Small patches for third-party plugins (superpowers, ecc, and others). `hooks/apply-patches.sh` applies them again after a plugin update. |
| [`examples/claude-home.gitignore`](examples/claude-home.gitignore) | An allowlist `.gitignore` to keep your own `~/.claude` in a private git repo. |

## The ideas behind it

- **Rules have a reason.** Most rules in `CLAUDE.md` and the skills come from a real failure
  that looked like success: a green test that never ran the code, a secret in a process
  listing, an edit in the shared root checkout.
- **A rule loads at the moment it is needed.** A rule for every task goes in `CLAUDE.md`. A rule
  for one kind of task goes in a skill, and the skill description names the moment, not the
  topic.
- **Hooks enforce what text cannot.** `skill-gate.py` holds a tool call until its skill is
  loaded. Other hooks block foreground CI polling, printing `.env` values, commits with
  conflict markers, and turns that end with "Shall I…?" for a routine step.
- **Short messages, full verification.** The agent reports in at most 15 lines. It runs the
  whole check before it says "done".
- **Simplified Technical English** (ASD-STE100) for all prose the agent writes.

## Skills

| Skill | Use it when |
|---|---|
| `browser-driving` | Before a browser task: navigation, clicks, screenshots for a PR. |
| `citation-check` | Before a scientific citation goes into a text. Opens every source and checks it. |
| `config-repo` | Before you add a new file type to `~/.claude` or change a plugin. |
| `delegation` | Before you send slow, wait-heavy work to a background agent. |
| `designing-ui-with-research` | Before you edit UI code or design a user-facing screen. |
| `findings-documents` | Before you write Markdown that records findings or status. |
| `git-hygiene` | Before `git add`, `commit`, `checkout` or `restore`, and before you edit JSON or YAML by script. |
| `handover` | At a task boundary or a large context. Opens a new session in a terminal pane beside this one. |
| `heavy-processes` | Before tests, builds, Docker or parallel agents on a laptop. |
| `linear-issues` | Before you create or split a Linear issue. |
| `local-serve` | Before you start or stop a local server. |
| `mistakes-log` | When a task corrects something. Logs the mistake by class. |
| `orchestrating-sessions` | When a session opens and tracks other Claude sessions. |
| `prompt-log` | At the end of a task with two or more prompts. Logs friction and proposes rules. |
| `pull-requests` | Before you open, describe, merge or restack a PR. |
| `reading-blocked-pages` | When a page that a claim depends on returns 403 or a challenge. |
| `reading-pdfs` | Before you read a PDF. Extracts the text first. |
| `regressions` | When a report says "it used to work". Finds the breaking commit first. |
| `restart` | On `/restart`. Restarts the session in the same terminal pane. |
| `review-checklist` | For any review of a diff or PR. |
| `review-feedback` | When you read or act on PR review comments. |
| `session-log` | At the end of a long task. Logs what worked and what wasted tokens. |
| `telling-slides-as-a-story` | Before you draft a slide deck. |
| `verifying-work` | Before tests, measurements, rebases and other claims that need evidence. |
| `youtube-knowledge` | When a task needs what a YouTube video says. |

`skills/restore-sessions/` holds scripts, not a skill: a launchd job that takes a snapshot of
the open Claude sessions and their terminal layout, and a script that restores them after a
reboot. Its [README](skills/restore-sessions/README.md) gives the install and usage steps.

## Hooks

| Hook | Event | What it does |
|---|---|---|
| `skill-gate.py` | PreToolUse, PostToolUse, UserPromptSubmit, SessionStart (`compact`) | Holds a gated tool call until the skill that governs it is loaded. |
| `agent_model_gate.py` | PreToolUse (`Agent`) | Asks for a cheaper model on an expensive Agent call for cheap work. |
| `ask_question_reminder.py` | PreToolUse (`AskUserQuestion`) | Reminds the agent to research before it asks the user. |
| `ci_poll_gate.py` | PreToolUse (`Bash`) | Denies foreground polling of CI with `gh pr checks`. |
| `conflict_marker_gate.py` | PreToolUse (`Bash`) | Denies a commit or `--continue` while conflict markers remain. |
| `env_read_guard.py` | PreToolUse (`Bash`) | Denies commands that print `.env` values or secret variables. |
| `force_push_allow.py` | PreToolUse (`Bash`) | Allows `--force-with-lease` to your own branches only. |
| `heavy_job_gate.py` + `heavy_queue.py` | PreToolUse (`Bash`) | Puts heavy commands in a memory-fair queue across sessions. |
| `push_deps_gate.py` | PreToolUse (`Bash`) | For example, a repo with a `frontend/` folder and a Prettier pre-commit hook: denies a push while `frontend/node_modules` is missing. |
| `root_checkout_guard.py` | PreToolUse (`Bash`) | Denies `serve.sh` or `uvicorn` when it runs from a root checkout in `ROOT_CHECKOUT_GUARD_ROOTS`, not from a worktree. |
| `stop_ask_gate.py` | Stop, PreToolUse (`AskUserQuestion`) | Blocks a turn or a question that asks leave for a routine step. |
| `context_handover_hint.py` | UserPromptSubmit, PostToolUse | Proposes a handover when the context grows large. |
| `tab_name.py` | SessionStart, UserPromptSubmit | Names the Ghostty tab after the session. |
| `project_notes.py` | SessionStart | Loads each `~/.claude/project-notes/*.md` whose `root:` frontmatter line contains the session folder. |
| `session_count_warn.py` | SessionStart | Warns when too many Claude sessions run on the machine. |
| `apply-patches.sh` | SessionStart | Applies `patches/` to the installed plugins again. |
| `sync-config.sh` | PostToolUse (`Edit\|Write\|MultiEdit`), Stop, SessionStart, SessionEnd, ConfigChange | Commits and pushes `~/.claude` to your private repo. |
| `colima_ondemand.py` | (CLI) | Starts the test Postgres VM on demand and stops it when idle. `heavy_job_gate.py` and `stale_serve_reaper.py` call it. |
| `stale_serve_reaper.py` | (CLI, launchd) | Stops local dev servers that nobody used for 2 hours. |

A sample project note is in [`examples/project-notes/example.md`](examples/project-notes/example.md).

## Requirements

- macOS. The session scripts (`handover`, `restart`, `restore-sessions`) use `osascript` to drive
  Ghostty or iTerm2. `tab_name.py` works in Ghostty only.
- `python3`, `git`, `jq` (`sync-config.sh`, `apply-patches.sh`) and `gh` (CI and PR rules).
- Colima and Docker for `colima_ondemand.py`.
- `pdftotext` (poppler) for `reading-pdfs`, and `yt-dlp` for `youtube-knowledge`.
- `uv` or a virtual environment with `pytest` to run the tests.

## Install

Nothing here installs itself. Copy what you want:

```bash
git clone https://github.com/ValachPatrik/claude-code-config ~/src/claude-code-config
cp -r ~/src/claude-code-config/skills/verifying-work ~/.claude/skills/
cp ~/src/claude-code-config/hooks/env_read_guard.py ~/.claude/hooks/
```

Then add the matching hook entry from `settings.example.json` to `~/.claude/settings.json`.
Read a hook before you install it: several hooks deny tool calls, and the rules match my
workflow (worktrees under `.worktrees/`, `gh`, `pnpm`, `uv`).

To run the stale server reaper every 10 minutes, edit
`skills/local-serve/com.claude.stale-serve-reaper.plist` first. Replace each `/Users/YOUR_USER`
placeholder and set `STALE_REAPER_ROOTS`. Then run:

```bash
mkdir -p ~/.claude/state
cp skills/local-serve/com.claude.stale-serve-reaper.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.claude.stale-serve-reaper.plist
```

### Configure

Several hooks protect nothing until you point them at your repos. Set these variables in the
environment of Claude Code (the `env` block of `settings.json`) or in the launchd plist.

| Variable | Read by | Default |
|---|---|---|
| `ROOT_CHECKOUT_GUARD_ROOTS` | `root_checkout_guard.py` | `~/repo`. Colon-separated root checkouts to protect. |
| `STALE_REAPER_ROOTS` | `stale_serve_reaper.py` | `~/repo`. Colon-separated repos whose `.worktrees/` servers it can stop. |
| `STALE_REAPER_PROTECTED` | `stale_serve_reaper.py` | Comma-separated extra ports that it never stops. Port 3000 is always protected. |
| `STALE_REAPER_IDLE` | `stale_serve_reaper.py` | `7200` seconds without use before a stop. |
| `HEAVY_QUEUE_TOTAL_MB` | `heavy_queue.py` | The physical memory from `sysctl -n hw.memsize`. |
| `COLIMA_ONDEMAND_CONTAINERS` | `colima_ondemand.py` | `test-pg`. Comma-separated test Postgres containers. |
| `COLIMA_ONDEMAND_CPU`, `COLIMA_ONDEMAND_MEMORY_GB` | `colima_ondemand.py` | `2` CPUs, `4` GiB. |
| `COLIMA_ONDEMAND_PORT` | `colima_ondemand.py` | `55432`, the test Postgres port. |
| `PROJECT_NOTES_DIR` | `project_notes.py` | `~/.claude/project-notes`. |
| `CLAUDE_CONFIG_REPO` | `sync-config.sh`, `apply-patches.sh` | `~/.claude`. |

### Parts that need your own values

- The `autoMode` block in `settings.example.json` holds placeholders (`<your org>`,
  `<work-repo>`). Fill it in. The `CLAUDE.md` rule "Production writes go through me" relies on
  the auto-mode classifier, and the classifier uses this block.
- `CLAUDE.md` and the `linear-issues` skill assume the Linear MCP server. If you use another
  issue tracker, change or remove those rules.
- The "Share an Artifact" rule in `CLAUDE.md` has a `<reviewer emails>` placeholder.

### Plugins

`CLAUDE.md`, the skills and the patches name plugins from these marketplaces:

| Plugin | Marketplace | Used by |
|---|---|---|
| `superpowers` | `claude-plugins-official` (`anthropics/claude-plugins-official`) | `CLAUDE.md`, `patches/superpowers-*.patch` |
| `mattpocock-skills` | `claude-plugins-official` | `patches/mattpocock-*.patch` (disabled in the example) |
| `ecc` | `ecc` (`affaan-m/ECC`) | `CLAUDE.md` plugin routing, `patches/ecc-*.patch` |
| `cache-tax` | `claude-code-mods` (`karanb192/claude-code-mods`) | `patches/cache-tax-*.patch` |

## Tests

```bash
HOME=$(mktemp -d) uv run -q --with pytest python -m pytest -q
for t in skills/*/test-*.sh; do bash "$t"; done
```

Without `uv`: `python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt`, then
`.venv/bin/pytest`. A fresh `HOME` makes sure that no test reads your own `~/.claude`. CI
(`.github/workflows/test.yml`) runs pytest and the shell tests on macOS.

## License

[MIT](LICENSE)
