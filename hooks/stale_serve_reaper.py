#!/usr/bin/env python3
"""Stop local dev servers in the worktrees of ~/repo (or STALE_REAPER_ROOTS) that nobody used for 1 hour and free their heavy-queue
leases, prune heavy-queue entries parked for over 6 hours, and stop the container VM when idle (vm_ondemand.py).
launchd runs it every 10 minutes. CLI: [--dry-run].
Config section `stale_serve_reaper`: server_patterns (regexes of server command lines), wrapper_patterns (regexes of
a parent dev command that stops with its server), protected_ports, not_server_programs.
"""
import fcntl
import json
import os
import re
import signal
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import vm_ondemand  # noqa: E402
import hooklib  # noqa: E402

HOME = os.path.expanduser("~")
DEFAULT_REPOS = (os.path.join(HOME, "repo"),)
PROTECTED_PORTS = {3000}
IDLE = 3600
MIN_AGE = 3600
GRACE = 10
MAX_GAP = 30 * 60
PARK_HOURS = 6
DEFAULTS = {
    "server_patterns": [r"\buvicorn", r"\bgunicorn", r"\bhypercorn", r"\bflask\s+run\b", r"\brunserver\b",
                        r"\brails\s+server\b", r"\bvite\b", r"\bwebpack(?:-dev-server|\s+serve)\b",
                        r"\bnext\s+(?:dev|start)\b", r"\bnext-server\b", r"next/dist/server/lib/start-server"],
    "wrapper_patterns": [r"\b(?:npm|yarn|bun)\s+(?:run\s+)?dev\b"],
    "protected_ports": [],
    "not_server_programs": ["ssh", "claude", "zsh", "bash", "sh", "dash", "login", "launchd"],
}
SHELLS_AND_MUXES = {"tmux", "screen", "fish", "ksh", "tcsh", "csh"}
LOG_MAX = 1024 * 1024
# A run counts as use when the tree's CPU rose by more than 3x its lowest 10-minute rise, within these bounds.
CPU_FLOOR, CPU_CAP = 0.05, 2.0
RUN_INTERVAL = 600
# `ps time` has 10 ms steps: a quiet run teaches this rate, never 0.
CPU_STEP = 0.01
# Only a run 5 to 20 minutes after the last one teaches the baseline; a sleep or a quick rerun would skew it.
LEARN_SPAN = (300, 1200)


def cfg():
    return hooklib.load_config("stale_serve_reaper", DEFAULTS)


def matches(key, command):
    return any(re.search(pattern, command) for pattern in cfg()[key])


def not_server():
    return set(cfg()["not_server_programs"])


def never_kill():
    return not_server() | SHELLS_AND_MUXES


def env_number(name, default):
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def roots():
    repos = os.environ.get("STALE_REAPER_ROOTS")
    repos = repos.split(":") if repos else DEFAULT_REPOS
    return [os.path.join(os.path.realpath(r), ".worktrees") + os.sep for r in repos if r]


def protected_ports():
    text = os.environ.get("STALE_REAPER_PROTECTED")
    ports = PROTECTED_PORTS | {int(p) for p in cfg()["protected_ports"] if str(p).isdigit()}
    if text is None:
        return ports
    return ports | {int(p) for p in text.split(",") if p.strip().isdigit()}


def state_dir():
    path = os.environ.get("STALE_REAPER_STATE_DIR") or os.path.join(HOME, ".claude", "state")
    os.makedirs(path, exist_ok=True)
    return path


def log(message):
    path = os.path.join(state_dir(), "stale-serve-reaper.log")
    if os.path.exists(path) and os.path.getsize(path) > env_number("STALE_REAPER_LOG_MAX", LOG_MAX):
        os.replace(path, path + ".1")
    with open(path, "a") as handle:
        handle.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n")


def run(args, timeout=60):
    try:
        out = subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=dict(os.environ, LC_ALL="C"))
    except (OSError, subprocess.SubprocessError) as error:
        return 127, "", str(error)
    return out.returncode, out.stdout, out.stderr


def program(command):
    words = command.split()
    return os.path.basename(words[0]).rstrip(":") if words else ""


def is_server(command):
    if not command.split() or program(command) in not_server():
        return False
    return matches("server_patterns", command)


def in_roots(path):
    if not path:
        return False
    real = os.path.realpath(path) + os.sep
    return any(real.startswith(root) for root in roots())


def command_in_roots(command):
    return any(word.startswith("/") and in_roots(word) for word in command.split())


def local_port(name):
    try:
        return int(name.split("->")[0].rsplit(":", 1)[1])
    except (IndexError, ValueError):
        return None


def lsof_bin():
    return os.environ.get("STALE_REAPER_LSOF") or "lsof"


def lsof_ports(state):
    """{pid: local ports} for TCP sockets in the given state, or None when lsof fails (exit 1 alone means none)."""
    rc, out, err = run([lsof_bin(), "-nP", "-iTCP", f"-sTCP:{state}", "-Fpn"])
    if rc not in (0, 1) or (rc == 1 and err.strip()):
        return None
    result, pid = {}, None
    for line in out.splitlines():
        if line.startswith("p") and line[1:].isdigit():
            pid = int(line[1:])
        elif line.startswith("n") and pid is not None:
            port = local_port(line[1:])
            if port is not None:
                result.setdefault(pid, set()).add(port)
    return result


def seconds(etime):
    """Seconds in a ps `etime` or `time` value: [[dd-]hh:]mm:ss[.cc]."""
    days, _, rest = etime.rpartition("-")
    total = 0.0
    for part in rest.split(":"):
        total = total * 60 + float(part)
    return total + (int(days) * 86400 if days else 0)


def ps_table():
    """{pid: (ppid, age in seconds, CPU seconds or None, command)}."""
    _, out, _ = run(["ps", "-axww", "-o", "pid=,ppid=,etime=,time=,command="])
    table = {}
    for line in out.splitlines():
        parts = line.split(None, 4)
        try:
            pid, ppid, age = int(parts[0]), int(parts[1]), seconds(parts[2])
        except (IndexError, ValueError):
            continue
        try:
            cpu = seconds(parts[3])
        except (IndexError, ValueError):
            cpu = None
        table[pid] = (ppid, age, cpu, parts[4] if len(parts) > 4 else "")
    return table


def start_time(pid):
    rc, out, _ = run(["ps", "-o", "lstart=", "-p", str(pid)])
    return " ".join(out.split()) if rc == 0 and out.strip() else None


def cwd_of(pid):
    _, out, _ = run(["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"])
    return next((line[1:] for line in out.splitlines() if line.startswith("n")), None)


def in_worktree(pid, command):
    return command_in_roots(command) or in_roots(cwd_of(pid))


def kill_set(root, table):
    """The server and its descendants; a shell or multiplexer below it, and its subtree, stay out."""
    children = {}
    for pid, row in table.items():
        children.setdefault(row[0], []).append(pid)
    found, todo = [], [root]
    while todo:
        pid = todo.pop()
        if pid in found or (pid != root and program(table[pid][3]) in never_kill()):
            continue
        found.append(pid)
        todo.extend(children.get(pid, []))
    return found


def cpu_threshold(lowest):
    if not isinstance(lowest, (int, float)):
        return CPU_CAP
    return min(CPU_CAP, max(CPU_FLOOR, 3 * lowest))


def cpu_step(rise, span, lowest):
    """(used, new lowest rate) for a CPU rise over span seconds; rates are CPU seconds per 10 min of wall time."""
    rate = rise * RUN_INTERVAL / max(span, 1.0)
    used = rate > cpu_threshold(lowest)
    if LEARN_SPAN[0] <= span <= LEARN_SPAN[1]:
        rate = max(rate, CPU_STEP)
        lowest = rate if not isinstance(lowest, (int, float)) else min(lowest, rate)
    return used, lowest


def worktree_of(pid, command):
    """The worktree folder of a process: from a path in its command, else from its cwd."""
    paths = [w for w in command.split() if w.startswith("/") and in_roots(w)] or [cwd_of(pid)]
    for path in paths:
        if not path:
            continue
        real = os.path.realpath(path) + os.sep
        for root in roots():
            if real.startswith(root):
                return root + real[len(root):].split(os.sep, 1)[0]
    return None


def log_sizes(pids):
    """{path: size} of the regular files on fd 1 and 2 of the pids, or None when lsof fails."""
    rc, out, err = run([lsof_bin(), "-a", "-p", ",".join(str(p) for p in pids), "-d", "1,2", "-Ftn"])
    if rc not in (0, 1) or (rc == 1 and err.strip()):
        return None
    sizes, kind = {}, None
    for line in out.splitlines():
        if line.startswith("t"):
            kind = line[1:]
        elif line.startswith("n") and kind == "REG":
            try:
                sizes[line[1:]] = os.path.getsize(line[1:])
            except OSError:
                pass
    return sizes


def tree_cpu(pids, table):
    values = [table[p][2] for p in pids if p in table]
    return None if not values or any(v is None for v in values) else round(sum(values), 2)


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    rc, out, _ = run(["ps", "-o", "stat=", "-p", str(pid)])
    return rc == 0 and bool(out.strip()) and not out.strip().startswith("Z")


def listeners_on(port):
    _, out, _ = run(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"])
    return out.split()


def stop(server):
    """SIGTERM the server tree, SIGKILL what is left after GRACE seconds, then check that its ports are free.
    False when it skipped the server."""
    pids = server["tree"]
    if start_time(server["pid"]) != server["start"]:
        log(f"skip pid {server['pid']}: its start time changed (a new process has the PID)")
        return False
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
    log(f"SIGTERM pids {pids} (port {server['ports_text']}, idle {server['idle_text']}): {server['command'][:160]}")
    end = time.time() + env_number("STALE_REAPER_GRACE", GRACE)
    while time.time() < end and any(alive(p) for p in pids):
        time.sleep(0.2)
    left = [p for p in pids if alive(p)]
    for pid in left:
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    if left:
        log(f"SIGKILL pids {left}")
        end = time.time() + 5
        while time.time() < end and any(alive(p) for p in left):
            time.sleep(0.2)
    for port in server["ports"]:
        holders = listeners_on(port)
        log(f"port {port} free" if not holders else f"port {port} still listened on by pids {holders}")
    return True


def scan(table, now, saved):
    """Every server in a worktree: its tree, ports, use and idle streak. Missing data counts as use."""
    listening, established = lsof_ports("LISTEN"), lsof_ports("ESTABLISHED")
    if not listening:
        return []
    used = None if established is None else set().union(set(), *established.values())
    protected = protected_ports()
    candidates = {pid for pid in listening if pid in table and pid != os.getpid() and is_server(table[pid][3])
                  and in_worktree(pid, table[pid][3])}
    found = {}
    for pid in sorted(candidates):
        root = pid
        while table[root][0] in candidates:
            root = table[root][0]
        parent = table[root][0]
        if parent in table and program(table[parent][3]) not in never_kill() \
                and matches("wrapper_patterns", table[parent][3]) \
                and worktree_of(parent, table[parent][3]) == worktree_of(root, table[root][3]) is not None:
            root = parent
        if root in found:
            continue
        start = start_time(root)
        if start is None:
            continue
        tree = kill_set(root, table)
        found[root] = {"pid": root, "start": start, "key": f"{root}:{start}", "age": table[root][1],
                       "command": table[root][3], "tree": tree,
                       "ports": set().union(*(listening.get(p, set()) for p in tree)), "cpu": tree_cpu(tree, table),
                       "logs": log_sizes(tree)}
    servers = []
    for server in found.values():
        server["protected"] = bool(server["ports"] & (protected | {vm_ondemand.port()} - {0}))
        old = saved.get(server["key"])
        old = old if isinstance(old, dict) else {}
        last_cpu, last_check, lowest = old.get("cpu"), old.get("last_check"), old.get("lowest")
        span = now - last_check if isinstance(last_check, (int, float)) else RUN_INTERVAL
        busy = server["cpu"] is None
        if not busy and isinstance(last_cpu, (int, float)):
            # A drop means a process of the tree ended (a --reload worker, a framework worker): use, and no lesson.
            busy = server["cpu"] < last_cpu
            if not busy:
                busy, lowest = cpu_step(server["cpu"] - last_cpu, span, lowest)
        server["lowest"] = lowest
        old_logs = old.get("logs") if isinstance(old.get("logs"), dict) else {}
        logged = server["logs"] is None or any(
            isinstance(old_logs.get(path), (int, float)) and size > old_logs[path]
            for path, size in server["logs"].items())
        server["used"] = used is None or bool(server["ports"] & used) or busy or logged
        idle_since = old.get("idle_since")
        if server["used"] or not isinstance(idle_since, (int, float)) or not isinstance(last_check, (int, float)) \
                or now - last_check > MAX_GAP:
            idle_since = now
        server["idle_since"] = idle_since
        server["idle"] = now - idle_since
        server["ports_text"] = ",".join(str(p) for p in sorted(server["ports"]))
        server["idle_text"] = f"{int(server['idle'] // 60)} min"
        server["stale"] = (not server["used"] and not server["protected"]
                           and server["idle"] >= env_number("STALE_REAPER_IDLE", IDLE)
                           and server["age"] >= env_number("STALE_REAPER_MIN_AGE", MIN_AGE))
        servers.append(server)
    return servers


def queue_script():
    return os.environ.get("STALE_REAPER_QUEUE") or os.path.join(os.path.dirname(os.path.realpath(__file__)),
                                                                 "heavy_queue.py")


def release_lease(server, table):
    """Free the heavy-queue lease of a stopped server: held by a pid of its tree or by the shell above it."""
    pids, pid = list(server["tree"]), table.get(server["pid"], (1,))[0]
    while pid > 1 and pid in table and pid not in pids:
        pids.append(pid)
        pid = table[pid][0]
    rc, out, err = run([sys.executable, queue_script(), "release", *map(str, pids)])
    if rc != 0:
        return [f"queue: release failed (exit {rc}): {err.strip()[-200:]}"]
    return [f"queue: {line}" for line in out.splitlines()]


def prune_queue(dry_run):
    queue = queue_script()
    args = [sys.executable, queue, "prune-parked"] + (["--dry-run"] if dry_run else []) + [str(PARK_HOURS)]
    rc, out, err = run(args)
    if rc == 2 and "prune-parked" not in err:
        return ["queue: heavy_queue.py has no prune-parked command yet; skipped"]
    if rc != 0:
        return [f"queue: prune-parked failed (exit {rc}): {err.strip()[-200:]}"]
    return [f"queue: {line}" for line in out.splitlines()]


def describe(server):
    if server["protected"]:
        verdict = "keep (protected port)"
    elif server["used"]:
        verdict = "keep (in use)"
    elif server["stale"]:
        verdict = "would stop"
    else:
        verdict = "keep"
    return (f"{verdict} pid {server['pid']} port {server['ports_text']}: idle {server['idle_text']}, age "
            f"{int(server['age'] // 3600)} h, tree {len(server['tree'])} pid(s): {server['command'][:120]}")


def reap(now=None, dry_run=False):
    now = now or time.time()
    state_path = os.path.join(state_dir(), "stale-serve-reaper.json")
    try:
        with open(state_path) as handle:
            saved = json.load(handle).get("servers", {})
    except (OSError, ValueError, AttributeError):
        saved = {}
    if not isinstance(saved, dict):
        saved = {}
    table = ps_table()
    servers = scan(table, now, saved)
    lines = [describe(s) for s in servers] if dry_run else []
    if not dry_run:
        for server in servers:
            if server["stale"]:
                if stop(server):
                    for line in release_lease(server, table):
                        log(line)
        keep = {s["key"]: {"idle_since": s["idle_since"], "last_check": now, "cpu": s["cpu"], "lowest": s["lowest"],
                           "logs": s["logs"]} for s in servers if not s["stale"]}
        tmp = f"{state_path}.{os.getpid()}.tmp"
        with open(tmp, "w") as handle:
            json.dump({"servers": keep}, handle)
        os.replace(tmp, state_path)
    queue_lines = prune_queue(dry_run)
    try:
        vm = vm_ondemand.idle_check(now=now, dry_run=dry_run)
    except Exception as error:  # a VM trouble must not stop the server cleanup
        vm = f"check failed ({type(error).__name__}: {error})"
    if dry_run:
        return lines + queue_lines + [f"vm: {vm}"]
    for line in queue_lines + [f"vm: {vm}"]:
        log(line)
    return []


def main(argv):
    if argv not in ([], ["--dry-run"]):
        print("usage: stale_serve_reaper.py [--dry-run]", file=sys.stderr)
        return 2
    dry_run = argv == ["--dry-run"]
    fd = os.open(os.path.join(state_dir(), "stale-serve-reaper.lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if not dry_run:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return 0
        for line in reap(dry_run=dry_run):
            print(line)
    finally:
        os.close(fd)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
