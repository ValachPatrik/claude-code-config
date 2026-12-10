# Tests and checks

Evidence for the `verifying-work` skill.

## A green suite is not evidence the code ran

Three separate bugs in one session shared this shape: the test passed because
the thing under test was never reached.

- A test double stood in for a database session and had **no `commit()`**. Every
  flush raised `AttributeError`, the tracer swallowed it by design, and the
  tests asserted on rows the double had already collected. Green for as long as
  it had existed; the write path was never exercised once.
- Tests mocked the repository, so a payload that could not serialise was never
  actually inserted. The bug — an errored turn writing zero rows, in the table
  that existed to record errored turns — survived to a production-shaped run.
- A CI checker grepped the repo for a marker name and matched **its own
  source**, so it would have failed on every run.

What to do about it:

- **When a double stands in for something with side effects, assert the side
  effect happened.** That the write was attempted, the handler installed, the
  commit called — not merely that the caller returned.
- **When a fix lands, revert it and watch the new test fail.** A test that
  passes with the fix removed pins nothing. Two tests written that session
  passed happily against code with the whole guarded block deleted.
- **Drive the real interface** where the bug class is "what shape does the
  caller actually hand over". A test built from my assumptions reproduces my
  assumptions.
- **A probe that returns the expected answer for the wrong reason is the
  dangerous case.** One check here read the second checkpoint rather than the
  turn's last one, got the expected answer, and proved nothing. Say so when it
  happens, rather than keeping the convenient result.

## A check that cannot fail is not a check

Three gates in one session reported success while examining nothing.

- `licensecheck --zero` exited 0 in 0.3 s having printed **"No packages"**. It resolves
  the dependency tree through `uv`, which reads PEP 621 `[project].dependencies`;
  the project's `pyproject.toml` declares them under `[tool.poetry.dependencies]` and
  has no `[project]` table at all. So the license-check CI job is green without checking
  anything. Worse: I found the
  missing `uv`, installed it, told a peer it was fixed — and it still said "No
  packages". The claim went out before I re-read the log.
- A CI step written specifically to stop the database suite silently vanishing passed
  while **all 15 of its tests errored at setup**. It asserted on `--collect-only`
  output, so collection succeeding was enough; execution never happened. My own guard,
  blind to the exact failure it existed to catch.
- Two database test files had never executed anywhere, on any machine. the database marker is
  deselected by default and the job that runs them was added four PRs higher in the
  same stack.

What to do about it:

- **Establish that a gate can fail before trusting a pass.** Feed it the fault it
  exists to catch and watch it go red. Until then a pass carries no information.
- **A pass whose runtime or output volume is implausible is a finding, not a pass.**
  0.3 s and twelve lines for a whole dependency-tree scan was the tell, twice.
- **When rewriting an assertion until it goes green, inject the fault.** An
  address-shaped regex replaced two hardcoded domains in a privacy test; injecting
  `probe@example.com` into the payload gave 1 failed, removing it gave 53 passed. A
  privacy assertion rewritten to pass, with no check that it can still fail, is worse
  than the broken one it replaced — the broken one at least failed loudly.
- **Distinguish "green" from "ran" when reporting.** Render a vacuous pass as `void`,
  never `ok`, and derive the vacuity from the log so the label corrects itself the day
  the tooling starts working.

## A loop that only checks itself cannot fail

A test can survive because its author wrote the test, wrote the docstring
telling a caller how to run it, and made those two agree with **each other** rather than
with the workflow that would really invoke it. Every run fed it the one URL form that
works. Nothing in that loop could fail.

I had the same shape and got lucky: my test setup normalises a plain database URL to
the driver-specific form for one library while keeping the bare form for the raw client,
which rejects the driver in the scheme. It is correct because I happened to try both, not
because anything verifies it.

**When the test, the fixture and the instructions all come from me, none of them is
evidence.** Drive it with a value chosen by something else — the real caller, the
workflow file, another person — or the loop just confirms itself. Both bugs here were
found by a third party feeding each author a value they had not chosen.

Further rules, each with its evidence:

- **"The tests pass" means the suites you ran, and deselected markers are not among them.** A
  green test run says nothing about a deselected marker; CI ran them and failed on a change of mine
  while I was reporting success. Before claiming a suite is green, list what the default
  selection excludes and run that too.
- **A bar I set becomes the design.** Asked for "no exact repeat within 2000 indices", an
  implementer met it by embedding a 2000-entry generated table — 2012 lines in a source file,
  precisely satisfying the number and serving the goal only incidentally. Measuring the
  prefixes showed the first 128 entries were as well separated as all 2000, so ~1900 lines
  bought nothing visible. The bar deserves the same scrutiny as the code: ask what would
  satisfy it cheaply and whether that thing is what you wanted. The same session set a
  "60 distinct values" bar that passed on a palette which had already collapsed
  perceptually — string inequality was not the property that mattered.
- **A fixture is not the system.** A control shipped with a green suite and never appeared in
  the running app: the test fixtures carried a field (`x_type`) that the real backend
  response does not send, so the filter that decided whether to render matched nothing, for
  every input, always. Where a check depends on what another component really sends, read one
  real response before believing the suite. Corollary: a component test proves the component,
  never the integration.

## When code moves a name that tests patch, move the patches

Evidence: three times a refactor moved a lookup function into a new module, and a test written
in parallel still patched the old module. The text merge or cherry-pick was clean, and the
database tests failed only in the CI check. Grep `setattr(<old module>, "<name>"` across the tests
of the branch and of every branch that merges into it.
