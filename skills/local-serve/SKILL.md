---
name: local-serve
description: "Use before starting, restarting or killing a local server (a dev server, an app server, a backend). Start with `nohup`, record the PID, and kill by that PID. Never `pkill -f`. Confirm with `lsof` that the port is free."
---

# Keeping a local serve alive

Read before starting, restarting or killing a local server.

A serve started as a harness background command gets reaped under memory pressure (exit
137/143). Start long-lived servers, and a frontend build for a branch serve, with `nohup … &`
instead. Serve the frontend from a
production build, not the dev server: it uses far less memory than a watcher, and the watcher is first in
line for the reaper. Exception: a short check or PR
screenshots of a branch use the dev server first to save a full build (`browser-driving` skill). A backend answering `000` while
`lsof -nP -iTCP:<port> -sTCP:LISTEN` shows it bound is wedged, not dead: `kill -9`,
probe the database over raw TCP, then restart. A backend that hangs at its startup
with no error is that TCP probe failing: a remote service may refuse every network but a few, so off the allowed network it blocks forever. Check the machine's network against that rule before suspecting the code.

**A process started without the project's run script can write to a live database.** A plain
server command or a worker script skips the script's environment (for example a flag that turns
off writes). Without it, each start can write to the database that
the env file names, and that database can be live.

**Serve a backend with an env file under the env guard** (`env_read_guard.py` denies `grep`, `sed`,
Python and a server `--env-file` flag on a `.env`): `set -a; . ./.env; set +a`, then export
the overrides (DB URLs to localhost), start `nohup … &`, and write `$!` to a literal path. A
variable in the same command after the source is denied.

**Kill the server you started by PID, never `pkill -f`.** `pkill -f "<server> app"` matched
three backends and killed two belonging to other sessions; their command lines carry no project name,
so I could not restart them. Record the PID at launch and kill that. A `--reload` parent leaves
a child holding the port, so confirm with `lsof -nP -iTCP:<port> -sTCP:LISTEN -t` that the port
is free rather than trusting the kill.

**Never reuse a backend on a default port that you did not start.** It belongs to another
session and can have another API key or config: the client gets an auth error. Another
session can also take the port between your check and your start. Start your own backend on a
free port (`lsof` first, then bind at once) and point the frontend to it.

**A test database or container VM that a hook manages comes from the config file.** The start
command, the stop command, the port and the probe command are set in `~/.claude/hooks/config.json`.
Without a config the feature is off. Before work that needs the container VM, run the start command
from the config yourself (Bash `timeout` 600000, or `run_in_background`: a cold start can be slow).
When memory is short, the start waits and then exits 125: run it again later. Do not start, stop or
resize the VM by hand. Never start an old container on the test database port.

**Stale servers and an idle container VM stop by themselves.** `hooks/stale_serve_reaper.py` runs every 10
minutes (launchd `com.claude.stale-serve-reaper`; install `com.claude.stale-serve-reaper.plist` from
this skill folder). It stops a dev server (its names come from the config) in a
`<repo>/.worktrees/` folder after 1 hour with no inbound connection, no growth of its log file (stdout or stderr to a file), and no
CPU rise over 3 times its idle level (at most 2 s per 10 minutes) (process age also over 1 hour). It stops only the listening server and its child processes,
never a parent, a shell or tmux, and never a protected port from the config. It stops the container VM after 20 minutes with no
running container. Database clients, sockets on the test database port and process names do not keep the VM up. When it cannot read the
containers, it does not stop. The log is
`~/.claude/state/stale-serve-reaper.log`; `stale_serve_reaper.py --dry-run` shows what it would stop.
Still stop your own server by PID when you are done.
Known limits: a server that writes a log line on its own (a scheduler, a health poll) never counts as
idle, so the reaper never stops it. A server with no log file (stdout to /dev/null, a pipe or a tmux
pane) and light use from its first run on can be stopped while a client still uses it, unless the
client keeps a connection open. Give a serve a log file: `nohup … > <scratchpad>/serve.log 2>&1 &`.
