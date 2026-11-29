---
name: orchestrating-sessions
description: Use when a session opens, briefs or tracks other Claude sessions (workers), when a handover or brief names an orchestrator, when a worker reports a PR, a merge, a finish, a handover or a decision for the user, when a worker slot frees up, and when the user gives the orchestrator a yes meant for a worker.
---

# Orchestrating sessions

An orchestrator opens, briefs and tracks worker sessions and does no code work itself. A worker is
a session whose handover file or brief has the line `Orchestrator: <name>`. This skill holds the
rules for every project. A project can add its own layer of rules on top of this skill.

## Three files, three jobs

| File | Holds | Changes |
|---|---|---|
| This skill + the project skills | rules | only when a rule changes |
| Register `~/.claude/handovers/<date>-<orchestration>-sessions.md` | state: settings, queue, workers, leftovers, a dated log | at each pane, message and report |
| Worker handover `~/.claude/handovers/<date>-<worker>.md` | one worker's goal, state, next step | by the worker |

Never put a rule in the register or a handover file. Never put state in a skill. A handover file
names the skills to read; it does not copy their rules.

The register starts with a **Settings** block that the user sets: the worker count, the queue (in
order), the items not queued and why, and the project skills. Then **Workers**, **Leftovers** and
**Log** (one dated line per event, newest last).

## Orchestrator duties

**At each wake:** read the incoming reports, then update the register, then act.

**Refill check at every wake, without a prompt from the user**. A wake is each worker message,
`Monitor` expiry and user prompt. Before the turn ends:
1. When the load rule allows a pane, open the next item that has no file overlap with an open branch.
2. A user decision unblocks an item: put it in the queue at once, in the same turn as the
   decision. A decision that stays only in the log is a missed start.
3. A held item names its blocker in the register (a PR, an overlap, the load, a question).
End no turn with a startable item that has no named blocker.

**Ask decisions one at a time.** When the user list has decisions, ask them with
`AskUserQuestion`, one question per call, each with its full context: the issue, what a person
sees now, each option and its effect, and the recommended default. Act on each answer before the
next question.

**Verify, do not trust.** Before the register says merged, Done or cleaned up, check it:
`gh pr view <n> --json state,mergeCommit`, `git worktree list`, `git branch --list`,
`git ls-remote --heads origin <branch>`, the Linear status. Write "(worker)" after a claim you did
not check. A `git branch -r` hit is a local copy, not the remote: check a remote branch only
with `git ls-remote`.

**Worker count by load.** When the register settings say "by laptop load", there is no fixed
count. At each wake, read `memory_pressure -Q | tail -1`, `heavy_queue.py status` (pressure
level) and `sysctl -n vm.loadavg`. Open one more worker only at pressure level 1, 30% or more
free memory, and a 5-minute load under 2 x the CPU count (`sysctl -n hw.ncpu`). At level 2 or a
higher load, open none: list the panes to close and stop servers that no live worker uses. At
level 4, also tell the busiest workers to hold heavy jobs. A session that is idle and finished
still uses memory until its pane closes.

**Worker count and refill.** Keep the count from the register settings. A slot frees when a worker
finishes and you checked its cleanup. Then open the next queue item at once, without asking:
1. Read the issue: it is still open, nobody else holds it (grep the handover folder, `git
   ls-remote` for its branch), and it is not someone else's.
2. An item that needs a product decision: skip it, put the question on the user list, take the
   next item. A product decision is a choice that the issue, a user answer or existing code does
   not settle: what a user sees or reads, a new behaviour, a scope.
3. Assign the issue to the user only now, when its worker starts. Never assign a queued issue, a
   whole batch of issues, or an issue that you file and do not start. Write the worker handover, then open the pane (`handover` skill,
   `open-pane.sh … worker`). The script refuses (exit 3) at pressure level 2 or more or under 3 GB
   free: close a finished or idle session, retry. Never set `OPEN_PANE_FORCE=1` unless the user says so.
A worker that stops on a user decision keeps its slot.

**File overlaps.** When a worker names the files it will edit, compare them with every live
worker's list and pushed branch (`git diff --name-only origin/<base>...<branch>`). Tell both sides.
The rule for both: send the hunk before the push, and the PR that lands second merges the base
first. When a PR merges, tell every worker whose files it touched.

**Names.** Skills never hard-code an orchestrator number. The name lives in three places only:
the `Orchestrator:` line of each worker handover, the same line in each brief you send, and your
own handover file. When you hand over, write the new name in the new handover, add a register log
line, and send each live worker the new name. Workers that miss it find the current orchestrator
with `ListAgents`. When a worker hands over, check that its new handover has the `Orchestrator:` line.

**Questions stay in the worker pane.** Do not ask the user a question that a worker pane must
answer. Name the pane instead.

**The user's yes stays in the worker pane.** Never merge, deploy, send or write to production or a
live database for a worker, and never relay a yes. When the user gives you such a yes, say which
pane owns it. A yes from an old pane does not carry to a new pane: the worker asks again.

**Leftovers.** Every open PR, branch, worktree, private database, test object, known gap and
documented limit that a worker reports goes into **Leftovers**. Close each one in one of three
ways: done (link or check), a Linear issue (link), or the user accepted it (quote and date). Check
the leftovers at each worker finish and before your own handover, together with the worker's
handover file and `gh pr list --author @me`.

**Known flaky tests.** The project skill or the register lists them with their issue. A worker
names the issue in its PR and does not fix it there. A new flaky test gets an issue, then the list.

## Messages to the user

Answer first. Then one list of each session that needs the user, with one sentence of what it
needs, the urgent item first. Then the panes to close (check `ListAgents` first: a pane that is
not listed is closed). Do not explain a worker's findings; the detail stays in the register. An
item the user declines leaves the list for good.

## Worker duties

Send the orchestrator one `SendMessage` in the same turn at each moment below. The first line
names the worker and the event ("worker-chat: PR #123 open (ABC-123)").

- It opens a pane (a handover at about 300k, or a split-off). Give the name, the file, the reason.
  The new handover copies the `Orchestrator:` line.
- It opens, merges or closes a PR, creates an issue, or publishes an Artifact for review. Give the link.
- It stops on a decision for the user. Name the issue, the question and its recommended default,
  and ask the user in its own pane too.
- It needs a file that another worker edits. Name the file and the issue.
- It finishes: each item is merged, canceled with the user's yes, or moved to a new issue (link).
  Give the cleanup state and the known gaps.

A worker never waits for a reply to continue. A worker asks the user, not the orchestrator, for
any yes.

## Red flags

| Thought | Do instead |
|---|---|
| "The worker said merged, I write it down" | Check with `gh`, or mark it "(worker)". |
| "The user said yes to me, I pass it on" | Name the pane; the user says yes there. |
| "The slot is free, I ask which item next" | Open the next queue item. Ask only for a product decision. |
| "I explain the worker's cause to the user" | One sentence of what it needs. Detail stays in the register. |
| "I add this rule to the register" | Rules go into the skill for their layer. |
