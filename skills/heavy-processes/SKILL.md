---
name: heavy-processes
description: "Use before starting anything heavy on the laptop: a test run, a frontend or backend build, a dev server, a container VM, a data build, parallel agents that run tests. A heavy Bash command goes through the heavy queue by itself; a server holds a lease in it; check memory by hand only for VMs and parallel agents. Apply the worker caps from the config file."
---

# Starting anything heavy on the laptop

Read before you start a process that can use more than about 1 GB of RAM or more than one
core: a test run, a build, a VM, a container, a data import, parallel agents.

A laptop has limited memory and cores. Many Claude sessions share it, and each session itself uses
250–500 MB. A heavy job from one session can make the laptop slow or freeze for all of them.

## The gate

`hooks/heavy_job_gate.py` checks every heavy Bash command. It denies a test runner that the config
lists as "needs a worker cap" until the command sets a cap at or below the configured limit.
It sends every other heavy command (test runs, typechecks, frontend builds,
browser test runs, image builds) through the queue
`hooks/heavy_queue.py`. You run the command as usual. The gate keeps your command unchanged and
adds one line before it: `heavy_queue.py wait q-N || exit 125`. That line waits for a place. Then
your command runs in the same shell, so your `cd`, `export` and shell setup work as usual, and the
exit code is your command's exit code. Exit code 125 with a `heavy-queue:` message on stderr is a
queue failure. Do not remove the wait line, and do not write one yourself. When auto mode asks you to
send the changed call once more, send it exactly as quoted, with the wait line: it keeps its place.

- The queue measures memory as Activity Monitor does. "Used" is Memory Used: app memory (anonymous
  pages minus purgeable pages), wired memory and the compressor, from `vm_stat`. "Available" is
  the total memory minus Used. The total is 16 GB; `HEAVY_QUEUE_TOTAL_MB` overrides it. `heavy_queue.py
  status` shows both on its first line.
- A job starts when the committed memory plus its expected peak stays within the total less 2 GB.
  Committed memory is Used, plus the part of each running job's expected peak that its processes
  do not use yet, plus the expected peak of each reserved job. The queue measures a process with its
  macOS footprint, which includes compressed pages. It uses RSS only when it cannot read the
  footprint. A container VM runs outside the process tree of its job, so it counts only in Used. The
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
- Servers (dev servers, app servers, container runs, the container VM start) never wait in the queue. The gate denies them at
  pressure level 4, at level 2 while a queue job runs, or when less than 2 GB stays free. Then
  wait, or ask me. An allowed server gets a wait line too: it holds a lease of the server's
  expected peak (a generic start value until the queue measures it), and other jobs count that memory. The lease ends
  when the server's processes end, also after a `nohup … &` that leaves the server running after
  the shell, or when `stale_serve_reaper.py` stops the server. Keep the wait line.
- A command with a background `&` (also `&|`, `&!` or `& >file`), and a command that the gate
  cannot parse, keep the old rules:
  the gate denies it when less than 2 GB of memory is available or two heavy jobs run. A typecheck
  skips the two-jobs rule when at least 3 GB of memory is available. A test run of one to three
  named test files skips the two-jobs rule, but not the memory rule. A dev server
  is not a job for the two-jobs rule; its memory counts in the memory rule.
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

Never work around the gate. The gate reads the `scripts` entry of the package manifest in the working
directory, so a generic `test` script counts as a test run only when that script runs a listed test runner.
`hooks/session_count_warn.py` warns at session start when more than 8 Claude sessions run.

## Check before you start a VM or parallel agents

The queue checks the memory for a heavy Bash command and holds a lease for a server. For work that
does not go through it (a VM, a container, parallel agents that each run tests), check by hand:

1. Read the memory: the first line of `~/.claude/hooks/heavy_queue.py status` gives the used,
   available and committed memory and the pressure level. Do not use the "free percentage" of
   `memory_pressure -Q`: it counts inactive and compressible pages as free.
2. Look for other heavy jobs: `top -l 1 -o mem -n 15 -stats pid,command,mem,cpu`. A group of
   worker processes with the same command line is a test run from another session.
3. Compare the available memory with what your job needs. Under 3 GB available, or with another heavy job
   live, use the smaller size below, or wait for the other job to finish.
4. Never kill a process that another session started to make room. Tell me what runs and ask.

At pressure level 2 or more, or under 3 GB available, tell me at once in one line, then start the
wait in one background loop. Do not retry the start call by call (4 sessions).

## Configuration

The tool names, caps and start values are not in this skill. They live in
`~/.claude/hooks/config.json`, in one section per hook (the section name is the hook file name
without `.py`). `hooks/config.example.json` shows every key. Without a config file each hook uses
neutral defaults that cover many ecosystems.

- **Test runner caps.** A runner without a worker cap starts one worker per core. Set the cap
  and the worker memory limit in the config, and use them in every local run. Lower the cap
  when less than 3 GB is available. Keep the repo config unchanged: the cap is for this laptop only.
- **Container VM.** It runs only for container work, with the size from the config. Run the
  start command from the config before container work. Do not start, stop or resize it by hand.
  The detail is in the `local-serve` skill.
- **Test database.** The start command, the port and the probe command come from the config. The
  feature is off until you set them.
- **Builds, dev servers, backends and container runs.** Check first, start one at a time, and
  stop it when you are done. The queue learns the peak of each job from its runs. Set a peak per
  tool in the config when you know it.
- **Parallel subagents.** Each one that runs tests or builds is one more heavy job. Before you
  dispatch them in parallel, add up what they will start. Every brief that lets a subagent run
  tests must give the capped test command.

## A job not on this list

If you do not know how much a job uses, measure the first run: `/usr/bin/time -l <command>`
prints the peak RSS ("maximum resident set size"). Put the peak for that tool in the config.
