---
name: handover
description: "Use at a task boundary (the PR or stack is merged, or the next request has a different goal; an opened PR is not one), when the context passes about 300k (also inside one task: finish the step, push, then hand over), when a session is idle with a large context, when an unrelated issue comes up mid-task, or on /handover. Also before an orchestrator opens or briefs a worker session, and before a session whose handover names an orchestrator opens a pane, hands over, opens a PR or finishes. Writes a handover file and opens a new Claude session in a Ghostty or iTerm2 pane beside this one."
---

# Handover

A long session reads its whole context on every request, and an idle hour expires the cache. A
fresh session that reads a short handover costs much less. Do these steps in order.

Do not ask the user for permission to hand over, and do not propose it. When a trigger in the
description applies, run the steps at once. The user can say to continue here; then continue.

**No next task, no handover.** When the task is done and nothing is open, queued or split off,
write no file and open no pane. Report what this session did. End the report with this exact
sentence, as its last line: "All tasks are done. You can close this session." Tools that watch sessions can use it to mark the session finished. Known gaps that need no action go in that report.

## 1. Pick the name

The name is the slug of the file and the `claude -n` name of the new session. Read the name of
this session from the `ListAgents` line "This session is <name>".

- **Same goal** (a handover for context size or an idle cache): keep the name and add a counter.
  `task-x` becomes `task-x-2`, and `task-x-2` becomes `task-x-3`.
- **Different goal**: a new name of two to four words of the next task, in kebab case.

## 2. Split off an unrelated issue

When an unrelated issue comes up mid-task and needs more than a short answer, do not work it in
this session. Write one handover file for each unrelated issue, with a new name, and open one
pane for each with kind `split`. This session keeps its own task. Do not use an Agent fork for this: a fork copies
the whole context, and it runs in the background, where the user cannot talk to it.

## 3. Write the handover file

Write `~/.claude/handovers/<YYYY-MM-DD>-<name>.md`. Git does not track this folder. Use these
sections:

- **Goal**: what the work is for, in one or two sentences.
- **Current state**: the worktree path, the branch, PR links, Artifact links.
- **Decisions made**: each decision with its reason, in one line.
- **Open items**: what is not done or not verified yet.
- **Known gaps**: each finding or limit that is known and not acted on (a review or adversary
  finding, a skipped step, an edge case). One line each: what it is, why it is left, and where its
  evidence is.
- **Queued work**: every job the user asked for that is not started or not finished, also the jobs
  that must wait. One line each: the job, why it waits, and the path of a context file that holds
  the user's words, the decisions and any research for it. A job without such context needs no file.
- **Next step**: the one action the new session does first.
- **Read first**: the files and pages the new session reads before it acts.

Every open item, known gap and queued job reaches the new session. Write it in the file, or file
an issue for it (for example a Linear issue) and put the issue link on its line. An issue holds
the full context: what, why, and the evidence. A line that only says "see issue" with no link
does not count.

A fresh session reads only files. A file the next session needs (a plan, a ledger, a design source, a screenshot, a script) never stays in a scratchpad or `/private/tmp` path, because a reboot clears it: copy it to `~/.claude/handovers/<YYYY-MM-DD>-<name>-files/` and name that path. When a research or review report arrives in this session, save
it to a file then (the scratchpad or `~/.claude/handovers/`), not at handover time. A context file
for queued work sits beside the handover as `<YYYY-MM-DD>-<name>-<job>.md`, with no line limit.

Before you open the pane, check the file against the session:

1. List every request the user made in this session. Each one is done, in Open items, or in
   Queued work. Nothing is left out because it must wait.
2. List every finding from reviews, adversaries and your own checks in this session. Each one is
   fixed or in Known gaps.
3. Each path that the file names exists, and each issue link opens.
4. If this session itself started from a handover, read that file again. Carry every open item,
   queued item and known gap from it that is not done, with its context file or issue link. An
   item drops only when it is done or the user dropped it.
5. Run `ListAgents`. A subagent of this session dies when the user closes it, and its hand-back
   reaches only this session. For each one still running: wait for its hand-back and forward
   the result to the new session, or stop it (`TaskStop`) and put its job in Open items.
   Never write "this session can be closed" while one of its subagents runs. While you wait,
   say which agents run and that the session must stay open until they report.

Follow the `findings-documents` skill: state the current state, not the session story. Put no
customer data and no secret values in the file.

## 4. Open the pane

Write the file first. The script refuses to open a pane for a missing or empty file.

```bash
~/.claude/skills/handover/open-pane.sh <worktree-or-cwd> <handover-file> <name> [handover|worker|split]
```

Kind `handover` means that the new session replaces the old session. Pass it at a task boundary
or for a context-size handover. Only this kind lets the new session stop the old session and
close its pane (section 7). The default kind is `split`.

The script splits this Ghostty or iTerm2 pane vertically and starts `claude -n <name>` in the new
pane with the prompt "Read <handover-file>, then continue from its next step." Kind `handover`
puts "First do section 7 of the handover skill" in the prompt, because nothing else makes the new
session load this skill. In Ghostty
(`TERM_PROGRAM=ghostty`) it finds the pane by the tty of the calling claude process; elsewhere it
uses `ITERM_SESSION_ID`. If it cannot find the pane or the app is not running, it prints the
command and exits non-zero. Then give the user that command to run in a new terminal.
Only the main session runs this script, never a subagent, because a subagent would split the user's pane.

A tab holds at most 5 panes (user, 2026-11-23). In Ghostty the script splits the calling tab while
it has fewer than 5 live panes, then the last tab it opened for this pane, and else opens a new tab.
A pane whose session is finished or waits to be closed does not count: pass the names of those
sessions in `CLOSABLE_PANES` (comma list, the pane titles). An orchestrator takes them from its
register. `PANE_LIMIT` changes the 5. The iTerm2 path has no limit.

Before it opens a claude pane, the script reads memory (`heavy_queue.pane_check()`: total minus used memory). At pressure
level 2 or more, or under 3 GB available, it opens nothing and exits 3. It names the rule: close a
finished or idle session, then retry. `OPEN_PANE_FORCE=1` skips the check. `--cmd` panes skip it. Kind `handover` skips it, because the new session replaces the calling session. Kinds `worker` and `split` add a session, so they keep the check. If the memory probe fails, the script opens the pane with a warning, so a broken probe never blocks a handover.

## 5. Tell the user

Tell the user in one line which pane is open, with its name. If you change the handover file or
add a context file after the pane is open, send the new session a message (`SendMessage` to its
name) that names the changed files. At a task boundary, say that this
session can be closed, and do not start the next task in it. After a split-off, continue the
task of this session.

At a task boundary, the message has this order: first the report of what this session did and
found, then the pane line, and at the very end the line that says this session can be closed.
Do not report that no subagents are still running: the close line implies it, so it must be
true. Check `ListAgents` again right before the close line; a subagent that is "completed" but
has not sent its hand-back still counts as running. A row in `ListAgents` that is not "killed"
also counts, even after its hand-back arrived: a notice "is waiting on its own background work"
means it can still wake up. `TaskStop` every such row in the turn of the close line, then run
`ListAgents` once more and write the close line only when no row of this session is in any
other state than "killed" (the user caught a missed one, 2026-12-06).

`ListAgents` does not show your own background Bash commands or `Monitor`s, and either one
keeps this session busy, so section 7 of the new session cannot stop it. In the same turn
as the pane line, `TaskStop` every background command and monitor you started (a Bash call
that timed out moved to the background too). The new session arms its own monitors.

**Before any close line, put every important item somewhere that outlives this session.** An item
that waits on the user (a deploy, a command to run, an approval) goes on a Linear issue (or a
reopened one) with its steps and file paths, not only in a handover file. Check that each file
path it names exists outside the scratchpad. When Linear is not reachable, tell the new session
to file it, and name that in the report. (User, 2026-11-29.)

Tests: `~/.claude/skills/handover/test-open-pane.sh` (a fake `osascript` and `ps`, no terminal app needed).

## 6. Orchestrator and workers

An orchestrator or a worker (a session whose handover names an orchestrator) also follows the
`orchestrating-sessions` skill: the register, the `Orchestrator:` line, refill, the user's yes,
leftovers and the report moments. A project can add its own layer.

## 7. Stop the old session and close its pane (the new session does this)

Every session that starts from a handover file does these steps. Do them after you read the
handover file and before your first edit. The old session is the session that wrote the handover
file. The new session is this session. "Stop" means the process of the old session. "Close" means
its pane.

**Exit 4 first.** Exit 4 in step 1 means that no link of kind `handover` points at this file. The
new session is a worker or a split session. Skip the other steps and say nothing about them.

**Any other failure.** When step 1 or step 4 exits with a code other than 0 and 4, stop step 7.
The same applies when step 1 shows "transcript: not found". Do not touch the old session. Tell the
user the exit code and the message of the script in one line.

1. Run `~/.claude/skills/handover/close-previous.sh <handover-file> --wait-only --wait 540` with
   the Bash `timeout: 600000`. The script waits until the old session is idle. Then it shows the old
   session id and the path of its transcript. It stops nothing.
2. Run a sonnet subagent on the end of that transcript. It reads the last report of the old
   session: open items, gaps, queued jobs, PRs and worktrees. It lists each item that the handover
   file does not have.
3. Add each missing item to the handover file.
4. Run `~/.claude/skills/handover/close-previous.sh <handover-file> --wait 30` with the Bash
   `timeout: 120000` and one `--worktree <path>` for each worktree that the handover file names.
   Leave out a detached, local-only or `[gone]` throw-away tree that the old session made only
   for a check or screenshots: it gives exit 6 (3 sessions). Name it in the report instead.
   Exit 10 is the only failure after which the old session is stopped.

The script stops the old session only when all of these are true:

- The old turn ended after the pane opened.
- No background task runs. An Artifact monitor "auto-armed on publish" or "re-armed on session
  resume" does not count.
- The old session has no cron job and did not end its turn on a question.
- `~/.claude/sessions/<pid>.json` shows the old session id with status `idle`. The script checks
  this again right before the stop.
- Each worktree is clean, and its HEAD is on a remote branch.
- The process still runs claude on the old tty. If it does not, the script exits 8 at once.
- The link names the pane of the new session.

Then it sends SIGTERM to the old process and closes the old pane by its pane id. Any error in a
check counts as busy. Each AppleScript call gets 20 s at most. Use `--dry-run` to see the plan.

| Exit | Meaning |
| --- | --- |
| 4 | No `handover` link: a worker or split session. Skip step 7. |
| 5 | The old session is busy. The output names each reason. |
| 6 | A worktree has changes or commits on no remote branch. |
| 7 | The old process did not stop after SIGTERM. The pane stays open. |
| 8 | Nothing stopped, and the pane stays open (old session already ended, or the link has a missing field). |
| 9 | The old pane is the pane of the new session. |
| 10 | The old session stopped, but the pane did not close. Close it by hand. |
| 11 | The link names another pane, not the pane of the new session. |
| 12 | The link lookup failed. Nothing stopped, and the pane stays open. |

Kinds `worker` and `split` never stop the old session. Tests: `test-close-previous.sh`.
