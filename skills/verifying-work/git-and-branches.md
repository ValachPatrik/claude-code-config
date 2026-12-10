# Git, rebase and branches

Evidence for the `verifying-work` skill.

## Re-fetch before asserting anything about a branch tip

Both sides of a two-session handoff asserted what a branch contained from a ref
fetched hours earlier, *after* the other side had said it pushed. One of those
assertions was a public claim that a split had lost work; it had not.

**Content and ancestry are independent questions.** A branch rebuilt from `main`
by checking files out can have a tree byte-identical to the branch it was copied
from and share none of its history:

    git diff --quiet <original> <rebuilt>            # identical trees
    git merge-base --is-ancestor <original> <rebuilt> # false

Only ancestry governs the merge base, so only ancestry governs whether a
downstream retarget produces a reviewable diff. A bare `gh pr edit --base` in
that state would have shown every commit of the upstream work inside someone
else's PR.

- Check `git merge-base --is-ancestor` **before** telling anyone to retarget.
  The instruction is usually `git rebase --onto <new> <old>` first, then
  retarget.
- Warn downstream branches **before** rewriting history, not after.
- When a peer corrects a claim, verify rather than defer. In this instance one
  correction was wrong (stale ref) and one was right (ancestry) — both mattered,
  and conceding the wrong one would have left a false statement standing in a
  review.

Further rules, each with its evidence:

- **After a rebase, a SHA-set comparison proves nothing about lost work.** Every SHA is
  rewritten, so `git log new..old` lists the whole branch and reads as catastrophe. Compare
  content: `git log --no-merges -p <base>..<tip> | git patch-id --stable`, and diff the id sets.
  An amended commit shows as exactly one dropped id — confirm it is the one you amended by name.
- **A chain is only sound end-to-end.** Nine fast-forward pushes to a stack, each individually
  correct and each reporting success, left nine of twelve links severed, because a branch
  whose parent moved no longer contained its parent's tip. Per-step success says nothing about
  the whole; check every adjacent link explicitly.
