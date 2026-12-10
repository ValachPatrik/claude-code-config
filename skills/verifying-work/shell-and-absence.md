# Shell commands and absence

Evidence for the `verifying-work` skill.

## A reusable workflow has no runs of its own

`gh run list --workflow "Deploy"` returned
**zero rows** for a workflow that was `active`. Read plainly that says the app
has never been deployed, which is what I nearly told the user while explaining
when a regression reached production. It is a reusable workflow called through `uses:`, so it executes as a **job inside the caller's run** and never
appears as a run of its own.

- Find the caller's run and list its jobs: `gh run view <id> --json jobs`. There
  it was — `deploy / build  success`, at the
  minute the PR merged.
- **An empty result from a query about someone's infrastructure deserves a second
  mechanism before it becomes a claim.** "No runs" and "not wired up" and "runs
  as a job" are indistinguishable from that one query.

Further rules, each with its evidence:

- **A harness "exited" status can mean the wrapper died, not the work.** I reported a background
  run stopped; its child ran 18 minutes more and spent three of them racing a second copy against
  a third party's server, because the rate limit is per process. Kill by PID and confirm with
  `ps -o lstart=`. Never pipe a long-running background command through `tail` either — it buffers
  to EOF, so you get no progress and cannot tell work from a hang.
- **Never silence a build step whose output you are about to read.** `npm run seed >/dev/null
  2>&1 && node -e '…read the generated file…'` told me an edit had not taken effect. The
  generator had thrown, the `&&` never fired, and I was reading the PREVIOUS run's artifact. A
  stale artifact is indistinguishable from a change that did nothing — let the generator print,
  or check its exit status, before believing what it wrote.
- **One error message, three causes.** A harness reported "database never accepted a connection"
  for a missing client binary, for a port clash, and for a full container disk. A wrapper's message
  describes the wrapper, not the failure. Run the underlying command by hand before diagnosing,
  every time — the first diagnosis is otherwise always the last one that was true.
- **No output is not a negative result; read the exit code and stderr before concluding
  absence.** Asked whether iTerm2 was installed, I ran
  `ls -d ~/Applications/iTerm.app /Applications/iTerm*.app 2>/dev/null; mdfind -name 'iTerm.app' | head -3`.
  The second glob matched nothing, and **zsh aborts the whole command line on a failed glob**
  (`nomatch`), so `ls` never ran against `~/Applications` — where it actually was — and
  `mdfind` never ran at all. The only output was `(eval):1: no matches found:`, the shell
  saying plainly that it had refused, and I read that as "not installed". I then told the
  owner and another session it was absent; I was running inside it at the time
  (`TERM_PROGRAM=iTerm.app`). The other session accommodated my false premise and reasoned
  from it, which is the real cost of a confident negative.
  Three habits that would each have caught it: check one path per command rather than
  chaining; read stderr instead of discarding it with `2>/dev/null` when absence is the
  question; and prefer the environment's own answer (`TERM_PROGRAM`, `which`, a running
  process) over searching the filesystem for where something ought to live.
- **Before a destructive glob, list what it matches; before a matcher ships, run it on
  near-misses.** A matcher tested only on the inputs it must accept passes whether or not it
  rejects anything. Feed it the inputs it must reject, and print the match list before `rm`.
