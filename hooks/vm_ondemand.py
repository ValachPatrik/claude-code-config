#!/usr/bin/env python3
"""Run a container VM only on demand. CLI: ensure | idle-check [--dry-run].

`ensure` starts the VM and waits until the container engine answers; run it by hand before container work.
`idle-check` stops the VM after IDLE seconds with no running container and no `ensure`; stale_serve_reaper.py
runs it every 10 minutes. `needs_database_words` stays here for heavy_job_gate: it finds commands that use the
test database, which a VM or a native server hosts.
One lock serialises both: `ensure` holds it shared to use a running VM and exclusive to start one, a stop holds it
exclusive and checks for use again under it.
The commands come from the config section `vm_ondemand`; with no `start_command` the feature is off. Keys:
start_command, stop_command (lists; `{cpu}` and `{memory_gb}` fill in), status_command (exit 0 means running),
ready_command (exit 0 means the engine answers), list_command (prints one running container name per line),
cpu, memory_gb, port (the test database port; 0 means none), env_marker (a variable that names the test database),
db_clients (programs that take `-p PORT`), db_mark (a test-runner mark for tests that need the test database).
"""
import fcntl
import json
import os
import re
import shlex
import subprocess
import sys
import time
from contextlib import contextmanager

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import hooklib
try:
    import heavy_queue
except ImportError:
    heavy_queue = None

DEFAULTS = {
    "start_command": [], "stop_command": [], "status_command": [], "ready_command": [], "list_command": [],
    "cpu": "1", "memory_gb": "0.5", "port": 0,
    "env_marker": "TEST_DB_URL", "db_clients": [], "db_mark": "db",
}
START_FREE_MB = 1024
CRITICAL_PRESSURE = 4
IDLE = 20 * 60
MAX_GAP = 30 * 60
# ensure fits in a 600 s Bash timeout: lock and memory wait, start wait, engine wait.
WAIT, START_WAIT, READY_WAIT = 120, 240, 120
QUEUE_FAILURE = 125
INNER_MARK = re.compile(r"(?:^|[\s=\"'])-m\s*=?\s*(.+)")


def env_number(name, default):
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def cfg():
    return hooklib.load_config("vm_ondemand", DEFAULTS)


def command(key, **fill):
    """The configured command as an argument list with its placeholders filled in; empty when not set."""
    value = cfg().get(key)
    if not isinstance(value, list):
        return []
    fill = {"cpu": cpu(), "memory_gb": memory_gb(), **fill}
    return [str(word).format(**fill) for word in value]


def port():
    try:
        return int(os.environ.get("VM_ONDEMAND_PORT") or cfg()["port"])
    except (TypeError, ValueError):
        return 0


def cpu():
    return str(os.environ.get("VM_ONDEMAND_CPU") or cfg()["cpu"])


def memory_gb():
    return str(os.environ.get("VM_ONDEMAND_MEMORY_GB") or cfg()["memory_gb"])


def state_dir():
    path = os.environ.get("VM_ONDEMAND_STATE") or os.path.expanduser("~/.claude/state")
    os.makedirs(path, exist_ok=True)
    return path


def port_in_url(word):
    """host:PORT, user@host:PORT/db, or a conninfo/flag `port=PORT`; never the bare number."""
    return port() > 0 and bool(re.search(rf"(?:[:@]|\bport\s*=\s*){port()}(?!\d)", word))


def mark_expression(expr):
    expr = expr.strip().strip("'\"")
    mark = re.escape(cfg()["db_mark"])
    return bool(mark) and bool(re.search(rf"\b{mark}\b", expr)) and not re.search(rf"\bnot\s+{mark}\b", expr)


def mark_of(words, i):
    """The test-runner mark expression that word i gives, or None."""
    word = words[i]
    if word == "-m":
        return words[i + 1] if i + 1 < len(words) else None
    if word.startswith("-m") and not word.startswith("--"):
        return word[2:].lstrip("=")
    match = INNER_MARK.search(word)
    return match.group(1) if match else None


def needs_database_words(words):
    """True when one simple command uses the test database: its URL variable, a URL or port setting with its port,
    or a `-m <db_mark>` test mark (also inside PYTEST_ADDOPTS or addopts)."""
    marker, clients = cfg()["env_marker"], set(cfg()["db_clients"])
    program = next((os.path.basename(w) for w in words if not re.match(r"^[A-Za-z_]\w*=", w)), "")
    for i, word in enumerate(words):
        if (marker and marker in word) or port_in_url(word):
            return True
        if program in clients and port() > 0 and word in ("-p", "--port") and words[i + 1:i + 2] == [str(port())]:
            return True
        expr = mark_of(words, i)
        if expr is not None and mark_expression(expr):
            return True
    return False


def needs_database(text):
    try:
        words = shlex.split(text)
    except ValueError:
        words = text.split()
    return needs_database_words(words)


def log_path():
    return os.path.join(state_dir(), "vm-ondemand.log")


def log(message):
    try:
        path = log_path()
        if os.path.exists(path) and os.path.getsize(path) > env_number("VM_ONDEMAND_LOG_MAX", 1024 * 1024):
            os.replace(path, path + ".1")
        with open(path, "a") as handle:
            handle.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} pid {os.getpid()} {message}\n")
    except OSError:
        pass


def run(args, timeout=300):
    try:
        out = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as error:
        return 127, "", str(error)
    return out.returncode, out.stdout, out.stderr


def vm_status():
    """"Running" when the status command exits 0, "Stopped" for another exit code; None when it cannot run."""
    words = command("status_command")
    if not words:
        return None
    rc, _, _ = run(words, timeout=30)
    if rc == 127:
        return None
    return "Running" if rc == 0 else "Stopped"


@contextmanager
def lock(shared=False, deadline=None):
    """The start/stop lock; yields False when it is not free by the deadline (None: try once)."""
    fd = os.open(os.path.join(state_dir(), "vm-start.lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        got = False
        while True:
            try:
                fcntl.flock(fd, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
                got = True
                break
            except BlockingIOError:
                if deadline is None or time.time() >= deadline:
                    break
                time.sleep(0.1)
        yield got
    finally:
        os.close(fd)


@contextmanager
def start_lock(blocking):
    with lock(deadline=float("inf") if blocking else None) as got:
        yield got


def state_file():
    return os.path.join(state_dir(), "vm-ondemand.json")


@contextmanager
def state_update():
    fd = os.open(os.path.join(state_dir(), "vm-state.lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        state = read_state()
        yield state
        tmp = f"{state_file()}.{os.getpid()}.tmp"
        with open(tmp, "w") as handle:
            json.dump(state, handle)
        os.replace(tmp, state_file())
    finally:
        os.close(fd)


def read_state():
    try:
        with open(state_file()) as handle:
            state = json.load(handle)
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def mark_use(now=None):
    with state_update() as state:
        state["last_use"] = now or time.time()


def start_room():
    """(may start, why not) by the heavy queue's view of memory: pressure below critical, START_FREE_MB free."""
    if heavy_queue is None:
        return False, "heavy_queue.py does not import"
    try:
        _, pressure, free = heavy_queue.server_check()
    except Exception as error:  # a broken queue state must not start the VM blind
        return False, f"cannot read memory ({type(error).__name__})"
    if pressure is None or pressure >= CRITICAL_PRESSURE:
        return False, f"the memory pressure level is {pressure} (4 is critical)"
    if free < START_FREE_MB:
        return False, f"{free / 1024:.1f} GB stays free and the VM needs {START_FREE_MB / 1024:g} GB"
    return True, None


def fail(message):
    print(f"vm-ondemand: {message}", file=sys.stderr)
    log(f"fail: {message}")
    return QUEUE_FAILURE


def engine_ready():
    ready = command("ready_command")
    return vm_status() == "Running" and (not ready or run(ready, timeout=30)[0] == 0)


def wait_engine(seconds, poll):
    end = time.time() + seconds
    while True:
        if engine_ready():
            return True
        if time.time() >= end:
            return False
        time.sleep(poll)


def pid_alive(pid):
    if not isinstance(pid, int) or pid <= 1:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    rc, out, _ = run(["ps", "-o", "stat=", "-p", str(pid)], timeout=10)
    return rc == 0 and bool(out.strip()) and not out.strip().startswith("Z")


def start_time(pid):
    rc, out, _ = run(["ps", "-o", "lstart=", "-p", str(pid)], timeout=10)
    return " ".join(out.split()) if rc == 0 and out.strip() else None


def starter_running(state):
    """The PID of a start command that an earlier ensure spawned and that still runs, or None; a reused PID has
    another start time."""
    pid, started = state.get("start_pid"), state.get("start_time")
    if pid_alive(pid) and started and start_time(pid) == started:
        return pid
    return None


def clear_start():
    with state_update() as state:
        state.pop("start_pid", None)
        state.pop("start_time", None)


def spawn_start():
    """The start command in its own session, so a Bash timeout that kills ensure does not kill it half way."""
    size_cpu, size_gb = cpu(), memory_gb()
    words = command("start_command", cpu=size_cpu, memory_gb=size_gb)
    with open(log_path(), "a") as out:
        proc = subprocess.Popen(words, stdin=subprocess.DEVNULL,
                                stdout=out, stderr=out, start_new_session=True)
    with state_update() as state:
        state["start_pid"], state["start_time"] = proc.pid, start_time(proc.pid)
    log(f"{shlex.join(words)}: pid {proc.pid}")
    return proc


def ensure():
    poll = env_number("VM_ONDEMAND_POLL", 5)
    deadline = time.time() + env_number("VM_ONDEMAND_WAIT", WAIT)
    busy = "busy: another session starts or stops the VM now. Send the same command again in a minute."
    if not command("start_command"):
        print("vm-ondemand: no start_command in the config; the container VM feature is off.", file=sys.stderr)
        return 0
    mark_use()
    with lock(shared=True, deadline=deadline) as got:
        if not got:
            return fail(busy)
        if engine_ready():
            mark_use()
            return 0
    with lock(deadline=deadline) as got:
        if not got:
            return fail(busy)
        status = vm_status()
        if status is None:
            return fail("cannot read the VM status (status_command); the VM is not started. Ask the user.")
        if status != "Running":
            starter = starter_running(read_state())
            proc = None
            if starter is None:
                while True:
                    ok, why = start_room()
                    if ok:
                        break
                    if time.time() >= deadline:
                        return fail(f"the VM stays stopped: {why}. Wait for memory, or ask the user; then send the "
                                    "same command again.")
                    time.sleep(poll)
                print(f"vm-ondemand: starting the container VM ({cpu()} CPU, {memory_gb()} GiB).",
                      file=sys.stderr)
                proc = spawn_start()
                starter = proc.pid
            end = time.time() + env_number("VM_ONDEMAND_START_WAIT", START_WAIT)
            while vm_status() != "Running":
                if proc is not None and proc.poll() is not None and proc.returncode != 0:
                    clear_start()
                    return fail(f"the start command failed (exit {proc.returncode}); see {log_path()}.")
                if proc is None and not pid_alive(starter) and vm_status() != "Running":
                    clear_start()
                    return fail(f"the start command ended and the VM does not run; see {log_path()}.")
                if time.time() >= end:
                    return fail(f"the VM is still starting (pid {starter}). Send the same command again in a minute.")
                time.sleep(min(poll, 1.0))
            clear_start()
        mark_use()
        if wait_engine(env_number("VM_ONDEMAND_READY_WAIT", READY_WAIT), min(poll, 1.0)):
            return 0
    return fail("the container engine in the VM does not answer (ready_command). Check the VM, or ask the user.")


def use_reasons():
    """Why the VM counts as in use now; an empty list means idle. An unreadable container list counts as use."""
    words = command("list_command")
    if not words:
        return []
    rc, out, _ = run(words, timeout=60)
    if rc != 0:
        return [f"cannot list containers (exit {rc})"]
    names = out.split()
    return [f"container(s) run: {', '.join(names)}"] if names else []


def idle_start(state, now):
    """(start of the idle time, last_use clamped to now or None)."""
    idle_since, last_check, last_use = state.get("idle_since"), state.get("last_check"), state.get("last_use")
    if not isinstance(idle_since, (int, float)) or not isinstance(last_check, (int, float)) \
            or now - last_check > MAX_GAP:
        idle_since = now
    clamped = None
    if isinstance(last_use, (int, float)):
        if last_use > now:
            clamped = last_use = now
        idle_since = max(idle_since, last_use)
    return idle_since, clamped


def save_check(now, idle_since, clamped=None):
    with state_update() as state:
        state.update(idle_since=idle_since, last_check=now)
        if clamped is not None:
            state["last_use"] = clamped


def idle_check(now=None, dry_run=False):
    """Stop the VM when nothing used it for IDLE seconds of checks no more than MAX_GAP apart."""
    now = now or time.time()
    if not command("stop_command"):
        return "not configured"
    status = vm_status()
    if status is None:
        return "status unknown"
    if status != "Running":
        if not dry_run:
            save_check(now, None)
        return "not running"
    limit = env_number("VM_ONDEMAND_IDLE", IDLE)
    reasons = use_reasons()
    if reasons:
        if not dry_run:
            save_check(now, None)
        return "in use: " + "; ".join(reasons)
    idle_since, clamped = idle_start(read_state(), now)
    if now - idle_since < limit:
        if not dry_run:
            save_check(now, idle_since, clamped)
        return f"idle {int((now - idle_since) // 60)} min"
    if dry_run:
        return "would stop"
    with lock() as got:
        if not got:
            return "starting"
        reasons = use_reasons()
        if reasons:
            save_check(now, None)
            return "in use: " + "; ".join(reasons)
        idle_since, clamped = idle_start(read_state(), now)
        if now - idle_since < limit:
            save_check(now, idle_since, clamped)
            return f"idle {int((now - idle_since) // 60)} min"
        rc, _, err = run(command("stop_command"), timeout=300)
        log(f"VM stop after {int((now - idle_since) // 60)} min idle: rc {rc} {err.strip()[-200:]}")
        save_check(now, None)
    return "stopped" if rc == 0 else f"stop failed (exit {rc})"


def main(argv):
    if argv == ["ensure"]:
        try:
            return ensure()
        except Exception as error:  # a helper bug must not block the command; it fails on its own without the engine
            print(f"vm-ondemand: skipped ({type(error).__name__}: {error})", file=sys.stderr)
            return 0
    if argv[:1] == ["idle-check"] and set(argv[1:]) <= {"--dry-run"}:
        print(idle_check(dry_run="--dry-run" in argv))
        return 0
    print("usage: vm_ondemand.py ensure | idle-check [--dry-run]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
