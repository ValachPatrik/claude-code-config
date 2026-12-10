---
name: regressions
description: "Use when a report says something used to work: 'used to work', 'worked before', 'broke after', 'stopped working'. Find the breaking commit first. Weigh reverting it, with a number, before you design a fix."
---

# Fixing a regression

Read when a report says it used to work. Treat that as the strongest clue in it. Find the commit
that changed the behaviour and evaluate **reverting that commit** before designing anything.

- **Finding the breaking commit is not the same as considering the revert.** The agent found it in the
  first few tool calls and still spent the session building a more correct fix; the user had
  to ask "can't you just revert it". Once asked, the revert was 30 lines against 350 and made
  the reviewer's objection moot by subtraction.
- **A revert restores a state that was known good in production.** The better fix restores a
  state nobody has run. Say what the revert gives up — with a number — and let that be the
  decision, rather than deciding it silently by building the alternative.
- **If the better fix needs facts only one user or environment has, that is the signal.** Ship the revert;
  make the fix its own decision.
- **Re-read the repo's own `CLAUDE.md` before opening the PR.** House rules change. A branch cut
  from a stale local `main` missed a new section added the day
  before, and a reviewer had to tell me what the file already said.
