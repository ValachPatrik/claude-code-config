# Data, keys and ids

Evidence for the `verifying-work` skill.

Further rules, each with its evidence:

- **Check the motivating example against the real data before building for it.** I carried one
  attribute as the case a whole feature existed for, explained it a dozen times across a long
  session, and only queried it at the end — where my own threshold turned out to exclude it, and
  a case-sensitive query then had me reporting the column did not exist at all. Query identifiers
  case-insensitively before concluding absence. The headline case is also the acceptance test:
  run it on day one.
- **A source swap that changes nothing is not a change.** Asked to read the same data from a
  different table, view or file, test equality before writing code — three tables
  returned identical rows, so "load it from those two instead" was a no-op.
- **A derived id keyed on POSITION makes an insert a data migration.** Adding an entry in the
  middle of an ordered source list renumbered every slug after it, changed 56 generated ids, and
  would have orphaned every row referencing them. Append instead, and diff the generated id set
  against `HEAD` before committing — the change to watch is a REMOVED id, not an added one.
- **Enumerate a key's consumers by grepping its values, not by reasoning from the design.** A
  spec I wrote named three consumers of an id set; the test suite found six, including a
  hand-drawn diagram and a doc parsed at build time. Grep the actual values before estimating any
  change that alters a shared key's domain.
