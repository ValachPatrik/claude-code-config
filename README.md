# claude-code-config

Guardrails for an AI coding agent. Each one comes from a failure that looked like success.

[![test](https://github.com/ValachPatrik/claude-code-config/actions/workflows/test.yml/badge.svg)](https://github.com/ValachPatrik/claude-code-config/actions/workflows/test.yml)
![tests](https://img.shields.io/badge/tests-1%2C895-blue)
![hooks](https://img.shields.io/badge/hooks-24-blue)
![skills](https://img.shields.io/badge/skills-25-blue)
[![license](https://img.shields.io/badge/license-MIT-green)](LICENSE)

This is my setup for [Claude Code](https://docs.claude.com/en/docs/claude-code), the instructions,
skills and hooks that I use every day for agent-driven software work.

An agent that says "done" is not always done. A memory gate can look correct and never fire. A
green test can examine nothing. A redaction step can miss and print a password. Each failure of
this kind became a rule. Where text alone did not hold, the rule became a hook that blocks the
tool call or the turn, and a test that proves the hook.

```mermaid
flowchart LR
    F["Failure that<br/>looked like success"] --> R["Rule<br/>CLAUDE.md or a skill"]
    R --> H["Hook<br/>blocks the tool call or the turn"]
    H --> T["Test<br/>runs in CI"]
```

## The casebook

| Case | What went wrong | Enforced by | Proven by |
|---|---|---|---|
| [1. The gate that measured the wrong quantity](docs/cases/01-wrong-quantity.md) | A memory gate read "free memory percent". A 2 GB allocation moved it by one point, so the gate never fired. | [`heavy_job_gate.py`](hooks/heavy_job_gate.py) | [`test_heavy_job_gate.py`](hooks/test_heavy_job_gate.py) |
| [2. A password in the transcript](docs/cases/02-password-in-transcript.md) | A redaction step missed, and an admin password reached the session output. | [`env_read_guard.py`](hooks/env_read_guard.py) | [`test_env_read_guard.py`](hooks/test_env_read_guard.py) |
| [3. "No runs" is not "never deployed"](docs/cases/03-no-runs-is-not-never.md) | An empty query result almost became a false claim about history. | [`guess_claim_gate.py`](hooks/guess_claim_gate.py) | [`test_guess_claim_gate.py`](hooks/test_guess_claim_gate.py) |
| [4. Old code, not an old schema](docs/cases/04-old-code-not-old-schema.md) | A server ran from a stale checkout, and its errors looked like a database problem. | [`root_checkout_guard.py`](hooks/root_checkout_guard.py) | [`test_root_checkout_guard.py`](hooks/test_root_checkout_guard.py) |
| [5. Grep, then sed on the same file](docs/cases/05-grep-then-sed.md) | Sessions read a file with grep and then sed 6,610 times in three weeks, one extra turn each. | [`grep_sed_gate.py`](hooks/grep_sed_gate.py) | [`test_grep_sed_gate.py`](hooks/test_grep_sed_gate.py) |
| [6. An expensive model for cheap work](docs/cases/06-expensive-model-cheap-work.md) | Helper agents for cheap work (a code search, a PR description) ran on the most expensive model. | [`agent_model_gate.py`](hooks/agent_model_gate.py) | [`test_agent_model_gate.py`](hooks/test_agent_model_gate.py) |
| [7. Polling CI in the foreground](docs/cases/07-foreground-ci-polling.md) | The agent checked CI again and again in the foreground, and each check cost a turn. | [`ci_poll_gate.py`](hooks/ci_poll_gate.py) | [`test_ci_poll_gate.py`](hooks/test_ci_poll_gate.py) |
| [8. "Shall I…?" for a routine step](docs/cases/08-shall-i.md) | Turns ended with a question about a routine step that had only one answer. | [`stop_ask_gate.py`](hooks/stop_ask_gate.py) | [`test_stop_ask_gate.py`](hooks/test_stop_ask_gate.py) |

Each case page gives the failure, why it looked like success, the rule, the hook, the tests that
prove it, and the limits of the hook. The ideas behind the setup are in [ETHOS.md](ETHOS.md).

## What a guardrail looks like

The agent tries to read an env file. `env_read_guard.py` denies the call before it runs and tells
the agent the safe way:

```text
Bash: cat .env

PreToolUse hook: deny
Blocked: this command can print a secret from an env file or the environment. To see a URL, run `python3 ~/.claude/hooks/env_hosts.py <file>`: it prints scheme/host/port/db only. To list key names, use `grep -o '^[A-Z_]*=' <file>`. Pass a secret to a child process through its environment, never print it. (reads an env file)
```

## What is inside

| Path | What it is |
|---|---|
| [`CLAUDE.md`](CLAUDE.md) | Global instructions that load in every session. "I" is the user, "you" is the agent. |
| [`skills/`](skills/) | 25 user skills. Each `SKILL.md` has a description that names the moment the skill applies. |
| [`hooks/`](hooks/) | Python and shell hooks that enforce the rules. Each Python hook has a pytest test next to it. |
| [`settings.example.json`](settings.example.json) | The hook wiring and permission rules. Merge the parts you want into your `~/.claude/settings.json`. |
| [`patches/`](patches/) | Small patches for third-party plugins (superpowers, cache-tax, and others). `hooks/apply-patches.sh` applies them again after a plugin update. |
| [`examples/claude-home.gitignore`](examples/claude-home.gitignore) | An allowlist `.gitignore` to keep your own `~/.claude` in a private git repo. |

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
| `heavy-processes` | Before tests, builds, container VMs or parallel agents on a laptop. |
| `linear-issues` | Before you create or split a Linear issue, or set its milestone, project or due date. |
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
| `env_read_guard.py` | PreToolUse (`Bash`, `Monitor`, `Read`, `Grep`) | Denies commands that print `.env` values or secret variables. |
| `force_push_allow.py` | PreToolUse (`Bash`) | Allows `--force-with-lease` to your own branches only. |
| `heavy_job_gate.py` + `heavy_queue.py` | PreToolUse (`Bash`) | Puts heavy commands in a memory-fair queue across sessions. |
| `push_deps_gate.py` | PreToolUse (`Bash`) | Denies a push while the dependency folder of a configured app directory is missing, because a pre-commit hook needs it. Off until configured. |
| `root_checkout_guard.py` | PreToolUse (`Bash`) | Denies a serve script or a server command (names from the config) when it runs from a root checkout in `ROOT_CHECKOUT_GUARD_ROOTS`, not from a worktree. |
| `stop_ask_gate.py` | Stop, PreToolUse (`AskUserQuestion`) | Blocks a turn or a question that asks leave for a routine step. |
| `no_verify_gate.py` | PreToolUse (`Bash`) | Denies a git command that skips or redirects git hooks (`--no-verify`, `core.hooksPath`). |
| `grep_sed_gate.py` | PreToolUse (`Bash`) | Denies `sed -n 'N,Mp' file` right after a grep of the same file: use `grep -B/-A` or Read. |
| `zsh_modifier_gate.py` | PreToolUse (`Bash`) | Denies an unbraced `$var:<letter>`, which zsh reads as a history modifier. |
| `prod_db_guard.py` | PreToolUse (`Bash`) | Denies an app CLI command without `--production` whose env file names the production database (`PROD_DB_GUARD_CLI`, `PROD_DB_GUARD_HOST`). |
| `linear_assignee_gate.py` | PreToolUse (`mcp__linear__save_issue`) | Denies a new Linear issue with no assignee, except a QA issue. |
| `guess_claim_gate.py` | Stop | Blocks once when the last message states a guess ("probably", "I think") as a finding without a "Not checked:" label. |
| `long_message_hint.py` | UserPromptSubmit | Nudges when the last reply had more than 15 lines. |
| `context_handover_hint.py` | UserPromptSubmit, PostToolUse | Proposes a handover when the context grows large. |
| `tab_name.py` | SessionStart, UserPromptSubmit | Names the Ghostty tab after the session. |
| `project_notes.py` | SessionStart | Loads each `~/.claude/project-notes/*.md` whose `root:` frontmatter line contains the session folder. |
| `session_count_warn.py` | SessionStart | Warns when too many Claude sessions run on the machine. |
| `apply-patches.sh` | SessionStart | Applies `patches/` to the installed plugins again. |
| `sync-config.sh` | PostToolUse (`Edit\|Write\|MultiEdit`), Stop, SessionStart, SessionEnd, ConfigChange | Commits and pushes `~/.claude` to your private repo. |
| `vm_ondemand.py` | (CLI) | Starts a container VM for the test database on demand and stops it when idle. Off until configured. `heavy_job_gate.py` and `stale_serve_reaper.py` call it. |
| `stale_serve_reaper.py` | (CLI, launchd) | Stops local dev servers that nobody used for 2 hours. |

The tool-call and prompt gates run in one resident HTTP server, `hookserver.py`, not as one process per hook. `hookserver_groups.py` lists the gates of each route in order, and `hooklib.py` is their shared entry. `hookserver-install.sh` installs the launchd job and checks that the server answers. `settings-http-hooks.md` gives the `settings.json` entries, and `settings.example.json` already uses them. Each gate still runs as a command hook too, so you can wire a single gate without the server.

A sample project note is in [`examples/project-notes/example.md`](examples/project-notes/example.md).

## Requirements

- macOS. The session scripts (`handover`, `restart`, `restore-sessions`) use `osascript` to drive
  Ghostty or iTerm2. `tab_name.py` works in Ghostty only.
- `python3`, `git`, `jq` (`sync-config.sh`, `apply-patches.sh`) and `gh` (CI and PR rules).
- Optional: a container VM tool and a container runtime, only for `vm_ondemand.py`.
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
workflow (worktrees under `.worktrees/`, `gh`).

To run the stale server reaper every 10 minutes, edit
`skills/local-serve/com.claude.stale-serve-reaper.plist` first. Replace each `/Users/YOUR_USER`
placeholder and set `STALE_REAPER_ROOTS`. Then run:

```bash
mkdir -p ~/.claude/state
cp skills/local-serve/com.claude.stale-serve-reaper.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.claude.stale-serve-reaper.plist
```

### Configure

Hooks that depend on your stack read a config file: `~/.claude/hooks/config.json`, or the path in
`$CLAUDE_HOOKS_CONFIG`. It is a JSON object with one section per hook. The section name is the
hook file name without `.py` (for example `heavy_job_gate`). Each key replaces the default of that
hook. [`hooks/config.example.json`](hooks/config.example.json) lists every section and key.

- Without a config file, each stack-bound hook uses neutral defaults that cover many
  ecosystems (for example test runners from several languages).
- A feature that needs your own commands, ports or folders (the container VM, the test database,
  the dependency check before a push) does nothing until you configure it.
- A missing or invalid file gives the defaults. It never stops a hook.

Several hooks protect nothing until you point them at your repos. Set these variables in the
environment of Claude Code (the `env` block of `settings.json`) or in the launchd plist.

| Variable | Read by | Default |
|---|---|---|
| `ROOT_CHECKOUT_GUARD_ROOTS` | `root_checkout_guard.py` | `~/repo`. Colon-separated root checkouts to protect. |
| `STALE_REAPER_ROOTS` | `stale_serve_reaper.py` | `~/repo`. Colon-separated repos whose `.worktrees/` servers it can stop. |
| `STALE_REAPER_PROTECTED` | `stale_serve_reaper.py` | Comma-separated extra ports that it never stops. Ports from the config file are always protected. |
| `STALE_REAPER_IDLE` | `stale_serve_reaper.py` | `7200` seconds without use before a stop. |
| `HEAVY_QUEUE_TOTAL_MB` | `heavy_queue.py` | The physical memory from `sysctl -n hw.memsize`. |
| `VM_ONDEMAND_CPU`, `VM_ONDEMAND_MEMORY_GB` | `vm_ondemand.py` | `1` CPU, `0.5` GiB for the container VM, or the `cpu` and `memory_gb` config keys. |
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
| `ecc` | `ecc` (`affaan-m/ECC`) | `CLAUDE.md` plugin routing: the review agents in `~/.claude/agents` are copies of ECC agents (MIT). They are not in this repo. |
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
