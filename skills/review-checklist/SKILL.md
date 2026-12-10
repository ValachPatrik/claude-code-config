---
name: review-checklist
description: "Use for any review of a diff or PR, your own or another person's: `/code-review`, `/security-review`, `/orch-review`, 'look over this diff'. Run `/orch-review` for another person's PR. Apply the forty-point checklist on top; report findings, never block the merge."
---

# Deep code reviews — extra checklist

These checks apply in addition to the review skill.

For any review-style task (`/code-review`, `/security-review`, etc.), check the diff against
this list in addition to whatever the review skill covers. Apply it autonomously and report
findings — never as a gate that blocks merge or waits on human sign-off.

To see a local branch, run `~/.claude/skills/git-hygiene/git_context.sh -C <repo> [--diff]` once. It
gives the status, the commits since `origin/main` and the diff stats in one call. Do not run
`git status`, `git log` and `git diff` as separate calls.

1. **Requirement fidelity** — implements the actual ask, not a plausible reinterpretation.
2. **Real APIs only** — every imported module/function/SDK method exists in the versions this
   repo pins (check lockfiles, don't assume from training data).
3. **Dependency provenance** — new packages are the canonical registry name (watch for
   typosquats), reasonably maintained and licensed.
4. **No hardcoded secrets** — in code, tests, logs, or fixtures.
5. **Input/output handling** — external input validated at the boundary; output escaped or
   parameterized across every trust line.
6. **AuthN/AuthZ** — new endpoints follow the module's existing auth pattern.
7. **Error handling & observability** — failures handled deliberately, logged with context, no
   leaked internals.
8. **Failure-path tests** — malformed input, empty states, permission failures, network errors.
9. **No weakened quality gates** — no skipped tests, loosened lint, or silenced security checks
   to get green.
10. **Architectural fit** — respects existing module boundaries, naming, and data flow; no
    parallel pattern where one already fits.
11. **Claims match the system** — every command, route, table or capability that a doc, tool
    description, instruction file or comment names exists and behaves as stated.
12. **No row fan-out** — a join that only tests a condition keeps each source row once: `EXISTS`
    unless the output reads the joined row. A join that an output reads repeats each source row
    once per match, so every count, sum or avg of a source value counts the row once per group.
    Test it with a source row that has two matches, a filter on the matched side, and a property
    join.
13. **An exemption stays on its item** — a flag or exemption meant for one item (one filter, one
    customer, one caller) applies only to that item. Test it with a second item beside it. The
    reverse also holds: a behaviour that every caller needs (a failure state, an error label) is
    the default, not an opt-in flag that only the first caller sets. Test it with a caller
    that sets no flag.
14. **A fallback rejects the wrong type** — each `or` fallback and each truthiness check on
    input data has a test with a value of the wrong type (a number or NaN where text is meant,
    a blank string).
15. **A matcher accepts every value its producers emit** — for each matcher, lookup or
    validator in the diff, list every producer of its input (every id a client reports, the
    property keys of every locale) and test one value of each shape.
16. **A fallback reports the failure it hides** — when a failed call to an external service
    falls back to a point, an empty result or a default, the code logs it at ERROR, once per
    request. A WARNING is not enough. "Nothing found" is a real answer and stays quiet.
17. **Each stored form of one entity has its own key** — when one entity can be stored in
    more than one form (a full record and a fallback summary), each form gets its own key. A
    database test stores both forms through the real code path and reads the first back.
18. **Both orders win once** — when two producers can put the same item into a store (two
    cards, a fetch and a user action, a replay and a live turn), test each order: one test
    where the other producer arrives first. Read the state after both have run.
19. **An optional step keeps the main result** — when a step only adds to a result that
    already succeeded (a title, a link, a label, a badge), its failure leaves that
    result intact. Test it with one malformed item from the step, next to a good one.
20. **A named hit beats the relevance score** — when code filters or ranks an upstream service's
    results by its relevance score, a hit that the request names (a product name, an id, a
    number) wins over the score. This holds for every input type that goes through the same
    filter, not only the one in the bug report. Test it with one named hit that has a lower score.
21. **A figure for a period reads the history it needs** — when a figure for a selected period
    depends on what came before it (first-seen, a position in a conversation, a trailing mean, a
    repeat check), it reads that history, not only the period. Test it with a one-week period
    whose authors and conversations started before it.
22. **A refresh keeps the data on screen** — a refetch of data already on screen keeps it there
    while it loads (`placeholderData`, keep the previous value). Test that the old figures still
    show during a refresh.
23. **Null renders as no data** — for every figure that can be null, render a payload where it is
    null: no number, no trend and no detail line derived from it. A count of 0 shows only where 0
    is a true count.
24. **Text fits its box** — text in a box of fixed width or height, or inside a container that clips
    or scrolls (a field placeholder, a panel line, a popover in a fixed-height tile, a chart label in
    a narrow bar) gets a test with the longest real value, including an id with no spaces. Look at it
    in the branch build too, and treat a reported clip as a bug, not as design.
25. **A streamed component names where it renders after the stream** — a change to a component
    that streams in names the surface it renders on after the stream ends (a collapsed row, a
    summary card, a history list), and has a test at that level with streaming off.
26. **A value gets a test in the wrong unit or frame** — a field that holds a value in one unit
    gets a test with a value from another (seconds in a field of milliseconds, a
    local time in a UTC field). The test expects a conversion or a refusal.
27. **A behaviour someone asked for stays** — before a fix, a finding or a stress verdict calls a
    behaviour wrong, find who asked for it (the issue, the merged PR, the design page) and quote it.
    A behaviour from a user request or an approved design stays unless the user says otherwise.
28. **An async handler blocks nothing** — in an async handler, every database, network or file
    call is non-blocking or runs off the event loop. A test shows that the blocking work runs off
    the event loop thread.
29. **A stated rule has a test that fails when it changes** — a rule that the code or docs state (a
    precedence, a limit, a number copied into user-facing text) gets a test that fails when the
    rule changes. A number in a text that comes from a constant is tested against that constant.
30. **An async answer carries what it was asked for** — a live query, fetch or computed value
    that a render or a write uses carries its key (the hit, the block, the day, the thread). A test
    changes the key before the answer arrives and shows that nothing is drawn or written.
31. **A style fix is proved by the computed value** — a class in the DOM is not the style the
    browser uses: a CSS plugin, a reset or an `!important` rule can win. A fix of colour, stacking,
    size or focus look is done only when `getComputedStyle` in the branch build shows the new value.
32. **A test deadline has margin on a busy machine** — a timeout, poll budget or
    `statement_timeout` is at least 3× the idle time of the code and below the time of the defect
    it guards. The test or the commit states both numbers.
33. **An empty result says so to its reader** — a tool result, popup or view with nothing to show
    names the empty case (the agent or the user reads "0 results", "nothing here"), never a bare
    success. A test sets the empty case and checks that text.
34. **A key stays the same for the item it names** — state keyed by an id from another system
    (a window number, a pid, a tab index) has a test where that system changes the id during
    normal use. After a fix of one such key, grep every other use of the same id.
35. **Every writer of async state checks that it is still current** — a reply applied to shared
    state compares a generation taken when its request started. Grep every writer of that state,
    not only the one that failed, and test a reply that arrives after a newer action.
36. **A test writes only to state it owns** — a test that writes to a database, a schema or a
    state directory uses its own (a private schema, a temp dir set at the top of the script).
    Check every run in the test, also the ones that do not test the write.
37. **Text stays inside its box** — a line of text or fixed-size items in a box of fixed width
    (a panel column, a text box) wraps or cuts with an ellipsis. Measure it with the longest
    real data (most tags, longest name), not with the sample on screen.
38. **A number or a time stored as text is compared as a value** — an order, a min/max or a
    `<` on a numeric string or an ISO time parses or casts it first. Test two values whose text
    order is wrong: '899' and '1580', or `…T09:20:12.000Z` and `…T09:20Z`.
39. **Every reader of a value uses the frame it was made in** — a value in one frame (a time
    zone, a unit, a currency) is converted before another frame reads it. When a change
    moves a value to another frame, grep every reader: the reply text, the stored fields, the
    metadata, the UI. Test a value where the frames differ most.
40. **A refusal holds at every entry point** — when a change adds or widens a refusal (a switch
    off, a beta, a role), list every path that can do the refused action: each button and menu,
    each tool list (also an author's own list), each route and each live field. Grep the action's
    name and its tool name. Each path refuses, and one test per path fails without the refusal.
41. **A refusal comes before the side effect** — when a call sends a request or stores a row
    (a step, a log, a file), every check that needs no I/O runs before it. A refusal that guards
    a secret or a limit must leave nothing stored. A test asserts that no row or request exists.

## Reviewing someone else's diff or PR — `/orch-review` owns it

superpowers' `requesting-`/`receiving-code-review` cover your own work going out and feedback coming
back. Reviewing another person's diff is a different job. If nobody owns it, you default to the built-in `/code-review`. Default to **`/orch-review [pr]`**: one reviewer per
dimension in parallel, deduped on the evidence snippet, every CRITICAL/HIGH adversarially attacked,
and fail-closed — `incomplete`/`failedDimensions` instead of an APPROVE it did not earn. That is
the `verifying-work` skill enforced by the harness instead of by hand.

- **It has one language slot.** It picks a single reviewer from the *dominant* file extension and
  skips the language dimension entirely on a mixed diff. A normal full-stack PR mixes two languages,
  so run it once per side, or dispatch the `*-reviewer` agents alongside — one
  pass over a mixed diff reviews neither language properly.
- This note applies on top, whichever ran. Findings go out through `ReportFindings` **from the
  main session**: a forked review may not have the tool and will hand back prose, consolidating
  is your job, and nothing is cut to fit a severity cap.
