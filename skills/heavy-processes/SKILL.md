---
name: heavy-processes
description: "Use before starting anything heavy on the laptop: `pnpm test` or `pytest`, `pnpm build`, `next dev`, Docker or Colima, a data build, parallel agents that run tests. A heavy Bash command goes through the heavy queue by itself; a server holds a lease in it; check memory by hand only for VMs and parallel agents. Run jest only with `--maxWorkers=4 --workerIdleMemoryLimit=512MB --coverage=false`."
---

# Starting anything heavy on the laptop

Read before you start a process that can use more than about 1 GB of RAM or more than one
core: a test run, a build, a VM, a container, a data import, parallel agents.

A laptop has limited memory and cores. Many Claude sessions share it, and each session itself uses
250–500 MB. A heavy job from one session can make the laptop slow or freeze for all of them.

## The gate

`hooks/heavy_job_gate.py` checks every heavy Bash command. It denies jest without a worker cap of 4
or less (`--maxWorkers=4`, `-w 2`, `--maxWorkers=40%`).
It sends every other heavy command (pytest,
jest, `tsc`, `next build`, playwright, `docker build`) through the queue
`hooks/heavy_queue.py`. You run the command as usual. The gate keeps your command unchanged and
adds one line before it: `heavy_queue.py wait q-N || exit 125`. That line waits for a place. Then
your command runs in the same shell, so your `cd`, `export` and shell setup work as usual, and the
exit code is your command's exit code. Exit code 125 with a `heavy-queue:` message on stderr is a
queue failure. Do not remove the wait line, and do not write one yourself. When auto mode asks you to
send the changed call once more, send it exactly as quoted, with the wait line: it keeps its place.

- A job starts when the memory of all processes plus its expected peak stays within the budget (the total memory less 2 GB). The queue sizes the total from the laptop's memory. `HEAVY_QUEUE_TOTAL_MB` overrides it: set it when the queue admits too many or too few jobs. The
  queue learns the peak and the duration of each job from its last 5 successful runs of the same
  command shape (kind, repo, named targets). All worktrees of one repo share these runs.
  A shape with no runs uses the runs of the same kind and repo. Until 3 such runs exist, it never
  expects less than the start value for the kind.
- At memory pressure level 2 (warn), only one queue job runs at a time. At level 4 (critical),
  no job starts.
- When a job does not fit, the gate moves the call to the background and adds a note with the
  position and an estimate. Keep working and wait for the notification. Do not poll: a waiting job
  is not a running job.
- In a subagent the call waits in the foreground, for 10 minutes at most. On exit code 125 with
  "Still queued", send the same command again: the job keeps its place for 5 minutes.
- Non-urgent jobs run 5 nice steps lower than the shell, so urgent jobs get the CPU first.
- One to three named test files, hook tests and flags such as `--version` run at once. Named test
  files go to the queue only when 3 such runs started in the last 30 s, the pressure level is 4, or
  less than the job's peak plus 2 GB is free. Run one file at a time when you can.
- A place is free again when the shell of the call ends. A process that your command leaves running
  is not a queue job any more; stop it when you are done.
- Servers (`next dev`, `next start`, `uvicorn`, `docker run`, `compose up`, `colima start`) never wait in the queue. The gate denies them at
  pressure level 4, at level 2 while a queue job runs, or when less than 2 GB stays free. Then
  wait, or ask me. An allowed server gets a wait line too: it holds a lease of the server's
  expected peak (`next` 2900 MB until measured), and other jobs count that memory. The lease ends
  when the server's processes end, also after a `nohup … &` that leaves the server running after
  the shell, or when `stale_serve_reaper.py` stops the server. Keep the wait line.
- A command with a background `&` (also `&|`, `&!` or `& >file`), and a command that the gate
  cannot parse, keep the old rules:
  the gate denies it when less than 30% memory is free or two heavy jobs run. A `tsc` typecheck
  skips the two-jobs rule when at least 40% memory is free. A pytest or jest run of one to three
  named test files skips the two-jobs rule, but not the memory rule.
- `~/.claude/hooks/heavy_queue.py status` shows each running and waiting job, its session, its rank
  and its ETA. It masks the values of `KEY=value` prefixes.
- `hooks/stale_serve_reaper.py` (launchd, every 10 minutes) runs `heavy_queue.py prune-parked`: it
  removes an entry that stays parked for more than 6 hours. After it stops an idle server, it runs
  `heavy_queue.py release <pid>…` to free the server's lease.
- When I say that a task is urgent, run `~/.claude/hooks/heavy_queue.py urgent`. It marks this
  session for 3 hours: its jobs go first, and it runs at most 2 queue jobs at once.
  `heavy_queue.py normal` ends it. A Claude session can mark only itself; another session is
  named only from a terminal.
- If the queue state is broken, the gate moves it aside and uses the old rules above. When it
  denies, wait for the listed jobs or ask me.

Never work around the gate. The gate reads the `scripts` entry of the package.json in the working
directory, so `npm test` counts as jest only when that script runs jest.
`hooks/session_count_warn.py` warns at session start when more than 8 Claude sessions run.

## Check before you start a VM or parallel agents

The queue checks the memory for a heavy Bash command and holds a lease for a server. For work that
does not go through it (a VM, a container, parallel agents that each run tests), check by hand:

1. Read the free memory: `memory_pressure -Q | tail -1` gives "System-wide memory free
   percentage". `heavy_queue.py status` shows the committed memory and the pressure level.
2. Look for other heavy jobs: `top -l 1 -o mem -n 15 -stats pid,command,mem,cpu`. A group of
   `node …/jest-worker/…/processChild.js` processes is a jest run from another session.
3. Compare the free memory with what your job needs. Under 40% free, or with another heavy job
   live, use the smaller size below, or wait for the other job to finish.
4. Never kill a process that another session started to make room. Tell me what runs and ask.

## Known heavy jobs and their caps

- **jest (`pnpm test` in a Next.js frontend).** Without a cap, jest starts one worker per core
  (9 on the test laptop) at 400–540 MB each: about 4.4 GB for one run, measured once. Locally, always
  run `pnpm test --maxWorkers=4 --workerIdleMemoryLimit=512MB --coverage=false`. Under 40%
  free, use `--maxWorkers=2`. When `jest.config.ts` sets `collectCoverage: true`, each run
  without `--coverage=false` also records coverage. The repo config stays unchanged; this cap
  is for this laptop only.
- **Colima VM.** It is stopped when idle and runs at 2 CPU / 4 GiB on demand. The heavy gate adds
  `colima_ondemand.py ensure || exit 125` before a command that names the test Postgres. For a serve
  against a local database or other Docker work, run `~/.claude/hooks/colima_ondemand.py ensure` first (Bash timeout 900000, or in the background).
  It starts the VM only when 1 GB stays free. `hooks/stale_serve_reaper.py` stops it after 20 minutes
  without use. Do not use `colima start`, `colima stop` or a resize by hand. The detail is in the
  `local-serve` skill. The test Postgres container runs in it.
- **`pnpm build` in a Next.js frontend:** measured peak RSS 2 to 3 GB (`/usr/bin/time -l`).
- **`next dev`, `next start`, backends, Docker containers,
  `pytest` against a local database.** No cap is measured yet. Check first, start one at a
  time, and stop it when you are done.
- **A full backend `pytest` run** (one process, against a local test Postgres): peak RSS
  about 700 MB, 4.5 minutes, measured with `/usr/bin/time -l`.
- **Parallel subagents.** Each one that runs tests or builds is one more heavy job. Before you
  dispatch them in parallel, add up what they will start. Every brief that lets a subagent run
  jest must give the jest command above.

## A job not on this list

If you do not know how much a job uses, measure the first run: `/usr/bin/time -l <command>`
prints the peak RSS ("maximum resident set size"). Add the job and its number to this list.
