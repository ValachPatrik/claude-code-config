---
name: verifying-work
description: "Use before writing or changing tests, quoting a measurement or result, rebasing or moving branches, reproducing CI, adding a key, id or file, deleting by glob, shipping a matcher or visible UI change, publishing an Artifact with controls, driving a browser to check, showing a value that may hold a secret, or trusting a background-task notification. A green suite is not proof the code ran; revert the fix and watch the test fail."
---

# Verifying work

Each rule cost real time to learn. The evidence is kept in the reference files, because the rule alone reads as a platitude and the evidence does not. This file is the index. Find the group that matches the task, then read that one reference file.

## Tests and checks

Evidence: `tests-and-checks.md`

- **A green suite is not evidence the code ran** — assert the side effect; revert the fix and watch the new test fail.
- **A check that cannot fail is not a check** — feed the gate its fault; render a vacuous pass as `void`.
- **A DOM test that asserts a class name or an absent element can pass for the wrong reason** — break the component once (drop the class, render the element, move it) and watch the test fail before you commit it.
- **A pass with skipped tests is not a pass until you read why they skipped** — a test that skips without its database or service looks green. Where CI has a guard for that (a script that fails when the database tests did not run), copy it.
- **A loop that only checks itself cannot fail** — drive it with a value chosen by something else.
- **"The tests pass" means the suites you ran, and deselected markers are not among them.** — list what the default selection excludes and run it.
- **A bar I set becomes the design.** — ask whether what passed serves the goal, or only the number.
- **A fixture is not the system.** — read one real response before believing the suite.
- **A brief or fake that names a library argument checks it against the installed version first** (`inspect.signature` in the project venv), and the fake rejects unknown kwargs. A fake that took any kwarg hid a missing `stopping_criteria` argument of a model library.
- **When code moves a name that tests patch** (`monkeypatch.setattr(module, "name")`, `mock(path)`), grep every test that patches the old place, also the tests of branches built in parallel, and move them in the same commit. The text merge is clean and only the run fails.

## Measurements

Evidence: `measurements.md`

- **Measure server-side; wall clock on this machine is not a number** — use the database's own query-plan timing; measure the base commit in a separate worktree.
- **A quantity that cannot be computed must not render as a number** — absent is not zero; absent is its own verdict.
- **A replica of the logic you are about to build is a hypothesis, not a measurement.** — say which one produced a number.
- **Judge a rule, hook or config change by what sessions did after its trigger, not by how often the trigger occurs** — for a handover rule, count handovers after the crossing. Use only the window after the rule and its tooling stopped changing.
- **A gate measures the quantity its rule names, not a stand-in** — quote the rule's words ("3 GB available"), name the code value that equals them, and test one real reading where the stand-in and the quantity differ (summed RSS, reservations, `memory_pressure` free %).

## CI and builds

Evidence: `ci-and-builds.md`

- **Reproducing CI locally reproduces its blind spots too** — honour `paths:` filters, check the workflow file exists, clean generated files, record the sha.
- **A local rebuild is not a CI build.** — `rm -rf .next` first.
- **A test that fails only in the cloud or under launchd: run it again locally with the runner's state** — an empty cache dir (`HOME`, `XDG_CACHE_HOME`) and the runner's interpreter (`/usr/bin/python3` for launchd). A laptop cache hid a network request; a newer local Python hid a 3.9 syntax error.
- **Before a test or code depends on the platform, name how the laptop differs from where it runs** — the macOS disk ignores case and Linux does not; the deployed ingress cuts a silent request after 240 s and a laptop has no ingress. A path-case test passed only on the laptop; every run over 240 s failed only on the deployed instance.
- **Confirm the edit landed before comparing before and after.** — check `git diff --stat` is non-empty.
- **Stale build output is not my failure.** — clear generated artefacts before believing an error.
- **A failure is "not the branch" only after the same check on the base fails too.** — read a check of the base or its nightly CI run; a local pass proves only "not here".

## Git, rebase and branches

Evidence: `git-and-branches.md`

- **Re-fetch before asserting anything about a branch tip** — only ancestry governs a merge base; warn downstream branches before rewriting.
- **Fetch the base before each review package and before each push** — a long task finds a moved `main` or `dev` there, not at the adversary or the release build.
- **After a rebase, a SHA-set comparison proves nothing about lost work.** — compare patch-ids.
- **A chain is only sound end-to-end.** — check every adjacent link.

## Data, keys and ids

Evidence: `data-keys-and-ids.md`

- **Check the motivating example against the real data before building for it.** — run it on day one; query case-insensitively.
- **A source swap that changes nothing is not a change.** — test equality first.
- **A derived id keyed on POSITION makes an insert a data migration.** — append; diff the id set.
- **Enumerate a key's consumers by grepping its values, not by reasoning from the design.**

## Browser and UI

Evidence: `browser-and-ui.md`

- **Ground truth beats tracing an async library's source** — instrument the draw call.
- **A measurement taken through a background tab reads zero** — force the render; "0 of everything" means "did it run?".
- **A green suite says nothing about what the UI renders** — open the running app; measure with `getComputedStyle`.
- **A new overlay, wrapper or interaction has readers you did not write.** — list every consumer of that structure (CSS selectors, hover and click hooks) and check each one.
- **Click every control before you show a UI change or publish an Artifact with controls** — compare the layout before and after each click, and say what you clicked. Never click a control that sends, deletes, submits, publishes, pays or writes shared or production data; read its handler or point it at a stub instead, and name it as not clicked.

## Shell commands and absence

Evidence: `shell-and-absence.md`

- **A reusable workflow has no runs of its own** — an empty query needs a second mechanism before it becomes a claim.
- **A harness "exited" status can mean the wrapper died, not the work.** — kill by PID; confirm with `ps`.
- **Never silence a build step whose output you are about to read.**
- **One error message, three causes.** — run the underlying command by hand.
- **No output is not a negative result; read the exit code and stderr before concluding absence.** — one path per command.
- **Before a destructive glob, list what it matches; before a matcher or a fast-path condition ships, write the test for an input that passes it but must not.** — a pattern for ".jpg" that also accepts ".jpg.bak", a path check that accepts a sibling folder with the same prefix.
- **Redact when a secret-bearing value must be shown.** — for a connection string, print scheme, host, port and database only. Treat every field as a secret unless it is clearly a name or id: `password`, `token`, `key`, `secret`, `sas`, `conn`, `dsn`, a URL with `user:pass@`.
- **A tool that pulls secrets prints them, often on stderr.** — never pipe a fetch, sync or pull command through `head`, `tail` or `cat` to check it; redirect both streams and read the exit code. A secret-vault pull command is the known case.
- **A search by content can find the searcher.** — exclude the searcher itself: the current session from a transcript grep, the identity pair from a self-join.

## Reports and claims

Evidence: `reports-and-claims.md`

- **Check what a system does before you write it into durable text.** — check `--help`, the code or a real run.
- **A background-task notification is not a source.** — re-read the output or query the API.
- **A summary of a document is not the document.** — check that the check can see the thing.

Read only the reference file for the group that matches the task.
