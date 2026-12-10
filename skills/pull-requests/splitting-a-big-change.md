## Splitting a big change

A change too large for one reviewer sitting — several concerns, or well past the repo's size
budget (for example 800 non-test lines) — is split into a stack of small PRs by default, never dumped
into one or two. Draw the PR boundaries when planning, before the first commit, and build the
branches as the work goes; splitting a finished branch at the end is slower and loses history.

- **The design PR comes first** (see `working-plans-vs-the-design-pr.md`), then the code PRs. **Exception: a repo that does not use design PRs**
  starts its stacks with the first code PR, and the design stays in my scratchpad and review Artifacts.
- **Chain only what builds on something below.** A PR sits above another only when its code
  uses that PR's code; touching the same file is a rebase conflict, not a dependency. Changes
  that do not build on each other are separate PRs or separate stacks off `main`, so each can
  merge on its own and one blocked review does not hold up the rest. Draw the dependency graph
  (who imports what) before drawing the stack, and give each independent line its own stack.
- **One concern per PR**, in dependency order: shared primitives before their users, each area
  or behaviour its own PR. A fix or polish found along the way goes in its own PR, not wherever
  it was noticed.
- **Every PR is green on its own** — lint, types and tests at that height, not only at the top.
- **The top of the stack equals the finished work** file for file; diff it to prove nothing was
  dropped (see `stacked-prs.md`).
- Size alone is not a reason to split one tightly coupled concern; say in its summary why it
  stays whole.
