# Mistakes log classes

Class table and Folded list. `SKILL.md` holds the procedure.

## Classes

| Class | Meaning |
|---|---|
| `silent-deletion` | A removal that had no stated reason |
| `vacuous-check` | A test or check that cannot fail |
| `unverified-claim` | Work called done, or a number quoted, without evidence |
| `mutate-before-filter` | An object changed in place while it is still in the list that a later filter or lookup reads |
| `missing-counterpart` | One side of a paired change is missing (frontend and backend, two schemas, docs) |
| `stale-state` | Old build output, branch tip, bytecode or worktree read as current |
| `absent-as-zero` | A value that is missing shown as 0 or as a default |
| `wrong-scope` | Code is too specific to one user, or too general for one caller |
| `swallowed-error` | A failure that nothing reports |
| `shared-identity` | One constant key shared by many users or rows |
| `environment-mismatch` | Staging and production, Node version, port, or config layout |
| `wrong-target` | A generated file, the wrong branch or the root checkout was changed |
| `secret-exposure` | A secret reached output, argv or git |
| `misplaced-rule` | An instruction placed where it never loads at the moment it is needed |
| `claimed-capability` | A config claims an operation that the upstream service refuses |
| `overbroad-match` | A pattern or rule accepts input it should reject |
| `narrow-match` | A pattern or rule rejects input it should accept (another language, another case) |
| `fixture-not-real-data` | A fixture or a stub differs from the real data or the real store (case, encoding, JSON null), so the test passes and production fails |
| `overbroad-failure` | One failing item marks far more work as failed than depends on it |
| `implicit-coupling` | Code breaks a structural assumption that other code (often CSS) relies on |
| `hidden-semantics` | Markup overrides an element's native role or state, so assistive technology loses it |
| `skipped-process` | A process skill that a rule requires (TDD, subagent-driven development) was not loaded |
| `async-ordering` | An async answer applied without checking that it still belongs to the current state (thread, queue order, newer request) |
| `layout-vs-mockup` | Shipped UI layout differs from the approved mockup (sizing, spacing, alignment) |
| `refresh-blanks-ui` | A refetch of data already on screen resets it to a loading state, so the view flashes empty |
| `clipped-text` | UI text that its container cuts off (a long placeholder, a fixed-width label), so the reader never sees it |
| `focus-scroll` | A programmatic focus without `preventScroll` scrolls a container the user is reading |
| `restack-drop` | Moving a commit within a stack removes a line that a higher commit still needs, with clean patch-ids |
| `lost-marker` | A title marker (such as a CI skip tag) that the squash commit did not carry |
| `presence-not-change` | A side effect keyed on a field's presence in a payload instead of on a real change of its value |
| `cwd-relative-path` | A relative path passed to a child process that runs in another working directory |
| `row-fan-out` | A join repeats a row per match, so a count or sum that means one row per entity counts it several times |
| `self-match` | A relation of a set with itself pairs each member with itself, so every item matches its own entry |
| `relevance-over-request` | A ranking score trusted over what the request names, so the exact match is dropped or ranked last |
| `unscoped-search` | A search runs over a wider set than the feature needs, so results from outside its scope rank first |
| `ignored-decision` | A reviewer's or agent's suggestion was adopted that overrides a decision the user already made |
| `overloaded-term` | One word used for two meanings in durable text (a product feature and a library feature), so the reader cannot tell which is meant |
| `answer-leak` | Curated text that a program reads (a note, a prompt, a fixture) holds the expected result of a test, so the test passes without the method |
| `outer-join-widening` | An outer join keeps unmatched rows, and an aggregate that means the matched rows reads them too |
| `overclaiming-copy` | UI or tool text states a fact broader than the condition the code checks (a role or case the check never reads) |
| `redundant-display` | A UI shows the same content twice (a lifted summary above a body that already says it), so the reader sees a repeat |
| `proxy-metric` | A gate measures a stand-in for the quantity it guards (summed RSS, `memory_pressure` free %), so it admits or blocks on the wrong number |
| `proxy-source` | A list read from a derived view (a rendered overlay) instead of the source of truth (the stored results), so items the view omits are missing |
| `text-ranked-number` | A number or a time stored as text is ordered or compared as text, so '899' ranks above '1580' |
| `copied-precedent-defect` | A change copies a precedent in the repo that has the same defect, so the copy spreads it to a new caller |
| `unsafe-default` | An optional argument defaults to its most destructive value, so a caller that omits it gets that behaviour |
| `thread-unsafe-call` | A library that is not thread-safe is called from several threads without a lock |
| `untrusted-text-to-prompt` | Text from a file, a stranger or a data source reaches a prompt uncapped and unfenced, next to an instruction to act |
| `partial-gate` | A refusal is enforced at some entry points of a feature but not at all of them (a route, a heartbeat field, a client that ignores the refusal) |
| `skeleton-drift` | A loading skeleton has another layout than the view it stands in for, so the view jumps when it loads |
| `overflowing-text` | Text is drawn past the edge of its box instead of wrapping or being cut inside it |
| `requirement-regression` | A later fix (often from a review) undoes a behaviour the user asked for explicitly earlier |
| `ineffective-style` | A style that another layer overrides (a CSS plugin, a reset, a later rule), so it has no effect in the browser |
| `destructive-rollback` | An error path that undoes a refused write by deleting stored data the write never created |
| `duplicate-test-basename` | A new pytest file shares its basename with another test file in a folder without `__init__.py`, so a whole run stops at collection |
| `unrun-reached-test` | A change is checked only on the tests the author picked, not on every test that it reaches, so a sibling test breaks after the push |
| `leaked-global-state` | A module-level registry or cache that one test fills stays filled for the next test, so a whole run fails where a single file passes |
| `premature-close` | A session says it can be closed while its own subagents or background work still run, so closing it kills them |
| `ancestor-scroll` | A bare `focus()` or `scrollIntoView` scrolls an `overflow: hidden` ancestor that no user can scroll back |
| `check-then-act` | A read decides whether to write, and a second request reads before the first one writes, so both write |
| `shared-test-state` | A test creates, empties or drops objects in a database or schema that other test runs share |
| `shared-test-read` | A test reads a whole database or table that other test runs share, so their leftovers change its result |
| `blocking-in-async` | A blocking database or network call inside an `async def` route or dependency, so the event loop stops for every request |
| `unit-mismatch` | A value in one unit is used in another without a conversion, so the result is off by a factor |
| `misaligned-columns` | Rows of one list put the same control (handle, icon, label) at different x, so the columns do not line up |
| `new-required-field` | Code starts to require a field that older stored records do not have, so it fails on every record written before the change |
| `dropped-label` | A renderer drops a whole item by a size rule, so the screen shows less than the data holds |
| `unmarked-transform` | A display trims, clamps or rescales data (a cut-off, a cap) and shows the result as if it were the whole data |
| `late-refusal` | A check that needs no I/O runs after side effects (requests sent, rows written), so a refusal comes only after the work it should have stopped |
| `dropped-approved-part` | A part of the option the user approved is left out of the build and reported as my own decision |
| `per-call-limit` | A concurrency or rate limit applied per call while the resource it protects is shared by all calls, so N calls send N times the limit |
| `unreachable-change` | A change in a code path the running app never takes (a prop that a wrapper ignores), so its unit test passes and the user sees nothing |
| `split-order` | Two queries that must split one order (pages, batches) sort ties by different keys, so they share or skip rows |
| `window-only-history` | A figure for a selected window that needs history before the window (first-seen, a trailing mean) reads only the window |
| `untested-rule` | A rule that the code and its docs state (a precedence, a fallback) has no test that fails when the rule changes |
| `unbounded-output` | A value from data goes into a tool result with no length cap and no line folding, so it fills the context or fakes a line of the result |
| `lossy-rounding` | A figure is rounded below the precision a reader needs to compare items, so a ranking shows a tie that is not there |
| `detached-qualifier` | A qualifier is moved away from the items it applies to (one note at the end), so the reader applies it to every item |
| `per-item-alert` | An error is logged at alert level once per item, so one call with many failed items sends many alerts |
| `partial-replace` | A write sends only the part of a record it changed where the store replaces the whole record, so the keys other writers own are lost |
| `contradictory-instruction` | Two sentences of one prompt or note tell the agent to do different things, so the agent follows either one |
| `role-without-keys` | An element gets an interactive role (button) but not the keys that role promises (Enter, Space), so a keyboard user cannot use it |
| `ink-bounds` | A text's box comes from its glyph ink, not its line (ascent to descent), so a dash or a dot gets a box too small for its text |
| `dropped-context` | A handover, brief or note leaves out context that a queued job needs (the user's intent, research), so the next session cannot do the job right |
| `uneven-rows` | One item of a list wraps its content, so its row is taller than the others that the design calls alike |
| `inactive-hint` | A hint or description stays visible for a state that is not active (an Auto hint while Auto is off) |
| `stale-update` | A state update built from the value this render read overwrites an update queued earlier in the same render or batch |
| `swap-before-proof` | A running service is stopped before its replacement is shown to start, so the service is down while the start is fixed |
| `live-auto-open` | A panel opens itself from live state (a selected tab, a count), so each change of that state opens it again without a click |
| `silent-empty-result` | A result with nothing to show neither shows a message nor clears the old content, so the view ends empty or stale |
| `eval-against-instruction` | A test expectation asks for behaviour that the code's own spec forbids, so a correct result fails |
| `unexplained-shorthand` | A PR description or report uses an internal id or number (a case number, an issue key, an internal id) with no context, so the reviewer cannot follow it |
| `locked-reuse` | A value under a reuse lock (a quote, an id) used again inside its lock window |
| `untypechecked-test` | A test or source file that the test runner passes but the type checker rejects, because the runner strips the types |
| `positional-read` | Code reads a collection by position where its source gives no fixed order (a database relationship), so it takes the wrong item |
| `load-sensitive-deadline` | A test deadline fits an idle machine, so the test fails when the machine is busy |
| `cursor-past-skip` | An incremental cursor moves past a row the reader skipped, so that row is never read again |
| `untested-height` | A stack is checked only at its top, so a defect that a higher PR removes stays red in the PRs between |
| `shifted-clock` | A test moves the clock of a live, signed-in app, so token expiry and write timestamps move with it |
| `dependent-call-in-parallel` | A tool call that needs another call's result is sent in the same message, so it runs even when that call fails |
| `unrequested-change` | A change that no request asked for is built, or taken to a PR, on a yes to a job name instead of to the behaviour |
| `embellished-decision` | A user decision is written into durable text (an issue, a brief) with a clause the user did not say, presented as the owner decision |
| `typed-command` | A command typed into a terminal as keystrokes, so keys the user presses at the same moment mix into it |
| `ambiguous-reply` | A short reply with two readings ("no B") taken in one reading without a check, so the work follows the option the user rejected |
| `partial-lint` | A local check runs only part of what the CI check runs (eslint on files, not the lint script), so it passes and CI fails |
| `unstable-key` | A key that its source changes during normal use (a window number that changes on a tab switch), so state keyed by it is lost or applied to the wrong item |
| `empty-handover` | A handover file and pane opened when no task is open, queued or split off, so a new session starts only to wait |
| `immediate-assert` | A test checks the DOM at once after an async action (a click) instead of waiting for it, so it fails when the render lands later |
| `tree-under-run` | A branch switch or edit in a tree while a background process (tests, a server) reads it, so the run mixes two trees |
| `overbroad-target` | An action on one named item also changes its siblings (other copies of a file, other rows of a group) |
| `volatile-backup` | A backup the user may need is kept in a place a restart or cleanup clears (a scratchpad, `/tmp`), so the restore finds nothing |
| `unchecked-input-target` | Synthetic mouse or key input sent to a screen point or the front window without a check of which window is on top there, so it reaches the user's own window |
| `fork-unsafe-child` | Python code runs between fork and exec in a threaded process (`preexec_fn`), so the child tears down other threads' state and can crash |
| `push-before-check` | A merged or rebased branch is pushed before its checks run on the new tip, so a shared branch holds a broken commit |
| `render-loop` | An effect depends on a callback or object that changes each render and writes state that re-renders it, so the page loops while mocked tests pass |
| `lost-update` | Two writers read one record, each merges its change and writes the whole record back without a row lock, so the later write drops the earlier change |
| `import-cycle` | A module imports a module that imports it back, so the bundler's order decides whether an export is read before it exists |
| `no-wake-signal` | A session must act on an event that only goes to a log or file, and nothing tails it, so the event is seen only when someone asks |
| `unchecked-ruling` | A controller ruling names a value (an extent, a default, a limit) as true for every case without a check of the real config it meets, so the fix breaks the case the ruling did not look at |
| `unparsed-config-edit` | A text edit of a live config file (settings.json, a hook list) is not parsed right after the edit, so every session that reads it runs on a broken or stale config |
| `orchestrator-relays-detail` | An orchestrator explains worker findings or asks the user a decision that a worker pane takes, instead of a list of the sessions that need the user. |
| `estimate-blocks-small-job` | A shared limit counted from estimates refuses a small job that the real free resource can hold |
| `out-of-range-conversion` | A value converted outside the range where the conversion is valid, so the result wraps around or misses part of the data |
| `shell-dialect` | A shell snippet assumes bash semantics (0-based arrays, word splitting) and zsh runs it with another result |
| `unparsed-wire-default` | Wire data read raw where the server leaves out default values, so a reader that expects the schema default reads undefined |
| `patch-drift` | A local plugin patch stops applying after an upstream update, so sessions run the unpatched plugin |
| `idle-transaction-across-long-call` | Code holds a database transaction open across a long call (a slow job, a network call), and a server-side idle timeout ends it, so the run fails after the call; fast test fakes never reach the timeout |
| `mode-gated-refetch` | A refetch after a change runs only in one UI mode, so a change made outside that mode (by the chat, by another person) stays stale on screen |
| `semantic-merge` | A new refusal or invariant on a branch breaks code or a test that the base gained in parallel; the text merge is clean |
| `presence-as-activity` | A liveness check counts an open connection, process or file as use, so idle pooled or leaked holders keep a resource up forever |
| `ungated-precheck` | A safety check before a destructive step runs in the same command as the step, so its result is printed but never stops the step |
| `catastrophic-backtracking` | A regex with a repeated group whose body can also match the separator (`.*` under DOTALL), so a near-miss input hangs the matcher |
| `rollback-after-commit` | An error after a side effect already happened runs the rollback, so the rollback breaks the side effect (a pane opened, then its launcher deleted) |
| `missed-query-invalidation` | A write refreshes the detail query but not a list or other query that shows the same row, so the screen shows two states at once |
| `null-shown-as-text` | A form field serialises an absent value (`JSON.stringify(null)`, `String(undefined)`) and shows the word to the user instead of an empty field |
| `unvalidated-form-field` | A form field writes any value that parses into the draft without a check against the schema the save uses, so a wrong value fails later or silently |
| `lossy-record` | A recorder stores a value from a source that leaves part of it out (a callback field, a string form), so a replay of the record fails |
| `partial-repair` | A data repair restores only the field the error names, where the record lost more, so the next run fails on the next missing field |
| `commit-after-killed-step` | A step in a chain (a resolve, a format, a codegen) is killed or skipped, and the next step commits the tree it left, for example a merge commit with conflict markers |
| `tested-part-not-tree` | Unit tests render the parts that seemed to be in use, but the product renders a different tree (another screen, wrapper or tab), so the feature fails where users see it |
| `stack-merge-closed-pr` | A plain (non-native) PR stack is merged PR by PR with the branch deleted, so GitHub closes the PR whose base was that branch |
| `ignored-user-pattern` | A rewrite of the user's own text drops a pattern their version kept (bullet shape, verb-first lead, length), so the user has to restore it |
| `content-cut-to-fit` | User content is removed to make a layout fit (a page count, a width), without the user's yes, so the user has to ask for it back |
| `stack-squash-lost-delete` | A plain PR stack is squash-merged PR by PR; an upper PR retargeted to the base merges against the old merge base, so a file a lower squash added and the upper PR deletes stays |
| `pr-evidence-placement` | PR evidence (screenshots, check ids) goes only into the PR it belongs to, where a rule also wants it in another PR (the design PR of a stack), so the reviewer of that PR misses it |
| `mode-leak` | Shared state of one mode (a global store's panes) shows in another mode that reuses the same component |
| `watch-misses-state` | A wait watches one signal (an event, a state change) that the awaited outcome does not always emit, so finished work sits unseen |
| `stacking-order` | An overlay (tooltip, popover) paints behind a container with a higher z-index, so it is in the DOM but not visible |
| `jsdom-event-order` | A simulated-DOM test fires one synthetic event where the browser runs a sequence (presses, a library listener, a render), so a handler that reads rendered state passes in the test runner and fails in the browser |
| `hidden-target` | A change stops rendering an element that other code finds by selector (a focus fallback, a query), so that code silently gets null |
| `untranslated-copy` | New UI text written in one language in a project that has locale files |
| `hidden-cap` | A hard-coded limit in a helper, or a limit applied per part, stops a load below the configured limit, so the configured one never binds |
| `zero-width-pane` | A fixed-width pane in a panel that a person can make narrow leaves the next pane no width, so its content (a detail, a button) never shows |
| `none-from-caller` | A new helper treats an argument as always set, but an existing caller of the function it sits in passes None, so the helper raises |
| `torn-copy` | A copy reads the state of the source rows after a long unlocked copy of their data, so a row that changed during the copy does not match the copy |
| `dropped-input` | Text a person typed is carried by one code path and ignored by a parallel path (a second button, a queued batch), so it is lost |
| `detached-decorator` | A merge resolution or an inserted block lands between a decorator (a test marker, a route decorator) and the function it belongs to, so the old function loses it with no deleted line in the diff |
| `hand-placed-import` | An import added by a script or an edit is put where it reads right, not where the lint import order puts it, and lint fails after the push |
| `link-before-ack` | A worker writes "report complete" itself and posts the PR link to the user before the orchestrator answers "report complete" |
| `stale-review-sha` | A ready report names a review that covered an older commit than the PR head, so fix commits after it ship unreviewed |
| `default-over-exception` | A rule with a default and exceptions is applied by its default, though one of its exceptions covers the case at hand |
| `ci-check-not-run-locally` | A CI check (a secret scanner, a static analyser) that no local check runs fails only after the PR opens |
| `event-order` | Code assumes one order of DOM events (pointerup before lostpointercapture) that the browser does not keep |

## Folded

One line per class that became a rule. Format: the class, the date, the confirmed entries, and the rule it folded into.

- `example-class` (2026-01-01, 2 confirmed: one in a bug fix, one in a review finding; both claude) -> global `CLAUDE.md` "Verifying work": the rule it became
