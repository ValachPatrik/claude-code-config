---
name: session-log
description: "Use at the end of a task that used subagents or more than about 15 tool calls, before the final report. Append one entry on how the session flowed: what fired, what was wasted, where tokens went. Do it without asking, in the same turn."
---

# Session log

Use this skill at the end of a substantial task. The log shows how sessions flow, so that
repeated friction becomes a fix to `CLAUDE.md`, a skill, a hook or the skill gate. The
mistakes log records defects in the work; this log records waste in the process.

## When to add an entry

- Add one entry at the end of a task that used subagents or more than about 15 tool calls.
- Add one also when the user corrected the process: the order of steps, the scope, the model,
  too many questions, too much output.
- Do not add one for a short question, a single edit or a quick lookup.
- Write it in the same turn as the final report, without asking. Say so in one line.
- When the user sent two or more prompts, also add a `prompt-log` entry in the same turn.

## How to fill an entry

1. **Flow.** The phases in order, in one line each: what happened and roughly how many tool
   calls. Name each subagent with its model and what it did.
2. **Fired.** The skills you invoked, and why. For the skill gate, read the newest file in
   `${TMPDIR:-/tmp}/claude-skill-gate/` (`ls -t | head -1`): it lists `loaded` and `denied`.
   A skill that should have fired and did not goes under friction.
3. **Friction.** Each waste, with one class from the list below and a short fact. Count the
   wasted calls where you can.
4. **Token sinks.** The two or three largest costs: a big file read whole, a long tool output,
   a subagent that re-read the full context, a browser session.
5. **Proposal.** One concrete change that would have removed the largest waste, or `none`.
   If the change goes into `~/.claude`, make it in the same turn without asking. Then tell the
   user in one line what changed.

Facts only. No narrative and no praise. Never record a teammate's name or customer data.

## Friction classes

- `wasted-call`: a call that failed, was denied or was repeated with no new input.
- `over-read`: a file or output read whole when a section or a grep was enough.
- `redundant-load`: the same skill, file or context loaded twice.
- `missed-skill`: a skill that applied but did not fire, or fired late.
- `false-gate`: the skill gate or a hint fired where its skill did not apply.
- `wrong-model`: a subagent ran on a model too large or too small for its work.
- `serial-wait`: independent work ran one after the other, or the session waited idle.
- `question-churn`: a question to the user that the code, the request or a default answered.
- `rework`: work redone after a user correction or a late finding.
- `tool-block`: a permission or classifier denial that stopped a step.
- `scope-creep`: work nobody asked for.
- `stray-input`: typed input that went to the wrong target and fired a side effect.
- `stale-state`: work built on a fetch, branch tip or table that was already out of date.

If no class fits, add one to this list and tell the user its name in one line.

## Promotion

- **Three entries with the same cause** in different sessions: make a fix in the same turn
  without asking, and tell the user in one line. A cause is the mechanism that one fix would
  stop, for example "zsh glob aborted a grep chain". A shared class alone triggers nothing.
  Name the place: `CLAUDE.md`, a
  skill description, a skill body, a `skill-gate.py` pattern (with a test first), or a hook.
- After the fix lands, add one line under "Folded" in `entries.md` that names the
  class, the cause, the fix and the date. Leave the entries; the fix makes them stop.
- To check if a fix or rule works, run `python3 ~/.claude/skills/session-log/session_stats.py
  --since <date the rule landed>`. It prints cost per week and per rule date, subagent cost by
  role and model, handover compliance and the top denials. Tests: `test_session_stats.py`.

## Size

Keep 60 entries at most, about one week. When the log is full, do a promotion sweep of the
entries that will go: find each cause in three or more sessions with no "Folded" line, and
promote it. Then remove the oldest entries until 40 remain. Git history keeps the removed entries.

## Entry format

```
### 2026-10-14 · example-repo · token-cost review of CLAUDE.md
- Flow: review (6 calls) → 4 parallel conversion subagents, sonnet → adversarial check, sonnet → fixes (12 calls)
- Fired: git-hygiene (gate deny, then load)
- Friction: wasted-call — zsh glob aborted a grep chain (1 call); tool-block — classifier denied the settings.json edit (3 calls)
- Token sinks: CLAUDE.md read whole twice; a large file read by a subagent
- Proposal: none
```

## Adding an entry

1. Append the entry to the end of `~/.claude/skills/session-log/entries.md`.
2. Use the heading format `### <date> · <repo> · <task in a few words>`.
3. To check for a repeat, grep `entries.md` for two or three key words of each friction fact
   (the tool, the command, the error), not for the class name.
4. Read whole entries only when a cause reaches three entries.
5. Count the entries (`grep -c '^### '`). Above 60, follow "Size" before the final report.
6. Do not read `entries.md` in full to add one entry.
