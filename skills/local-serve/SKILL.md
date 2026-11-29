---
name: local-serve
description: "Use before starting, restarting or killing a local server (`uvicorn`, `next start`, a backend). Start with `nohup`, record the PID, and kill by that PID. Never `pkill -f`. Confirm with `lsof` that the port is free."
---

# Keeping a local serve alive

Read before starting, restarting or killing a local server.

A serve started as a harness background command gets reaped under memory pressure (exit
137/143) — start long-lived servers, and a `pnpm build` for a branch serve, with `nohup … &`
instead. Serve the frontend from a
production build (`pnpm build`, then `next start -p <port>`), not `next dev`: ~24 MB
against a watcher that is first in line for the reaper. Exception: a short check or PR
screenshots of a branch use `next dev` first to save a full build (`browser-driving` skill). A backend answering `000` while
`lsof -nP -iTCP:<port> -sTCP:LISTEN` shows it bound is wedged, not dead — `kill -9`,
probe the database over raw TCP, then restart. A backend that hangs at `Waiting for
application startup` with no error is that TCP probe failing: a managed database often
allowlists only a few IPs, so off the VPN it blocks forever. Compare the machine's public IP
against the database firewall rules before suspecting the code.

**A process started without the project's run script can write to a live database.** A plain
`uvicorn` or a worker script skips the script's environment (for example a flag that turns
off writes). Without it, each start can write to the database that
the env file names, and that database can be live.

**Serve a backend with an env file under the env guard** (`env_read_guard.py` denies `grep`, `sed`,
Python and `uvicorn --env-file` on a `.env`): `set -a; . ./.env; set +a`, then export
the overrides (DB URLs to localhost), start `nohup … &`, and write `$!` to a literal path. A
variable in the same command after the source is denied.

**Kill the server you started by PID, never `pkill -f`.** `pkill -f "uvicorn app"` matched
three backends and killed two belonging to other sessions; their command lines carry no project name,
so I could not restart them. Record the PID at launch and kill that. A `--reload` parent leaves
a child holding the port, so confirm with `lsof -nP -iTCP:<port> -sTCP:LISTEN -t` that the port
is free rather than trusting the kill.

**Never reuse a backend on a default port that you did not start.** It belongs to another
session and can have another API key or config: the frontend gets "Invalid API key". Another
session can also take the port between your check and your start. Start your own backend on a
free port (`lsof` first, then bind at once) and point the frontend to it.

**Colima runs only on demand, at 2 CPU / 4 GiB** (`COLIMA_ONDEMAND_CPU` and `COLIMA_ONDEMAND_MEMORY_GB` override it for one `ensure`). The test Postgres (container `test-pg` by default; `COLIMA_ONDEMAND_CONTAINERS` overrides it) runs
in it. A Bash command that names it (`TEST_POSTGRES_URL`, a URL or `-p` with the test port,
`-m postgres`, `docker exec test-…`) gets the line `colima_ondemand.py ensure || exit 125` from the
heavy gate. **Before a serve against a local database, a serve whose env file points at the test database port,
a local Docker script, or other Docker work, run `~/.claude/hooks/colima_ondemand.py ensure`
yourself.** Run that `ensure` with a Bash `timeout` of 900000, or with `run_in_background`: a cold start can take
up to about 10 minutes. Each `ensure` keeps Colima up for at least 20 minutes, so run it again before
a long pause in which nothing connects to the database. The gate does not see a database in
`$DATABASE_URL`, in a heredoc body, or in a `pg_service.conf` service, and it adds the line to a bare
`export TEST_POSTGRES_URL=…`. In the first three cases, run `ensure` by hand.
It starts Colima (`--cpu 2 --memory 4`) and the test container, and waits until Postgres
answers. When less than 4 GB stays free, or at pressure level 4, it waits up to 2 minutes and then
exits 125: run it again later. Exit 125 with "busy" or "still starting" also means: run it again in a
minute. Do not use `colima start`, `colima stop` or a resize by hand. At 0.5 GiB, a serve against a
local database got Postgres OOM-killed; the tell is `pg_stat_activity` showing the same query
for minutes, or `the database system is in recovery mode`.

**Stale servers and an idle Colima stop by themselves.** `hooks/stale_serve_reaper.py` runs every 10
minutes (launchd `com.claude.stale-serve-reaper`; install `com.claude.stale-serve-reaper.plist` from
this skill folder). It stops a `next` or `uvicorn` server in a
`<repo>/.worktrees/` folder after 2 hours with no inbound connection, no growth of its log file (stdout or stderr to a file), and no
CPU rise over 3 times its idle level (at most 2 s per 10 minutes) (process age also over 2 hours). It stops only the listening server and its child processes,
never a parent, a shell or tmux, and never port 3000 or the default backend port. It stops Colima after 20 minutes with no
busy Postgres client (a client that is not `idle`, or was active in the last 20 minutes), no
connection to the test database port (checked only when it cannot count the clients), no command that names Postgres, no `docker exec` and no
other container. When it cannot read one of these, it does not stop. The log is
`~/.claude/state/stale-serve-reaper.log`; `stale_serve_reaper.py --dry-run` shows what it would stop.
Still stop your own server by PID when you are done.
Known limits: a server that writes a log line on its own (a scheduler, a health poll) never counts as
idle, so the reaper never stops it. A server with no log file (stdout to /dev/null, a pipe or a tmux
pane) and light use from its first run on can be stopped while a client still uses it, unless the
client keeps a connection open. Give a serve a log file: `nohup … > <scratchpad>/serve.log 2>&1 &`.
