## Stacked PRs

GitHub has **native stacked pull requests** (generally available since mid 2026). `gh extension install
github/gh-stack`, then `gh stack init/submit/view/modify`.

- **`gh stack submit` and `gh stack link` open new PRs as drafts** unless given `--open` (only
  with `--auto` or a non-TTY; the interactive editor defaults to ready). `--open` also marks
  *existing* PRs ready, so it un-drafts a PR left as a draft on purpose. After any submit, link or restack read `isDraft` on every PR in the
  stack — a PR inserted later (a design PR at the base) is the one that silently stays a draft.
- **Do not hand-maintain what the stack widget owns.** A markdown table of the chain, or
  a `Base: <branch>` line in each description, is a copy of a live thing: it goes stale
  the first time a PR merges or the shape changes. Merge order, bases and rebasing
  belong to the stack, not to eight descriptions. What the widget does *not* say is
  worth keeping — which sub-group a PR belongs to when two runs of work share one stack.
- **Fix a bug in the PR that introduces the file, not in a convenient later one.**
  Putting it higher leaves the earlier PR shipping something broken, correct only
  because a later PR repairs it. "Latent because nothing exercises it at that height" is
  not the same as correct — it is the reason the bug lived in the first place. Branches
  above pick the fix up by rebase anyway. The test is where the buggy code came from, not
  whether the symptom also shows on `main`: code an open PR added is fixed in that PR.
- **A claim that compares your branch to another branch's tree goes stale.** "Identical
  trees to <the original PR>" was verified and true when a split was made, and false a day later when
  both sides gained a commit. Prefer a claim that survives: *every file the original PR touched
  appears in exactly one of the eight* says the same reassuring thing and stays true.
- **State a limitation on what CI covers; that is scope, not a verification section.**
  "No job at this height runs these tests, the workflow arrives in <a later PR>" is a fact a
  reviewer needs, and it is not a test result. It stops someone reading "all checks
  pass" on a PR whose headline change is a test file and assuming those tests ran.
- **`git rebase -i` is unavailable in this harness.** Split or re-stack a branch with
  `git rebase --onto <newbase> <oldbase> <branch>`; plain `git rebase <newbase> <branch>`
  replays the base's own (now amended) commit and conflicts on files both touched. After
  amending any PR in the stack, re-`--onto` every branch above it, and re-run the gate at
  each height — a fix that flows upward can silently undo a later PR's behaviour (a plain
  setter at height 1 wiped height 2's input guard).
- **Before you mark a stack ready or push a rebased stack, run typecheck, lint, the docs check
  (the docs check, if the repo has one) and the tests that read files of another PR at every PR tip, not only
  the top.** A design PR may not link a file that a code PR above it adds (seen once). CI checks each PR alone. A defect that a higher PR removes is green
  at the top and red at the heights between (one export stack: a missing test stub,
  a call that main's new argument broke, and a raw-palette class, each red only mid-stack).
- **Before each PR of a stack opens, re-fetch `origin/main` and rebase onto it.** Check the
  stack's migration ids against `main` at that moment. A long-lived stack hit a migration id
  clash (two PRs both numbered 0032) and a refactor on `main` that turned one PR into a rebuild.
- **The safety net for a split is a diff, not care.** The top of the finished stack must
  diff clean against the pre-split tip, file for file. `git diff <old-tip> -- <dir>`
  returning nothing is the proof that reshuffling commits dropped nothing; anything it
  lists must be a change you can name.
- **Images belong in the description, and only the comment box can upload them.** GitHub
  exposes a file input on the comment form, never on the description editor: upload there
  to mint the `user-attachments` URL, read it out of the textarea, put it in the body with
  `gh pr edit --body-file`, then clear the textarea so no stray comment is posted. The
  URLs are repo-wide, so one upload pass serves every PR in a stack.
- **A stack shared with other sessions has one writer at a time, and the lock only works if
  everyone takes it.** The lock is a file `~/.claude/handovers/<stack>.lock` that holds the session name. Create it before the rewrite and delete it after. Two sessions in one day moved branches in a line another session was
  mid-rebase on. Both were acting reasonably and neither knew the lock existed, because a
  freshly spawned session knows nothing it was not told. Before rewriting: take the lock,
  say which branches you will touch, and message the owners of every branch above yours —
  before the rebase, so they can hold, and after, with the new SHAs.
- **Never `--update-refs` where a branch you do not own shares the commit range.** It moves
  every ref pointing into that range, including another session's working branch — which it
  did, and the branch had to be recovered from its reflog. Rebase each branch explicitly with
  `--onto`, capture the foreign refs first, and assert afterwards that they did not move.
- **Push a stack top-down, newest first.** A base moving under a head has auto-closed PRs as
  MERGED on GitHub. After the pushes, read `state`, `baseRefName` and `isDraft` for every
  PR in the line — the failure is silent and looks like success in the push output.
- **Run `git push` from a worktree of the stack, never from the root checkout.** The
  pre-push hooks run in the directory you push from, with that tree's `node_modules`. From the
  root checkout (`main`, behind the stack), its older formatter rewrote three files there and
  stopped an atomic push of 18 branches. The stack's
  worktree runs the same formatter its gate passed with.
- **Write a force-push as one literal command:** `git -C <worktree path> push
  --force-with-lease=<branch>:<sha> … --atomic origin <branch>:<branch> …`. Only that form matches
  the allow rule in `~/.claude/settings.json`. A `cd … &&`, a `bash -c` or a `$(…)` does not, and
  the auto-mode check denies it. Print the command first with the leases filled in, then run it.
  The deny rules still stop `--force`, `-f` and a push to `main` or `production`.
- **A stack's invariant is end-to-end, and per-push success does not show it.** Nine
  fast-forward pushes, each correct and each reporting success, severed nine of twelve links
  in a stack because every branch whose parent moved no longer contained its parent's tip.
  Check `git merge-base --is-ancestor <parent> <child>` across every adjacent pair; it takes
  seconds and it is the only thing that catches this.
- **Verify someone else's rebase of your commits by patch-id, and read a moved one before
  reacting.** A patch-id that changes usually means their conflict resolution shifted your
  context, not your code: compare the added and removed lines directly — equal counts and
  identical content means nothing of yours changed. Both times this was checked, the
  resolution was clean; without the check the only alternative is trust.
