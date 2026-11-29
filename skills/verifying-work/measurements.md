# Measurements

Evidence for the `verifying-work` skill.

## A quantity that cannot be computed must not render as a number

Two features in the same session shipped a confident `0` that meant "not
measured":

- a telemetry table writing **zero rows** for exactly the runs it existed to
  capture, because the failure path lost its own record;
- a dashboard tile computing a rate from an input that was never passed, so
  "no data gaps found" and "never looked" rendered identically.

Both read as a real measurement, and neither test suite was shaped to catch it.

Make the absent case structurally unrepresentable: `Optional` rather than a
defaulted `0`, an explicit `—` rather than a zero, and a **count of what could
not be computed** beside what could. If a workbook or panel silently omits rows,
say how many.

The categorical case is the same bug and reads even more convincingly. A
diagnostic panel I wrote classified every failing request as **"inside the
allowed range"** — because the test was `!range || overlaps(range)`, and
after a revert removed the ranges there were none to check, so the absent input
fell into the reassuring branch. A reviewer spotted it in the output. **An
absent input is its own verdict, never folded into either real one.**

## Measure server-side; wall clock on this machine is not a number

A report build measured **3.7 s and 18 s** on identical code and data, hours
apart. The machine was at load average 29 with unrelated processes pinning
cores. The SQL was 51 ms either way. The 3.7 s had already been reported as if
it were a property of the code.

- Quote `EXPLAIN (ANALYZE, BUFFERS)` execution time and **block counts** —
  server-side, and immune to what else is running. Block counts also say *why*:
  3,007 against 82,229 is the detoasting an index skips, which a wall clock on a
  warm cache understates.
- Treat any wall clock from a dev machine as indicative and **say so** when
  reporting it.
- **Before attributing a slowdown to a change, measure the base commit in a
  separate worktree** (the stash is shared with every worktree and session). Doing that here showed 17.7 s without the change and 17.1 s
  with — the environment, not the code.

Further rules, each with its evidence:

- **A replica of the logic you are about to build is a hypothesis, not a measurement.** I sized a
  feature with a standalone script and put its counts in the plan as the regression target; the
  shipped code disagreed, probing one index twice where the replica probed once, which moved a
  whole signal's count to zero. Reconcile a replica against the real implementation's own output
  before quoting it, and say which one produced a number.
