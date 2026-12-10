## Working plans vs. the design PR

Two different documents. Do not confuse them.

**Working plans** — the specs, plans, briefs and ledgers I write to drive my own work — live in
the scratchpad and are never committed: not to `docs/plans/`, not "next to the module's docs",
not riding along in a code PR. A plan inside a code PR also raises the PR size label and asks the
code's reviewers to sign off a design for work not yet built.

**The design PR** is the reviewer's map of a big change. Every stack starts with one (except in
a repo that does not use design PRs), and so does
a single change big or complex enough to need explaining before its code is read — the size or
complexity is the justification. It is its own PR at the base: one file under the repo's plans
directory, no code, no config, no tests, with the code PRs built on it. It describes the finished
shape, never the order the work was done in, and carries:

- **The state as is** — how it works today, and what is wrong with it, shown: screenshots or
  GIFs of today's behaviour, and the numbers that make the problem concrete.
- **The design** — the core argument (e.g. what each signal measures and what it is blind to),
  and the rules the code follows.
- **Diagrams** — mermaid for the pipeline, the state machine, the sequence or the decision tree;
  whatever the reader would otherwise reconstruct from the code.
- **Pictures of the result** where it is visible, captioned with what each shows.
- **The stack** — which code PR builds which part, by title (the stack widget owns order and
  numbers), and what is deliberately not in it.

Images are uploaded through a PR's comment box (see `stacked-prs.md`) and referenced by their
`user-attachments` URL; never commit GIFs or screenshots. Its description says it changes no
behaviour and why this change needs a design review first; if I cannot say why, it is a working
plan and stays in the scratchpad.
