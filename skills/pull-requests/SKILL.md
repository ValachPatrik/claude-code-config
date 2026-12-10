---
name: pull-requests
description: "Use before `gh pr create` or `gh pr edit` of a description (link the issue the way the tracker expects; every PR of a stack links the one stack issue), `gh pr merge` (always `--squash`), `gh stack` submit, link or restack, `git rebase` or force-push of a shared branch, and before planning a change too big for one PR or writing a spec. Fix a bug an open PR introduced inside that PR. Update the PR description with every change."
---

# Pull requests

**While a PR is open on the branch you are working on, its description is part of the
deliverable.** Update it in the same pass as the code — when the branch grows a change the
description does not cover, the description is out of date, not pending.

**A body edit is done only after a read-back.** Read the live body with
`gh pr view <n> --json body -q .body`. Count the new text (1 or more) and each replaced old line
(0). Put both counts in the report. "Body fixed" without the counts is not a report.

**If the repository commits a PR template, it wins — every section, every limit.** A
description must not depend on which machine wrote it, and the repo's copy is the one every
teammate and every fresh checkout gets. A typical path is `.github/pull_request_template.md`. A project skill can add more steps, for example
to write the description from a subagent with a clean context rather than from the working
conversation. Follow both; nothing below overrides them.

Where there is no template, structure it as: the problem stated plainly, the fix, the files it
touches. Open with one sentence naming what the PR delivers, then:

- **A table for a set of changes** — `| Issue | Fix | Files |`, one row per change. The Issue
  cell names the symptom *and* the mechanism behind it; the Fix cell says what happens now,
  including any limit on where it applies; the Files cell lists inline code paths. **A short
  prose block plus a bare line of file paths** for a single substantial change, under its own
  `## <what it is>` heading.
- **Factual, not narrative.** Same rules as a findings document: state what is, not what
  happened in what order. No session story, no "then it turned out", no build-up to the
  conclusion. Concrete numbers, exact identifiers, real values — counts out of totals,
  timeouts, config keys.
- **A reviewer with no context understands it.** Explain each shorthand where
  it first appears: a test case number (the set it comes from, the full key, the
  question), an issue number (what it is about), an internal id (what it names), a tool name or check type.
  Give the problem with one real example, and the reason for each changed line. A PR that said
  only "case 09" left the reviewer without context.
- **No verification section.** Test, lint and build results do not go in the description.
- **No follow-ups / "not in this PR" section** unless the user approved those follow-ups. Report
  them to the user instead and let the user decide.
- **Say what is shared and what is one deployment's config**, inside the template's sections, not
  as headings of its own. The walkthrough separates them, and the blast-radius section says
  which. Sort by where the code lands, not by what prompted it: a change that reads as
  specific but lives in shared code is shared.

## Issue links

Link the issue of each PR the way your tracker expects, so the tracker shows the PR state and
closes the issue on merge. Example for Linear: a last line `Linear: Fixes ABC-123`.

- **One issue per PR.** Before `gh pr create`, find the issue for the work. If none exists,
  create one, assigned to the user, in the right project and milestone (see the `linear-issues` skill).
- **A stack has one issue, and every PR of the stack links it with a closing word.** No
  sub-issue per PR. The tracker closes an issue only after every linked PR merges or closes, so
  the last merge closes it.
- **Never use a contributing word ("Part of").** It never closes the issue. "Fixes" on only the
  bottom PR of a stack, "Part of" on the rest, left the issue open after the whole stack merged.
- **Never suggest Linear's "Parent auto-close".** A parent issue can wait for new sub-issues, so
  it is closed by hand.
- **Check after merge** that the PR's issues are Done (`get_issue`); set any that are not.

## Merging

**Every merge is a squash merge.** One PR: `gh pr merge <n> --squash`. A native stack:
`gh stack merge <stack-number> --squash --yes`, which writes one squash commit per PR. Never
`--merge` or `--rebase`. The squash subject is the PR title, so put any marker the subject needs (for example a deploy-control tag) into the title before the merge. `--match-head-commit` takes the full
40-character SHA (`git rev-parse <branch>`), not a short one.

**A base that moved after the checks.** A busy base moves while checks run. Write
down the base SHA that each check ran against (OLD). Before the merge, fetch and compare OLD with
`origin/<base>` (NEW). Check only that delta, once:

1. Read the delta first (next rule). A conflict of intent stops the merge, whatever the tests say.
2. GitHub says CONFLICTING: merge `origin/<base>` in, fix, then step 3 on the new head.
   GitHub says MERGEABLE: do not merge the base in. The squash merge applies the PR to NEW anyway,
   and a merge-in only makes a new head and a new pre-push run.
3. If the project has a test selector, run it on OLD..NEW and run only what it names. Else: no delta file in the PR diff, in a file a PR test imports, a migration, a lockfile or a
   config schema means no new checks; else run the PR's tests that reach a delta file.
4. Typecheck only when the delta changes a signature, type or export that the PR imports.
5. A failure: run the same test on `origin/<base>` alone before you blame the PR. Call it a base
   failure only when the base run fails with the same error message. A local connection error
   (a cold test VM) proves nothing.
6. The base moved again during step 3: check only the new delta. Never start a full round again.

Name OLD, NEW and the result in the report: "base moved 40 files, selector: skip, merged".
A nightly full run is the backstop for a delta that no test reaches.

**Read what the base did, not only which files it changed.** Do it at each base move, at each
merge-in, and before you open the PR. List the delta commits that touch your files or their
directories (`git log --oneline OLD..NEW -- <dirs>`). Read each
one's diff, and the PR description of a large one. Look for:

- **The same issue, or the opposite direction.** Another session fixed your bug, or changed the
  same behaviour in the other direction. Stop and tell the user (or the orchestrator) in one line:
  both PRs, what each does. Do not merge over it.
- **A refactor or a new standard.** A rename, a moved helper, a new component, a new token or
  style rule, a removed pattern. Change your diff to the new form. Never put back what the base
  removed (an old name, an old import path, an old class, an old copy text).
- **A changed contract you use.** A function signature, a stored shape, a route, a prop. Fix the
  callers in your diff.
- **New work that meets yours.** A clean text merge does not prove that the two changes work
  together. A new migration in your chain with your revision id or parent: renumber yours on top
  (two `0026` on `0025`). A new test or caller of what your branch refuses or changes:
  run it on the merged tree.

Also, before you open: `gh pr list --base <base> --state open --search "<area words>"` and the
files of each hit. An open PR on the same files is the same check, earlier.

**A check in the PR names the PR head.** Before you put a check id or result into a PR or a
report, compare its SHA with `gh pr view <n> --json headRefOid`. A merge-in without a conflict, or a
base move, changes no PR code: check only the delta, as above. A conflict fix changes PR code:
run the checks of that code again.

**After the last merge of a task, clean up without asking** (user, 2026-11-30). This is an
exception to "ask for a delete". It covers only what the task itself made:

- Delete the remote branches the task pushed that GitHub did not delete (`git push origin
  --delete <branch>`): temporary check branches such as `<n>-basecheck`, and merged PR branches.
- Remove the task's worktrees when clean (`git worktree remove`, no `--force`). Then delete
  their local branches (`git branch -D`: a squash merge leaves them unmerged). This includes the worktree this session runs in: remove it as the last step,
  with `git -C <root checkout> worktree remove <path>`. The session closes after the merge, so
  its cwd is no reason to keep the tree (user, 2026-12-02). Start that call and every later Bash
  call with `cd <root checkout> &&`: a call in the removed folder fails (3 sessions).
- Drop the task's local test databases (for example `app_<issue-id>_*`, on the test database)
  in the same turn as the merge. Never leave them as a gap:
  they hold no real data and only use resources (user, 2026-12-01). If the test database is down,
  restart it (`local-serve` skill), then drop each one with the database client
  (`drop database <db> with (force)`).
- Then compare `origin/<base>` with the tested tree: `git diff --stat <tested> origin/<base>` is
  empty. A file that a plain stack's squash kept (a deleted plan) gets a fix PR.

Still ask for: a branch, worktree or database that another task or person made; a worktree with
changes; closing a review finding (that is a product decision).

## Bringing main into a pushed branch

A branch on the remote outside a native stack takes `git merge origin/main`, not a rebase or an amend.
The classifier denies the force-push that a rewrite needs. The squash merge gives the same
result. Compare the changed files with the tested tree after the merge.

## Fixing a bug that an open PR introduced

Fold the fix into that PR: a commit on its branch, then restack everything above it. Ask before
the force-push of a branch that has an open PR. A branch with no PR yet (a stack you restack
before opening) needs no ask. Push it yourself in the one literal form that the allow rule in
`~/.claude/settings.json` matches: `git -C <worktree> push --force-with-lease=<branch>:<sha> …
--atomic origin <branch>:<branch> …` (`stacked-prs.md`). Only when that form is denied, give me
the `! git push …` line; do not retry (user, 2026-12-06: a script line for me was not needed). Never put it in a follow-up PR. Only a bug that is already on `main` gets a
follow-up.

## Reference files

Read the file for the moment you are in, before you start it. Two rules hold even before you
read it: a rewrite of a shared stack needs the lock first (see `stacked-prs.md`), with no `--update-refs` over a foreign
branch, and before each PR of a stack opens you re-fetch `origin/main` and rebase.

- Splitting a big change into a stack, drawing PR boundaries at planning time: `splitting-a-big-change.md`
- Working plans (scratchpad) versus the design PR, and what a design PR carries: `working-plans-vs-the-design-pr.md`
- Native stacked PRs, `gh stack`, restacking, pushing, locks, images in descriptions: `stacked-prs.md`
