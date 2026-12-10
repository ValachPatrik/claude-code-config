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
order), the items not queued and why, and the project skills. The orchestrator keeps these lines
in Settings too: **Backlog** (issues filed and not started), **Known failures**, **Test
workspaces** and **Owners** (sessions that own files). Then **Workers**, **Leftovers** and
**Log** (one dated line per event, newest last).

## Speed mode

Off by default. The user turns it on or off in words ("speed mode on", "speed mode off"). On
either word, in the same turn: set the line in the register Settings, then send it to every live
worker (`SendMessage` to each pane; a busy one gets it at its next event). The setting holds for
this orchestration and its successors until the user ends it. The user can name a subset
("speed mode A and C").

- A. No screenshots. Code review and tests prove a UI change. The PR body has no screenshot step.
- B. No timings and no live agent or tool runs before the merge. The PR body says "not measured"
  or "checked after the deploy"; the orchestrator runs them once after the deploy. A real external
  write still needs the user's yes. B also moves the stress-test examples to after the deploy.
- C. No "merge the tip, then check again" when GitHub says MERGEABLE. Check only the base move
  (the project's test selector on OLD..NEW, if it has one). Merge the tip only when GitHub says
  CONFLICTING.

Speed mode never drops: the worker's review and re-review, the project's own must-keep rules, the
merge yes.

## Orchestrator duties

**At each wake:** read the incoming reports, then update the register, then act.

**Refill check at every wake, without a prompt from the user** (user, 2026-11-28: "I do not
have to remind you to spin up stuff"). A wake is each worker message, `Monitor` expiry and user
prompt. Before the turn ends:
1. When the load rule allows a pane, open the next item that has no file overlap with an open branch.
2. A user decision unblocks an item: put it in the queue at once, in the same turn as the
   decision. A decision that stays only in the log is a missed start.
3. A held item names its blocker in the register (a PR, an overlap, the load, a question).
End no turn with a startable item that has no named blocker.

**Before you start an item**, without asking (a slot frees when a worker finishes and you
checked its cleanup):
1. Read the issue: it is still open, nobody else holds it (grep the handover folder, `git
   ls-remote` for its branch), and it is not someone else's.
2. An item that needs a product decision: skip it, put the question on the user list, take the
   next item. A product decision is a choice that the issue, a user answer or existing code does
   not settle: what a user sees or reads, a new behaviour, a scope.
3. Assign the issue to the user only now, when its worker starts (research counts as the start;
   a pane refused with exit 3 has not started).
   Never assign a queued issue or a whole batch of issues. An issue that you or a worker file and
   do not start gets no assignee and the state Backlog (`save_issue` with `assignee: null` and
   `state: "Backlog"`): add it to the Backlog line in Settings, and
   remove it there when a worker starts it. Write the worker handover, then open the pane
   (`handover` skill, `open-pane.sh … worker`). The script refuses (exit 3) at pressure level 2
   or more or under 3 GB available. On exit 3, append one line to
   `~/.claude/handovers/waiting-for-room.txt`: worktree, handover file, name and
   kind, tab-separated. `resource_watch.py` prints the exact `open-pane.sh` command for the first
   line when there is room; it opens nothing. Run that command, and delete the line after the
   pane opens. Meanwhile close a finished or idle session. Never set `OPEN_PANE_FORCE=1` unless
   the user says so.
A worker that stops on a user decision keeps its slot.

**Ask decisions one at a time.** When the user list has decisions, ask them with
`AskUserQuestion`, one question per call, each with its full context: the issue, what a person
sees now, each option and its effect, and the recommended default. Act on each answer before the
next question.

**Write each user decision into its issue in the same turn** (user, 2026-11-29: "so that you do
not ask me again and again"). Post it as a comment on the issue, in the form
"Owner decision (<date>): <decision>", then start the item. When the tracker fails, write
it to a pending file in the register's files folder, tell the user, and post it when the tracker works.

**Verify, do not trust.** Before the register says merged, Done, cleaned up or body fixed, check it:
`gh pr view <n> --json state,mergeCommit`, `gh pr view <n> --json body` for a body claim, `git worktree list`, `git branch --list`,
`git ls-remote --heads origin <branch>`, the Linear status. Write "(worker)" after a claim you did
not check. A `git branch -r` hit is a local copy, not the remote: check a remote branch only
with `git ls-remote`.

**Check a brief or a ruling before you send it.** A claim about existing behaviour (a default, a
stored shape, what old data reads as) names the file and line that show it. A ruling on a review
finding, from an orchestrator or an SDD controller, agrees with the issue's "Done when" and the
real config. An unchecked line is a wrong requirement (2 issues).

**Worker count by load.** When the register settings say "by laptop load", there is no fixed
count. At each wake, read the first line of `heavy_queue.py status` (available memory and pressure
level) and `sysctl -n vm.loadavg`. Open one more worker only when `open-pane.sh` would open it:
pressure level 1, 3 GB or more available memory, and a 5-minute load under 3 x the CPU count
(`sysctl -n hw.ncpu`; user, 2026-11-30: raised from 2 x). `resource_watch.py` uses the same
numbers. Do not wait for a wake to find room: keep a `Monitor` on
`python3 ~/.claude/skills/orchestrating-sessions/resource_watch.py` (`timeout_ms: 1800000`, arm it
again at expiry, copy the line into each handover). It prints a line when a refused pane waits in
`waiting-for-room.txt` and `open-pane.sh` would open it; open it at once (user,
2026-11-30: "resources are maximized"). At level 2 or a
higher load, open none: list the panes to close and stop servers that no live worker uses. At
level 4, also tell the busiest workers to hold heavy jobs. A session that is idle and finished
still uses memory until its pane closes. `resource_watch.py` and the session list in
`open-pane.sh` show only processes with a tty.

**Free resources at each wake** (user, 2026-11-30). Check the container VM and the listening dev and app servers with their worktree (`lsof -a -p <pid> -d cwd`). Tell
the owner of a server whose worktree has no live worker to stop it, or stop your own by PID.
While a worker or a pane waits for memory, also tell each worker whose server is up more than 15
minutes to stop it now, unless it takes screenshots this minute. Never
stop, resize or restart the container VM by hand: `stale_serve_reaper.py` stops it after 20 minutes with no running container
(`local-serve` skill). Name the panes to close in each message to the user.

**Worker count.** Keep the count from the register settings, or follow "Worker count by load".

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
A past "force" yes (`OPEN_PANE_FORCE=1`) and a "merge when ready" also do not carry to another
pane or another PR.

**Leftovers.** Every open PR, branch, worktree, private database, test object, known gap and
documented limit that a worker reports goes into **Leftovers**. Close each one in one of three
ways: done (link or check), a Linear issue (link), or the user accepted it (quote and date). Check
the leftovers at each worker finish and before your own handover, together with the worker's
handover file and `gh pr list --author @me`. Remove the worktree of a finished worker without
asking when it is clean, its branch head is the merged PR head, and no process has its cwd there.

**Known failures.** The register Settings line "Known failures" holds the one list of flaky tests
and base failures, each with its issue. No skill holds the list. Before a worker or you call a
failure new, grep that line and search the tracker for the test file name. Found: the worker names
the issue in its PR and does not fix it there. Not found: file it (`linear-issues`, no assignee,
state Backlog) without asking, then add it to the list. Never ask the user whether to file it.

**Check the worker's review before the merge yes.** You run no review of a worker's PR. At each
ready report, check that the worker's own review ran on the PR head. The report names the review
file path, the reviewer model, the reviewed SHA, and the open blocking and should-fix items. Check
that the SHA equals `gh pr view <n> --json headRefOid`, and that the open count is 0, or that each
open item has the user's accept or an issue link. Then answer "report complete: <sha>". A report
without these items goes back to the worker with the missing items. Do not review it yourself.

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
- Its own review, check and screenshots are done. Send the ready report (section "Check the
  worker's review before the merge yes").

A worker never waits for a reply to continue, with one exception: it asks the user for the merge
yes only after the orchestrator answers "report complete" for the PR head. A new push needs a new
ready report. A worker asks the user, not the orchestrator, for any yes.

## Red flags

| Thought | Do instead |
|---|---|
| "The worker said merged, I write it down" | Check with `gh`, or mark it "(worker)". |
| "The user said yes to me, I pass it on" | Name the pane; the user says yes there. |
| "The slot is free, I ask which item next" | Open the next queue item. Ask only for a product decision. |
| "I explain the worker's cause to the user" | One sentence of what it needs. Detail stays in the register. |
| "I add this rule to the register" | Rules go into the skill for their layer. |
| "I review the worker's PR to be safe" | Check its ready report only; send back a report with a missing item. |
