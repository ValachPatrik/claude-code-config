---
name: prompt-log
description: "Use at the end of a task where the user sent two or more prompts, in the same turn as session-log, before the final report; and when asked for a prompt review. Log each user turn that shows friction (a correction, a nudge to continue, a repeated rule) and what came before it. Propose rules; never add one."
---

# Prompt log

This log reads the task from the user's side. The session log records waste in my process,
and the mistakes log records defects in the work. This log records the user turns that show
friction, and the context before each one. Repeated themes become proposed rules. **The
user adds every rule by hand.** This overrides the "add a rule at once" rule in the global
`CLAUDE.md` for this log only.

## When to add an entry

- At the end of a task where the user sent two or more prompts. Add it in the same turn as
  the session-log entry, before the final report. Say so in one line.
- Add no entry when no turn shows friction. Say "prompt log: no friction" in the final report.

## How to fill an entry

1. Run `python3 ~/.claude/skills/prompt-log/extract.py --latest` from the directory the
   session started in: the transcript folder is named after it. From anywhere else, pass
   `--session ~/.claude/projects/<folder>/<session id>.jsonl` instead. Each line is one user turn with `hint`, `prev_assistant`
   (the end of my message before it), `tools_before`, `rejected_before`, `errors_before`,
   `api_error_before`, `context_tokens` and `reply_gap_s`. The `hint` is a regex guess.
   Classify from the text. A "continue" with `api_error_before` true is not a `nudge`.
2. For each turn with friction, write one line: the class, a paraphrase of the turn, and the
   cause in my previous message or step.
3. **Rule.** Record `none`, `"<rule>" not loaded`, `"<rule>" did not fire` or `"<rule>" ignored`.
   Judge against the rules the session had, not today's rules. `CLAUDE.md` and the memory
   index load at the start and again at some later points, such as a compaction. The
   transcript records each load, and `instructions_loaded_at` gives the last one. A rule
   whose first commit (`git -C ~/.claude log --reverse -G '<phrase>' -- CLAUDE.md`) is later
   than that time is `not loaded`: the session was not restarted. A skill body loads when the
   skill is invoked, and a hook runs fresh on each call. Check the global `CLAUDE.md`, the
   skills and the memory index before you write `none`.
4. **Cost.** Count the extra user turns and the reworked tool calls that the friction caused.

Paraphrase. Never quote customer data, a teammate's name or a secret. The entries file is
tracked in git.

## Classes

- `correction`: the user corrected a result, a claim or an action.
- `redirect`: the user changed the approach or the scope in the middle of the task.
- `repeat-instruction`: the user restated a rule that the config already holds.
- `nudge`: a turn such as "continue", "yes" or "go": I stopped where I could go on.
- `answered-question`: the user answered a question that the repo, the docs or a run could answer.
- `missing-context`: the user supplied a fact that a handover, the memory or the repo held.
- `unclear-output`: the user asked what my message meant, or asked for a shorter one.
- `interrupt`: the user stopped a step that was running.
- `resend`: the user sent the same prompt again after an interrupt or a rewind.
- `rejection`: the user rejected a tool call.
- `stale-command`: the user acted on a command I gave, after a later step of mine made it fail.
- `gap-question`: the user asked about an effect that my diagnosis or report should have covered.

If no class fits, add one to this list and tell the user its name in one line.

## Proposals

- **Three entries with the same class and the same cause**, in different sessions: add one
  line under "Proposals" in `entries.md`. Give the exact rule text, where it goes (`CLAUDE.md`,
  a skill, a hook) and the entry dates. Tell the user in one line. Do not add the rule.
- When the user adopts or declines a proposal, move its line to "Folded" with the decision
  and the date.

## Review

On a request for a prompt review, across many sessions:

1. Run `extract.py --since-days <N> --exclude <current transcript>` and redirect to a file
   in `~/.claude/prompt-log-data/`. That folder is not tracked: the transcripts hold
   customer data.
2. Use `--summary` for the counts. Give a sonnet subagent the turns whose `hint` is not
   `other`, plus a random sample of 150 `other` turns. It classifies them and groups the
   themes. For each theme, it names the rule it maps to, or proposes one.
   Then check each cited rule against `instructions_loaded_at`, as in step 3 above. For a rule
   that exists now, compare the friction rate in turns with and without the rule loaded. A rule
   that cut its rate needs no proposal.
3. Publish the result as an Artifact. Show the counts, the themes with their cost, and the
   proposals. Add each proposal to "Proposals" in `entries.md`.

## Size

Keep 40 entries at most. When the log is full, remove the oldest entries whose class and
cause have no repeat.

## Entry format

```
### 2026-11-15 · example-repo · prompt-log skill
- Turns: 4 (2 friction)
- correction — I asked about scope although the user had answered it; cause: I did not read the earlier answer. Rule: "Research before you ask" ignored. Cost: 1 turn
- nudge — the user said "go" after my plan; cause: I stopped for an approval nobody needed. Rule: none. Cost: 1 turn
```

## Adding an entry

1. Append the entry to the end of `~/.claude/skills/prompt-log/entries.md`.
2. To check for a repeat, run `grep -n '<class> —' ~/.claude/skills/prompt-log/entries.md`.
3. Do not read `entries.md` in full to add one entry.
