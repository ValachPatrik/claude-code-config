#!/usr/bin/python3
"""Run the test Postgres VM (Colima) only on demand. CLI: ensure | idle-check [--dry-run].

`ensure` starts Colima and the test containers when a command needs Postgres; heavy_job_gate puts
`colima_ondemand.py ensure || exit 125` before such a command, and a serve against a local database runs it by
hand first. `idle-check` stops Colima after IDLE seconds without use; stale_serve_reaper.py runs it every 10 minutes.
One lock serialises both: `ensure` holds it shared to use a running VM and exclusive to start one, a stop holds it
exclusive and checks for use again under it.
"""
import fcntl
import json
import os
import re
import shlex
import socket
import struct
import subprocess
import sys
import time
from contextlib import contextmanager

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
try:
    import heavy_queue
except ImportError:
    heavy_queue = None

CPU = os.environ.get("COLIMA_ONDEMAND_CPU", "2")
MEMORY_GB = os.environ.get("COLIMA_ONDEMAND_MEMORY_GB", "4")
DEFAULT_PORT = 55432
START_FREE_MB = 1024
CRITICAL_PRESSURE = 4
IDLE = 20 * 60
MAX_GAP = 30 * 60
# ensure stays under the 600 s Bash timeout the gate sets: lock and memory wait, start wait, ready wait.
WAIT, START_WAIT, READY_WAIT = 120, 240, 120
QUEUE_FAILURE = 125
SSL_REQUEST = struct.pack("!ii", 8, 80877103)
ENV_MARKER = "TEST_POSTGRES_URL"
PG_CLIENTS = {"psql", "pg_dump", "pg_dumpall", "pg_restore", "pg_isready", "createdb", "dropdb", "pgcli"}
ENSURE_MARKER = re.compile(r"colima_ondemand\.py'?\s+ensure\b")
DOCKER_EXEC = re.compile(r"\bdocker\s+exec\b")
LOOSE_PG_MARK = re.compile(r"(?:^|[\s=\"'])-m\s*=?\s*['\"]?[^'\"\n]*\bpostgres\b")
INNER_MARK = re.compile(r"(?:^|[\s=\"'])-m\s*=?\s*(.+)")


def containers():
    """The test Postgres containers: COLIMA_ONDEMAND_CONTAINERS, comma separated; default `test-pg`."""
    return tuple(n.strip() for n in os.environ.get("COLIMA_ONDEMAND_CONTAINERS", "test-pg").split(",") if n.strip())


def client_query(window):
    """`busy|total` client backends; busy = not idle, or idle for less than `window` seconds."""
    return ('psql -U "$POSTGRES_USER" -d postgres -tAc "select count(*) filter (where coalesce(state, \'\') <> '
            f"'idle' or state_change > now() - make_interval(secs => {int(window)})), count(*) from pg_stat_activity "
            "where backend_type = 'client backend' and pid <> pg_backend_pid()\"")


def env_number(name, default):
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def port():
    return int(env_number("COLIMA_ONDEMAND_PORT", DEFAULT_PORT))


def colima_bin():
    return os.environ.get("COLIMA_ONDEMAND_COLIMA") or "colima"


def docker_bin():
    return os.environ.get("COLIMA_ONDEMAND_DOCKER") or "docker"


def lsof_bin():
    return os.environ.get("COLIMA_ONDEMAND_LSOF") or "lsof"


def state_dir():
    path = os.environ.get("COLIMA_ONDEMAND_STATE") or os.path.expanduser("~/.claude/state")
    os.makedirs(path, exist_ok=True)
    return path


def port_in_url(word):
    """host:PORT, user@host:PORT/db, or a conninfo/flag `port=PORT`; never the bare number."""
    return bool(re.search(rf"(?:[:@]|\bport\s*=\s*){port()}(?!\d)", word))


def mark_expression(expr):
    expr = expr.strip().strip("'\"")
    return bool(re.search(r"\bpostgres\b", expr)) and not re.search(r"\bnot\s+postgres\b", expr)


def mark_of(words, i):
    """The pytest mark expression that word i gives, or None."""
    word = words[i]
    if word == "-m":
        return words[i + 1] if i + 1 < len(words) else None
    if word.startswith("-m") and not word.startswith("--"):
        return word[2:].lstrip("=")
    match = INNER_MARK.search(word)
    return match.group(1) if match else None


def needs_postgres_words(words):
    """True when one simple command uses the test Postgres: its URL variable, a URL or port setting with its port,
    a pytest `-m postgres` mark (also inside PYTEST_ADDOPTS or addopts), or `docker exec` into a test container."""
    program = next((os.path.basename(w) for w in words if not re.match(r"^[A-Za-z_]\w*=", w)), "")
    for i, word in enumerate(words):
        if ENV_MARKER in word or port_in_url(word):
            return True
        if program in PG_CLIENTS and word in ("-p", "--port") and words[i + 1:i + 2] == [str(port())]:
            return True
        expr = mark_of(words, i)
        if expr is not None and mark_expression(expr):
            return True
    if program == "docker" and "exec" in words and any(w.startswith("test-") for w in words):
        return True
    return False


def needs_postgres(text):
    try:
        words = shlex.split(text)
    except ValueError:
        words = text.split()
    return needs_postgres_words(words)


def mentions_postgres(text):
    """A loose test for a process command line, where quotes are lost: too many matches only keep the VM up."""
    return (ENV_MARKER in text or port_in_url(text) or bool(LOOSE_PG_MARK.search(text))
            or bool(ENSURE_MARKER.search(text)) or bool(DOCKER_EXEC.search(text)))


def postgres_ready(at_port, timeout=2.0):
    """True when a Postgres server answers an SSLRequest; the ssh forward alone accepts and then closes."""
    try:
        with socket.create_connection(("127.0.0.1", at_port), timeout) as conn:
            conn.settimeout(timeout)
            conn.sendall(SSL_REQUEST)
            return conn.recv(1) in (b"S", b"N")
    except OSError:
        return False


def log_path():
    return os.path.join(state_dir(), "colima-ondemand.log")


def log(message):
    try:
        path = log_path()
        if os.path.exists(path) and os.path.getsize(path) > env_number("COLIMA_ONDEMAND_LOG_MAX", 1024 * 1024):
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


def colima_status():
    """"Running", "Stopped" or another Colima status of the default profile; None when unknown."""
    rc, out, _ = run([colima_bin(), "list", "--json"], timeout=30)
    if rc != 0:
        return None
    for line in out.splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict) and item.get("name") == "default":
            return item.get("status")
    return None


@contextmanager
def lock(shared=False, deadline=None):
    """The start/stop lock; yields False when it is not free by the deadline (None: try once)."""
    fd = os.open(os.path.join(state_dir(), "colima-start.lock"), os.O_RDWR | os.O_CREAT, 0o600)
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
    return os.path.join(state_dir(), "colima-ondemand.json")


@contextmanager
def state_update():
    fd = os.open(os.path.join(state_dir(), "colima-state.lock"), os.O_RDWR | os.O_CREAT, 0o600)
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
    print(f"colima-ondemand: {message}", file=sys.stderr)
    log(f"fail: {message}")
    return QUEUE_FAILURE


def wait_ready(at_port, seconds, poll):
    end = time.time() + seconds
    while True:
        if postgres_ready(at_port):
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
    """The PID of a `colima start` that an earlier ensure spawned and that still runs, or None; a reused PID has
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
    """`colima start` in its own session, so a Bash timeout that kills ensure does not kill it half way."""
    with open(log_path(), "a") as out:
        proc = subprocess.Popen([colima_bin(), "start", "--cpu", CPU, "--memory", MEMORY_GB], stdin=subprocess.DEVNULL,
                                stdout=out, stderr=out, start_new_session=True)
    with state_update() as state:
        state["start_pid"], state["start_time"] = proc.pid, start_time(proc.pid)
    log(f"colima start --cpu {CPU} --memory {MEMORY_GB}: pid {proc.pid}")
    return proc


def existing_containers():
    rc, out, _ = run([docker_bin(), "ps", "-a", "--format", "{{.Names}}"], timeout=60)
    names = set(out.split()) if rc == 0 else set()
    return [c for c in containers() if c in names]


def ensure():
    at_port, poll = port(), env_number("COLIMA_ONDEMAND_POLL", 5)
    deadline = time.time() + env_number("COLIMA_ONDEMAND_WAIT", WAIT)
    busy = "busy: another session starts or stops Colima now. Send the same command again in a minute."
    mark_use()
    with lock(shared=True, deadline=deadline) as got:
        if not got:
            return fail(busy)
        if postgres_ready(at_port):
            mark_use()
            return 0
    with lock(deadline=deadline) as got:
        if not got:
            return fail(busy)
        if postgres_ready(at_port):
            mark_use()
            return 0
        status = colima_status()
        if status is None:
            return fail("cannot read `colima list --json`; Colima is not started. Ask the user.")
        if status != "Running":
            starter = starter_running(read_state())
            proc = None
            if starter is None:
                while True:
                    ok, why = start_room()
                    if ok:
                        break
                    if time.time() >= deadline:
                        return fail(f"Colima stays stopped: {why}. Wait for memory, or ask the user; then send the "
                                    "same command again.")
                    time.sleep(poll)
                print(f"colima-ondemand: starting Colima ({CPU} CPU, {MEMORY_GB} GiB) for the test Postgres.",
                      file=sys.stderr)
                proc = spawn_start()
                starter = proc.pid
            end = time.time() + env_number("COLIMA_ONDEMAND_START_WAIT", START_WAIT)
            while colima_status() != "Running":
                if proc is not None and proc.poll() is not None and proc.returncode != 0:
                    clear_start()
                    return fail(f"`colima start` failed (exit {proc.returncode}); see {log_path()}.")
                if proc is None and not pid_alive(starter) and colima_status() != "Running":
                    clear_start()
                    return fail(f"`colima start` ended and Colima does not run; see {log_path()}.")
                if time.time() >= end:
                    return fail(f"Colima is still starting (pid {starter}). Send the same command again in a minute.")
                time.sleep(min(poll, 1.0))
            clear_start()
        containers = existing_containers()
        if not containers:
            return fail(f"none of {', '.join(containers())} exists in Colima. Ask the user.")
        rc, _, err = run([docker_bin(), "start", *containers], timeout=60)
        log(f"docker start {' '.join(containers)}: rc {rc} {err.strip()[-200:]}")
        mark_use()
        if wait_ready(at_port, env_number("COLIMA_ONDEMAND_READY_WAIT", READY_WAIT), min(poll, 1.0)):
            return 0
    return fail(f"Postgres on 127.0.0.1:{at_port} does not answer. Check `colima status` and "
                f"`docker ps -a`, or ask the user.")


def process_lines():
    """The process list as `pid command` lines, or None when it cannot be read."""
    seam = os.environ.get("COLIMA_ONDEMAND_PS_FILE")
    if seam is not None:
        try:
            with open(seam) as handle:
                return handle.read().splitlines()
        except OSError:
            return None
    rc, out, _ = run(["ps", "-axww", "-o", "pid=,command="], timeout=30)
    return out.splitlines() if rc == 0 and out.strip() else None


def connection_reasons():
    """lsof exit 1 with no message means no socket: the forward listens only while a container listens. The
    container check then decides, and it counts as use when docker does not answer."""
    rc, out, err = run([lsof_bin(), "-nP", f"-iTCP:{port()}", "-FT"], timeout=30)
    if rc not in (0, 1) or (rc == 1 and err.strip()):
        return [f"cannot read the sockets of port {port()} (lsof exit {rc})"]
    states = [line[4:] for line in out.splitlines() if line.startswith("TST=")]
    return [f"connection to port {port()}"] if "ESTABLISHED" in states else []


def container_reasons():
    """(reasons, True when every running test container gave a client count)."""
    rc, out, _ = run([docker_bin(), "ps", "--format", "{{.Names}}"], timeout=60)
    if rc != 0:
        return [f"cannot list containers (docker exit {rc})"], False
    names = out.split()
    reasons = []
    others = [n for n in names if n not in containers()]
    if others:
        reasons.append(f"other container(s) run: {', '.join(others)}")
    query = client_query(env_number("COLIMA_ONDEMAND_IDLE", IDLE))
    ours = [n for n in containers() if n in names]
    counted = bool(ours)
    for name in ours:
        rc, out, _ = run([docker_bin(), "exec", name, "sh", "-c", query], timeout=60)
        try:
            busy = int(out.strip().split("|")[0]) if rc == 0 and out.strip().count("|") == 1 else None
        except ValueError:
            busy = None
        if busy is None:
            counted = False
            reasons.append(f"cannot count the clients of {name} (exit {rc})")
        elif busy:
            reasons.append(f"{busy} busy client(s) on {name}")
    return reasons, counted


def use_reasons():
    """Why the test Postgres counts as in use now; an empty list means idle. Missing data counts as use."""
    reasons = []
    own = {os.getpid(), os.getppid()}
    lines = process_lines()
    if lines is None:
        reasons.append("cannot read the process list")
    for line in lines or []:
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and parts[0].isdigit() and int(parts[0]) not in own and mentions_postgres(parts[1]):
            reasons.append(f"pid {parts[0]} names Postgres")
            break
    containers, counted = container_reasons()
    # Pooled or leaked connections hold a socket for hours; a readable client count replaces the socket signal.
    sockets = [r for r in connection_reasons() if not (counted and r.startswith("connection to port"))]
    return reasons + sockets + containers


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
    """Stop Colima when nothing used it for IDLE seconds of checks no more than MAX_GAP apart."""
    now = now or time.time()
    status = colima_status()
    if status is None:
        return "status unknown"
    if status != "Running":
        if not dry_run:
            save_check(now, None)
        return "not running"
    limit = env_number("COLIMA_ONDEMAND_IDLE", IDLE)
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
        rc, _, err = run([colima_bin(), "stop"], timeout=300)
        log(f"colima stop after {int((now - idle_since) // 60)} min idle: rc {rc} {err.strip()[-200:]}")
        save_check(now, None)
    return "stopped" if rc == 0 else f"stop failed (exit {rc})"


def main(argv):
    if argv == ["ensure"]:
        try:
            return ensure()
        except Exception as error:  # a helper bug must not block the command; it fails on its own without Postgres
            print(f"colima-ondemand: skipped ({type(error).__name__}: {error})", file=sys.stderr)
            return 0
    if argv[:1] == ["idle-check"] and set(argv[1:]) <= {"--dry-run"}:
        print(idle_check(dry_run="--dry-run" in argv))
        return 0
    print("usage: colima_ondemand.py ensure | idle-check [--dry-run]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
