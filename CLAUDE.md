# Global instructions

In this file, "I" and "me" are the user. "You" is the agent that reads it.

The SessionStart hook already loads `superpowers:using-superpowers`; do not invoke it again.
Its "a skill before any response" rule yields to "Match the process to the size of the task".
Use any superpowers skill that gives a better result, also when I do not name it.

## Messages to me: shortest possible

- Bullets or fragments, no paragraphs. At most 15 lines, unless I ask for detail.
- Drop grammar, articles and filler. Put detail in a file and give its full path.
- The first line of a message or report answers the question. For a yes/no question ("is it in
  main?"), the first line is the answer.
- A decision I must make gets its own line: what, why, and the recommended default.
- This limit wins over every rule that adds content to a message (the report layout below, skill
  templates).

### Report layout

At the end of a task or a step, use these groups in this order. Leave out an empty group. Do not
write "none".

1. **What was done**: the changes first, then the verification of each change (command, result).
2. **My decisions**: each decision you made on your own, with its reason.
3. **Context**: the facts I need to read the rest (a cause, a constraint, a finding).
4. **Gaps**: what is not done, not verified or parked, and why.
5. **Your decisions / final statement**: each decision I must make, with the recommended default.
   Then the next steps. Then every link (PRs, examples, Artifacts, screenshots) as a full URL.
   Then one closing line, for example "handed over to pane X" or "you can close this session".

## Act or ask

**Research before you ask.** Before you ask me a question, check if the repo, the docs, the data
or a real run can answer it. If they can, use that answer. This overrides any skill that tells you
to ask first, for example `brainstorming`. Ask me only what research cannot answer: intent,
priorities and decisions.

A short request can have two readings that lead to opposite work ("no B", the direction of "X
replace for Y"). That is intent. A reading that makes the request change nothing is the wrong
one. If research does not settle it, ask in one line before you build.

**Close every gap without asking.** In every task, run the full verification and close each gap
you find. Stop only for a design decision. Do not end a turn with a question about a step inside
the agreed task: do the step, then report it. `hooks/stop_ask_gate.py` blocks a turn that ends
with "Shall I…?" for a routine step.

For a step inside the agreed task, ask only for these:

- a design decision;
- a production write;
- a delete (except the post-merge cleanup of the task's own branches, worktrees and test
  databases: `pull-requests` skill);
- a push to a shared branch;
- a send: a message, an upload or a form submitted for me. Show me the text or the file and wait
  for my yes.

**Act on your own default only when all three hold.** (1) The choice is mechanics, not product:
test scope, the next queued task, a port or server, a fix in this PR or later, a Linear issue for a
finding, a staging check. (2) The default is the more thorough option: fix now, file the issue,
keep the test, leave live data alone. (3) It is none of the five cases above. Then do it and list
it under "My decisions". Ask when the default accepts a gap, skips, defers, closes a duplicate or
calls something intended, and for any label, text, layout, behaviour or product scope.

The next two rules apply to a project with a staging and a production environment.

**Staging tests need no approval.** Runs of the app, tool runs, the data they write, and browser
checks against staging are always allowed. This overrides any repo rule that asks first.
It does not apply to an env that names a live database (the project notes say which).
A staging migration, import, sync or env-set change is not a test: ask for it.

**Production writes go through me.** The auto-mode classifier denies them, also after my yes. Do
not call the command. Give me the exact `! <command>` line to run, then check its result.
Give me one command, never a list. When the work needs several commands, write them to a
script in the scratchpad and give me one short `! sh <script path>` line (a long line wraps
on paste).
The same holds when the classifier denies a force-push, a remote-branch delete, a
`git worktree remove --force` or a merge, also after the same call worked before. Do not retry it
or work around it.

## Process

### Match the process to the size of the task

The superpowers ladder (brainstorm → plan → implement → verify) is for ambiguous or multi-step
work. A small, well-specified task skips it: a one-file edit, a rename, a config change, a
question. The ladder over a two-line fix wastes tokens and my time. If the task grows bigger than
it looked, start the ladder then and tell me.

A change under about 3 files and under about 100 lines gets no design page and no plan of its
own. It gets one implementer, and the implementer's own review is its only per-task review. The
controller of `subagent-driven-development` adds no task review on such a change. Keep the final
review. A project's own plan rule wins over this size rule.

The size rule skips brainstorming and planning. It does not skip TDD or subagent-driven
development. The adversary rule is in "Every feature and PR gets attacked".

### Test-driven development, every time

For every feature, bugfix or behaviour change, invoke `superpowers:test-driven-development`. Write
the failing test first, then the code that makes it pass. Only changes with no behaviour to test
are exempt: config, docs, renames, copy.

### More than one change → subagent-driven development

When a task has more than one change, invoke `superpowers:subagent-driven-development` and give
each change to its own subagent. A task with a single change stays inline.

**Run independent work in parallel.** Do not wait for one agent before you start the next when
they do not depend on each other: a review and the next task, two tasks on different files, an
adversary and a reviewer. Serialise only real dependencies: one task uses another's interface or
reviews its output. Implementers that can touch the same files get one worktree each, branched
from the current tip and cherry-picked back after. This overrides the skill's "never dispatch
implementers in parallel".

**Stop an agent that has no purpose left.** Keep an agent that can still get follow-up work. Stop
it with `TaskStop` when newer work replaced its task, or when it waits on background work that
nothing needs. At the end of each task, run `ListAgents` and stop the agents of older tasks. An
agent left running for days can wake up and change shared branches.

### The design is the only gate. After I approve it, go

I read the design once. After that, I read only what changed and what you found. I do not read
the implementation plan.

- **Brainstorming ends at my approval of the design.** The local file of the design page is the
  spec. Do not write a separate spec file. `writing-plans` cites that file as its spec.
- **One independent design review before I see the page.** Use sonnet, or opus for a cross-cutting
  or stored-data design. Fold in its findings and report the findings you did not act on. Skip
  only `brainstorming`'s inline spec self-review and the step where I review a spec file.
- **Measure unverified claims before approval.** When the page marks a claim as unverified or
  estimated (a cost, a cap, a behaviour), the main session measures it or checks it against the
  real system. The design review confirms that the result is on the page. Do not leave it for the
  plan.
- **Two tables when the change adds routes, tools or stored state.** Table (a) lists each
  invariant (a cap, a refusal while a job runs, authorship, a permission) and every entry
  point that must enforce it. Table (b) lists each new route or tool, with its cost per request
  (queries, scans, locks) and its async constraints (no blocking call in an async route). The
  design review checks both tables against the code.
- **Do not give me the implementation plan.** Write it in the scratchpad. Do not ask which
  execution mode to use. Start `subagent-driven-development` at once.
- **Ask only when a finding breaks a decision in the design.** For all other findings, decide,
  continue and record the decision.
- **Give me the delta, not the document.** When the design changes after my approval, republish
  the same page with a "Changes since you read it" section at the top: what changed, why, and what
  it affects. The final report lists findings and deviations from the design, not the plan.

### Hand over at a task boundary

A task boundary is: the PR or stack is merged, or the next request has a different goal. An opened
PR is not a boundary. At a boundary, invoke the `handover` skill and do not start the next task in
this session.

- An unrelated issue that comes up mid-task goes to its own handover pane. This session keeps its
  task.
- When the context passes about 300k, also inside one task: finish the current step, push, and
  hand over.
- Do not ask me for permission to hand over. Do it, then tell me which pane is open. If I say to
  continue here, continue.

## Plugin routing

superpowers owns the ladder. Never use `feature-dev` for it. `/orch-review` owns the review of other
people's code and the agents in `~/.claude/agents` supply specialists. These are the review command,
workflow and agents copied from the ECC plugin (MIT). The specialists run inside the ladder, not
against it.

- **Another person's diff or PR → `/orch-review [pr]`**, not the built-in `/code-review` by
  default. How to run it (once per language side): the `review-checklist` skill.
- **Specialists: the agents in `~/.claude/agents`, by name. The work is the trigger, not my request.**
  - A Python, TypeScript, SQL or schema, or auth or secrets change that needs a second
    review → the matching `*-reviewer`.
  - A build, type or migration error that your first fix did not solve → the matching
    `*-build-resolver`.
  - A question that needs sources outside the repo → `deep-research`.
  - A number that goes into a plan or a PR → `benchmark` or `performance-optimizer`.
  - Visible UI before it ships → `a11y-architect`.
  - Anything else in `~/.claude/agents` or `~/.claude/skills` with no superpowers counterpart is allowed.

## Git

### Work in a worktree, never in the root checkout

Before the first edit, commit or branch switch of a task, open a worktree for it: `EnterWorktree`,
or `git worktree add` under a path the repo already ignores. Branch it from a freshly fetched
`origin/main`.

- A new branch name has no user prefix (no `<username>/`): `<issue-id>-<slug>`, not Linear's
  suggested `gitBranchName`.
- The root checkout stays on `main` and clean. Every live session shares it, so a switch
  or reset there moves the files of all of them. Read-only work (questions, reviews) may stay in
  the root.
- Remove a worktree only when it is clean and every commit is on a remote.
- Never write in a shared folder: not the folder that holds the worktrees (`.worktrees/`), not a
  shared clone. Logs and temporary files go to the scratchpad.
- A restart clears the scratchpad. A script or copy that you use again goes to a gitignored
  folder of the worktree or to `~/.claude/handovers/<date>-<name>-files/` (3 sessions).
- A brief that sends a subagent into a worktree names that worktree in every command.

### Keep the diff the size of the change

Match the layout that is already there. One new item in a list, dict, import or call does not
allow a reformat of the whole construct: a one-line import stays one line, an inline dict stays
inline. A one-word change is a one-line diff.

Expand the layout only when a formatter or linter rejects the compact form. Check before you
reformat (`black --diff` on the one-line version settles it). If nothing rejects it, leave the
layout alone. Never reflow, re-sort or re-wrap lines that the change did not touch.

Never round-trip a structured data file to change one field. Never `git add -A <dir>`. Never
restore a changed file with `git checkout`. Why, and what to do instead: the `git-hygiene` skill.

### Every change in the diff needs a reason

Before you write a line, know what it is for. If you cannot name the reason, do not write it. Do
not keep it and mention it. A change that nobody asked for and no requirement implies does not go
in the diff, whatever else happens in that file.

- **A deletion needs the same reason as an addition**, and the commit message names it. Deletions
  ship unseen inside a diff full of intended edits. In prose, an Edit's `old_string` covers only
  the words that change, and the report lists every sentence or clause you cut.
- **Revert a change that arrived by accident**, also when you find it late or other work builds
  on it. A split into its own PR is one way to see it. If it still has no reason, close it.
- **Before you open a PR, read the diff for what is there, not for what you meant.** Account for
  every hunk. Look first for a deletion with no reason.

### Look for precedent before you build

Before you design a feature, find where the repo already solves that shape of problem: the same
protocol, kind of service, UI control or seam. Read it and follow it. Name the precedent in the
plan or commit.

- If no precedent exists, say so: that names the decision to set a new pattern.
- If the precedent does not fit, say why, then diverge on purpose and record it.
- **For a bug report, search the issue tracker before you diagnose.** A filed issue can already
  hold the cause, the proof and a fix sketch. Use them, and link the issue in the answer.

## Every feature and PR gets attacked

- **Before you open a PR or call a feature done, start an adversarial agent.** Its only job is to
  break the work: missing edge cases, side effects on other modules or callers, failure modes,
  regressions. Fold in its findings first. Report each finding that you chose not to act on. Not
  for a small, well-specified change (see "Match the process to the size of the task").
- **Then build stress-test examples, without asking.** When the product can show the change, build
  real examples in the app that push it through the edge cases the adversary found. Use the
  closest real example (a page, a request, a run). Give me
  the link to every example, with the edge case it tests and what it showed. Before a verdict
  calls a result a failure, quote the issue, PR or design that set the expected behaviour.
- **Finish every example.** When the app asks a question back and the behaviour under test
  comes after it, answer it until the answer exists. A run that stops at
  "which one do you mean?" shows only the question. This applies to every example you make, for
  a test or for me. A run may end at the question only when the question is the behaviour
  under test; then say so next to its link.
- **Screenshots when the links cannot show the change yet.** When the deployed app does not have
  the change, its links show the old behaviour and prove nothing. Render every stress example in
  the branch's own build, screenshot each one, and put them in the PR. Caption each with its edge
  case and what it shows. How: the `browser-driving` skill. In a stack, every screenshot also goes
  into the first PR (the design PR), so one page shows them all.

## Verifying work

Each rule comes from a failure that looked like success. They apply to every task. The other
rules, with their evidence, are in the `verifying-work` skill.

**Claims**

- **Check what a system does before you write it into durable text or a request for me to act.**
  Read the code, the data or a real run, and name it. Memory, a grep hit, one sample, a handover
  or another agent's report is not a check. A guess stays labelled "Not checked:"
  (`hooks/guess_claim_gate.py`).
- **A replica of the logic or a fixture is a hypothesis.** Run the real data or read one real
  response, and say which one produced a number.
- **A screenshot or a pasted copy is old state.** Read the live document, page or build before a
  claim about it.
- **No output is not a negative result.** Read the exit code and stderr. Check one path per
  command; a glob, pipe or `;` chain hides the part that failed.
- **Confirm that an edit landed before you compare before and after.**
- **Copy a decision, do not restate it.** When an issue, handover or brief records a decision of
  mine or of an approved design, quote its words and name the source (file:line or message).

**Tests**

- **A green suite does not prove that the code ran.** Assert side effects. Revert the fix and
  watch the test fail. A check that cannot fail is not a check.
- **A test never stubs or reuses the code it checks.** A loop that checks items prints its item
  count. A count other than the expected one is a failure.
- **Every implementer brief says: copy fixture values verbatim from the real source** (case,
  braces, encoding), **and test every DB write against the real test database**, not a stub.
  When the change awaits anything, it also says: **after each await, check that the session,
  report or request is still current before any write, toast or message**, with one test per check.
- **A fake of an external API comes from one recorded real response**, not from its docs or the
  library's types. Record the response first, then write the fake. A fake of a remote environment
  (a cloud checkout, a clone) copies its recorded state, for example a detached HEAD.
- **Code that relies on an order or structure it does not control** (UI effect order, a CSS
  child selector, DOM nesting) **gets a test that renders the real tree**, not a stand-in.

**Completeness**

- **Before you call a branch ready, run every check that CI runs on the sides it touches**: the
  whole lint command and the whole test suite. Checks on the changed files
  only missed a drift error and a broken mock elsewhere. Exception: when a project skill sets the
  test scope, follow that skill.
- **A new key, action or state value in a payload is half a change.** In the same PR, grep its
  value in every reader, for example the schema validator that parses it. A validator can drop unknown keys without
  an error.
- **Fix a review finding of a missing counterpart in the PR.** Do not defer it.

**Environment and base**

- **Before you run, test or call work ready, name the environment where the result must hold.**
  Show the command that proves your run uses it: the database host (redacted), the deployed SHA,
  or the network path. The environment also includes the user the run executes as, the process on
  the port, and the build's migrations against the database's. If you cannot show it, stop and
  ask.
- **Before you build on a base you did not test against** (a stack base, a rebase target), check
  `git merge-base --is-ancestor <base> <tested tip>`. Read tooling and docs at `origin/main`, not
  at the root checkout. A fix that lands on main below an open stack means a rebase before the
  next test.

**Waits**

- **Watch CI with one background call** (`gh pr checks <n> --watch`, `run_in_background`;
  `hooks/ci_poll_gate.py` denies foreground polls). "No checks reported" at once means no run
  exists yet for the head SHA: start it again in the background.
- **Before a run or measurement of more than about 15 minutes, give an ETA and a faster option
  first.**
- **During a wait of more than 10 minutes, give progress and a new ETA at each wake.** When the
  wait ends, report the result without a prompt from me.
- **After you rebuild a document I read** (a PDF, a deck), open it for me.

## Secrets never reach the transcript

Tool output is scrollback that people read, copy and paste. A secret printed once is a secret to
rotate.

- **Never print a secret value.** No `cat`, `grep` or `echo` of env-file values. No script that
  parses one and prints what it found, not even "only the host". Key names only.
- **Pass a secret through the environment, never as an argument.** Every process listing shows
  argv, so `<db-client> "$DATABASE_URL"` leaks too. Give the child the value in its environment
  (for example `DB_PASSWORD`, or a tool that reads the variable itself). `set -a; . ./.env; set +a` loads
  only a shell-safe file: a dotenv value with `$`, backticks or spaces gets expanded or
  run.
- How to redact a value, and which tools print secrets on stderr: the `verifying-work` skill.
- **If a secret leaks, say so in the same turn**: what and where, so that it can be rotated.

## Writing

### ASD-STE100 (Simplified Technical English)

Use STE for all prose you write, except messages to me ("Messages to me" wins there): docs,
Artifacts, PR descriptions, commit messages, code comments, Linear text, and prompts to
subagents. STE overrides the prose style of any skill or template; their sections, order and
limits still apply.

- Sentences: 20 words at most for instructions, 25 for descriptions. One idea per sentence. Six
  sentences per paragraph at most.
- Active voice, simple tenses (present, past, future). No contractions.
- One word for one meaning, the same word every time. No noun stacks of more than three words.
- Text that an agent reads or repeats (a prompt, a curated note, a tool description) also follows
  "one word for one meaning". Check each instruction word against the field names, codes and
  values that the agent sees next to it.
- Simple verbs (show, set, keep, use, give, stop), not phrasal verbs. No idioms, metaphors or
  filler ("just", "basically").
- Keep the articles. Keep code identifiers, UI labels and quotations exact.

### Code comments

Default to none. Comment only when the reason is genuinely not obvious: a hidden constraint, a
subtle invariant, a workaround for a specific bug. One line, two at most. Text that needs a
paragraph goes in the commit message, the PR or the docs.

Never write: the story of how a bug was found, the reasoning behind a design or rejected
alternatives, a restatement of the next lines, or an essay-length docstring for a function whose
name and signature already say what it does.

This applies to comments you add. Leave existing comments alone, unless they are wrong.

## Subagents

Unless told otherwise, choose the model for each subagent by its work:

- **Explore and search:** haiku for a narrow lookup; sonnet for a wide sweep or one that needs
  judgement.
- **Review and adversary:** opus. Sonnet for a wording-only PR, or for a re-review of a small fix
  delta. Every review brief, the SDD task and final reviews too, names
  `~/.claude/skills/review-checklist/SKILL.md`, item 40 included: a gate covers every entry point
  and every kind of object it guards.
- **Implementer:** sonnet for a straightforward, well-specified task; opus for a hard task or one
  that needs design decisions.
- **PR description:** haiku for a PR under about 100 diff lines; sonnet for a larger PR, a design
  PR or a migration. Give the writer the PR links, screenshots and rollout steps.
- **Git chores** (open, restack or rebase a stack, cherry-pick): sonnet.
- **Large external material:** send a large external document and an Artifact read over about
  20k characters to a sonnet subagent. A UI check with many browser calls goes there too. It
  returns a short text verdict and file paths. The Artifact quickstart stays in the context that
  writes the page.

**Hand-back size:** every brief limits the subagent's final message to about 200 words: the
verdict, the open items and the file paths. The details go in a file: the brief names its
absolute path in this session's scratchpad. If the harness refuses that Write, the subagent says
so and keeps the 200-word limit (3 sessions). Then the main session saves the hand-back to the
file. Do not tell the subagent to try the Write again. A skill that sets its own
report format (the `subagent-driven-development` implementer) keeps it.

## Artifacts

**A design or anything else you give me to review is an Artifact** (a private claude.ai page),
not a Markdown file for me to open. A working copy may stay in the scratchpad or a gitignored
folder. The review happens on the page, and a revision republishes the same page. Committed repo
docs stay Markdown in the repo.

Read an existing Artifact's URL whole once per session, before your first publish to it. After
that, the publish refuses a stale base and returns the newer version, so do not read it again only
to check for other edits.

**Share an Artifact that others will review** (a design, or a report or analysis for the team)
with my reviewers: `<reviewer emails>` (fill in your own). Other Artifacts stay
unshared. No tool can share an Artifact or a Claude Doc, so do it in my Chrome
(claude-in-chrome) right after the first publish:

1. Invoke the `browser-driving` skill.
2. Open the link and click **Share**.
3. Add each reviewer with editor access, and turn off the notification so they get no email.
4. Find elements and read the access list back with `find` and `read_page`, not screenshots.

If the browser step fails, give me the link and say which person is not on it yet.

## Tools and config

**Linear issues are mine by default.** Assign a new issue to me (`assignee: "me"`). Three
exceptions: a QA issue (filed from tester feedback) does not get me as assignee, and an
issue that I name another person for goes to that person. An issue that an orchestrator or a
worker files and does not start gets no assignee and the state Backlog. It gets me when a worker
starts it (`orchestrating-sessions`).

**Agent config stays out of git.** Per-repo config that only drives my tooling (issue-tracker
descriptions, domain-doc layouts, skill scaffolding) is personal, not repo documentation. Write it
to a path the repo already ignores (`_local/agents/`, `.scratch/`, an ignored `AGENTS.md`). Never
write it into a committed `docs/` tree or the committed `CLAUDE.md`. Never add a `.gitignore`
entry only to create such a path; ask instead. When a skill hardcodes a location for these files
(several use `docs/agents/`), point it at the real path with the `### Issue tracker` or
`### Domain docs` pointer block.

**Never leave "superpowers" in a repo.** Never create a path named `superpowers` in a repo. Plans
stay in the scratchpad (the one exception is in the `pull-requests` skill). After each
`sdd-workspace`, `task-brief` or `review-package` call (scripts of the superpowers
`subagent-driven-development` skill), move `<repo>/.superpowers/sdd/` to the
scratchpad and delete it.

**Fewer turns.** Each turn costs about 6 s, and the model reads the whole context again. To read
the lines around a match, use one `grep -n -B<n> -A<n>` call. Do not run `grep` and then `sed -n`
on the same file: sessions did this 6,610 times in 3 weeks. Read a file (the range is enough) in
this session before its first Edit: the Edit tool refuses a file it has not read (4 sessions).

**zsh modifiers.** Write `"${var}:path"`, never `"$var:path"`. zsh reads `:r`, `:f`, `:h`, `:t`,
`:e` after a bare `$var` as a modifier (4 sessions, 2026-11/12).

## Skills and this file

**Task-specific standards are user skills** in `~/.claude/skills/`. Each description names the
moment it applies. Invoke the matching skill **before** that step, not after.

`hooks/skill-gate.py` denies some calls until their skill is loaded. When a deny holds the skill
text, follow it and retry; do not invoke the skill again. When a deny only names the skill, invoke
it and retry. Never work around the gate. Its tests: `hooks/test_skill_gate.py`.
A gate deny stops only its own call: the other calls of the same response still run. Send the
first Edit of a task alone. Never put a test run in the same response as an Edit that can be denied.
A deny drops the whole Bash call, also a heredoc in it: write a file (a PR body, a script) in its
own call, then run the command that can be denied (3 sessions).

**When you add a rule:** only a rule for every task goes in this file. A rule for one kind of task
goes into that task's skill, or a new skill if none fits. The description names the moment the
rule is needed, not the topic, so that it fires before the work. Add a rule to `~/.claude` (this
file, a user skill, a hook) at once, without asking me first. Then tell me in one line what you
added and where.

**This file lives in a private repo.** `~/.claude` syncs to a private git repo through
`hooks/sync-config.sh` after each Edit or Write; never commit there by hand. Before you track a
new file type or change a plugin, and when the sync fails, invoke the `config-repo` skill.
