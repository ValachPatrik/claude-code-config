#!/usr/bin/env python3
"""Fair memory queue for heavy jobs. CLI: wait <job>, status, urgent [session], normal [session], prune-parked,
release <pid>...

heavy_job_gate.py imports admit, rank and the enqueue functions, so the gate and `wait` use one rule.
The gate puts `heavy_queue.py wait q-N || exit 125` before the command; `wait` holds the place, then a
detached watcher follows the calling shell and frees the place when it ends.
"""
import ctypes
import fcntl
import json
import os
import re
import select
import signal
import statistics
import struct
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from functools import lru_cache

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import hooklib  # noqa: E402

GB = 1024
DEFAULT_TOTAL_MB = 16 * GB
RESERVE_MB = 2 * GB
MAX_JOB_MB = 12 * GB
SERVER_FREE_MB = 2 * GB
MAX_CORES = 12
URGENT_MAX_RUNNING = 2
CLAIM_TTL = 30
RETRY_AFTER = 5
RESERVATION_TTL = 300
EXPIRED_WAIT = 60
QUEUE_ERROR_GRACE = 30
LEARN_RUNS = 3
BACKFILL_HEAD_WAIT = 15 * 60
URGENT_TTL = 3 * 3600
BUDGET_TTL = 2
HISTORY_RUNS = 5
HISTORY_KEEP = 20
PEAK_MARGIN = 1.1
NORMAL_PRESSURE = 1
MAX_LIGHT = 3
CRITICAL_PRESSURE = 4
NICE_STEP = 5
QUEUE_FAILURE = 125
LIMIT_MARGIN = 15
SUBAGENT_LIMIT = 600
MIN_SUBAGENT_WAIT = 60
PARK_SUBAGENT = 300
PARK_RESERVATION = 24 * 3600
SERVER_DUR = 3600
SERVER_MIN_RUN = 60
MAIN_REPO_TTL = 30
MAIN_REPO_MAX = 256
MAIN_REPO_CACHE = {}
MAIN_REPO_LOCK = threading.Lock()
ACTIVE = ("running", "reserved")
STATES = ("waiting", "reserved", "running", "parked")
JOB_ID = re.compile(r"^[ql]-\d{1,12}$")
WAIT_ID = re.compile(r"^q-\d{1,12}$")
QUOTED_OR_WORD = r"(?:\"[^\"]*\"|'[^']*'|(?:\\.|[^\s\\])+)"
ENV_VALUE = re.compile(rf"(?<![-\w])([A-Za-z_]\w*)={QUOTED_OR_WORD}")
SECRET_FLAG = re.compile(rf"(?<!\S)(--?[\w-]*(?:pass|token|secret|key|auth|cred|url|dsn)[\w-]*)(=|\s+){QUOTED_OR_WORD}", re.I)
URL_CREDENTIALS = re.compile(r"(\w+://)[^\s/@]+@")
AUTH_HEADER = re.compile(r"\b(Bearer|Basic)\s+\S+", re.I)
CWD_MARKER = re.compile(r"&& pwd -P >\| (\S+)\s*\Z")
# kind -> [peak MB, duration s, cores]; estimates until one run of the signature is measured. The config section
# "heavy_queue" can set a value per kind, or per repo with a marker folder: "repo_peaks" is a list of
# {"marker": folder inside the repo, "kind": kind, "peak": [peak, duration, cores]}.
CONFIG = hooklib.load_config("heavy_queue", {"start_peaks": {}, "repo_peaks": []})
FIRST_RUN = {"test": (1500, 300, 2), "build": (1500, 240, 1), "typecheck": (1500, 300, 1), "container": (500, 300, 1),
             "server": (1000, 3600, 1), **{k: tuple(v) for k, v in CONFIG["start_peaks"].items()}}
OTHER = (1500, 300, 1)


class Broken(Exception):
    pass


class QueueError(Exception):
    pass


class Stop(Exception):
    pass


def home():
    path = os.environ.get("HEAVY_QUEUE_HOME") or os.path.expanduser("~/Library/Caches/heavy-queue")
    os.makedirs(path, mode=0o700, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def env_number(name, default):
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def detected_total_mb():
    """Physical memory in MB from `sysctl -n hw.memsize`; DEFAULT_TOTAL_MB when it cannot be read."""
    try:
        out = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=5)
        return int(out.stdout.strip()) // (1024 * 1024) if out.returncode == 0 else DEFAULT_TOTAL_MB
    except (OSError, ValueError, subprocess.SubprocessError):
        return DEFAULT_TOTAL_MB


def total_mb():
    return int(env_number("HEAVY_QUEUE_TOTAL_MB", detected_total_mb()))


def budget_mb():
    return total_mb() - RESERVE_MB


def poll_seconds():
    return env_number("HEAVY_QUEUE_POLL", 2.0)


def mask(text):
    text = SECRET_FLAG.sub(r"\1\2***", text)
    text = ENV_VALUE.sub(r"\1=***", text)
    text = URL_CREDENTIALS.sub(r"\1***@", text)
    return AUTH_HEADER.sub(r"\1 ***", text)


def private_write(file, text):
    tmp = f"{file}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(text)
    os.replace(tmp, file)


@contextmanager
def locked(path, timeout=None):
    fd = os.open(os.path.join(path, "lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        end = None if timeout is None else time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | (0 if end is None else fcntl.LOCK_NB))
                break
            except BlockingIOError:
                if time.monotonic() > end:
                    raise QueueError("the queue lock is busy")
                time.sleep(0.01)
        yield
    finally:
        os.close(fd)


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def valid_job(e):
    return (isinstance(e, dict) and isinstance(e.get("id"), str) and bool(JOB_ID.match(e["id"]))
            and e.get("state") in STATES and isinstance(e.get("session"), str)
            and all(is_number(e.get(k)) for k in ("peak", "dur", "cores", "created"))
            and (e.get("pid") is None or (isinstance(e["pid"], int) and not isinstance(e["pid"], bool)))
            and all(e.get(k) is None or is_number(e[k]) for k in ("started", "claimed", "until", "measured"))
            and all(e.get(k) is None or isinstance(e[k], str) for k in ("start", "label", "key", "sig", "kind")))


def valid_state(state):
    return (isinstance(state, dict) and isinstance(state.get("next"), int) and not isinstance(state["next"], bool)
            and isinstance(state.get("jobs"), list) and isinstance(state.get("urgent"), dict)
            and all(isinstance(k, str) and is_number(v) for k, v in state["urgent"].items())
            and all(valid_job(e) for e in state["jobs"]))


def load_state(path):
    file = os.path.join(path, "state.json")
    try:
        with open(file) as handle:
            text = handle.read()
    except FileNotFoundError:
        return {"next": 1000 + int(time.time() * 1000) % 10 ** 9, "jobs": [], "urgent": {}}
    try:
        state = json.loads(text)
    except ValueError:
        state = None
    if not valid_state(state):
        os.replace(file, f"{file}.broken-{int(time.time())}")
        raise Broken(f"{file} does not parse or has a wrong shape; moved aside")
    return state


def save_state(path, state):
    private_write(os.path.join(path, "state.json"), json.dumps(state))


def cpu_seconds(text):
    total = 0.0
    for part in text.split(":"):
        total = total * 60 + float(part)
    return total


def ps_text(args):
    try:
        out = subprocess.run(["ps", *args], capture_output=True, text=True, timeout=5,
                             env=dict(os.environ, LC_ALL="C"))
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout if out.returncode == 0 else None


RUSAGE_INFO_V2 = 2
PHYS_FOOTPRINT_OFFSET = 72  # struct rusage_info_v2: ri_uuid[16], then 7 uint64 fields before ri_phys_footprint


@lru_cache(maxsize=1)
def libproc():
    try:
        return ctypes.CDLL("/usr/lib/libproc.dylib")
    except OSError:
        return None


def footprints(pids):
    """{pid: phys_footprint KB} (with compressed pages), all in one process; a pid that cannot be read is left out."""
    seam = os.environ.get("HEAVY_QUEUE_FOOTPRINT_FILE")
    if seam is not None:
        try:
            with open(seam) as handle:
                pairs = [line.split() for line in handle]
            return {int(p[0]): int(p[1]) for p in pairs if len(p) == 2}
        except (OSError, ValueError):
            return {}
    lib = libproc()
    if lib is None:
        return {}
    buf, got = ctypes.create_string_buffer(512), {}
    for pid in pids:
        if lib.proc_pid_rusage(pid, RUSAGE_INFO_V2, buf) == 0:
            got[pid] = struct.unpack_from("<Q", buf.raw, PHYS_FOOTPRINT_OFFSET)[0] // 1024
    return got


def ps_rows():
    """(pid, ppid, rss KB, cpu s, pgid, start, footprint KB or None) for every process, or None."""
    seam = os.environ.get("HEAVY_QUEUE_PS_FILE")
    if seam is not None:
        try:
            with open(seam) as handle:
                text = handle.read()
        except OSError:
            return None
    else:
        text = ps_text(["-axo", "pid=,ppid=,pgid=,rss=,time=,lstart="])
        if text is None:
            return None
    rows = []
    for line in text.splitlines():
        parts = line.split()
        try:
            if len(parts) == 4:
                rows.append((int(parts[0]), int(parts[1]), int(parts[2]), cpu_seconds(parts[3]), int(parts[0]), None))
            elif len(parts) >= 5:
                rows.append((int(parts[0]), int(parts[1]), int(parts[3]), cpu_seconds(parts[4]), int(parts[2]),
                             " ".join(parts[5:]) or None))
        except ValueError:
            continue
    if not rows:
        return None
    if seam is None or os.environ.get("HEAVY_QUEUE_FOOTPRINT_FILE") is not None:
        found = footprints([r[0] for r in rows])
    else:
        found = {}
    return [r + (found.get(r[0]),) for r in rows]


def process_start(pid):
    text = ps_text(["-o", "lstart=", "-p", str(pid)])
    return " ".join(text.split()) or None if text else None


def process_command(pid):
    text = ps_text(["-ww", "-o", "command=", "-p", str(pid)])
    return text.rstrip("\n") if text else ""


def pressure_level():
    seam = os.environ.get("HEAVY_QUEUE_PRESSURE")
    try:
        if seam is not None:
            return int(seam)
        out = subprocess.run(["sysctl", "-n", "kern.memorystatus_vm_pressure_level"], capture_output=True, text=True,
                             timeout=5)
        return int(out.stdout) if out.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


VM_PAGES = {"anonymous": "Anonymous pages", "purgeable": "Pages purgeable", "wired": "Pages wired down",
            "compressor": "Pages occupied by compressor"}


def vm_used_mb():
    """Activity Monitor's Memory Used from `vm_stat`: (anonymous - purgeable) + wired + compressor, in MB, or None."""
    seam = os.environ.get("HEAVY_QUEUE_VM_STAT_FILE")
    try:
        if seam is not None:
            with open(seam) as handle:
                text = handle.read()
        else:
            out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=5, env=dict(os.environ, LC_ALL="C"))
            if out.returncode != 0:
                return None
            text = out.stdout
    except (OSError, subprocess.SubprocessError):
        return None
    page = re.search(r"page size of (\d+) bytes", text)
    pages = {}
    for name, label in VM_PAGES.items():
        match = re.search(rf"^{re.escape(label)}:\s+(\d+)\.", text, re.M)
        if match is None:
            return None
        pages[name] = int(match.group(1))
    if page is None:
        return None
    used = pages["anonymous"] - pages["purgeable"] + pages["wired"] + pages["compressor"]
    return used * int(page.group(1)) / 2 ** 20


def budget_view(path, now):
    """(process rows, pressure level, snapshot time, used MB) from the shared budget file, refreshed after BUDGET_TTL."""
    file = os.path.join(path, "budget.json")
    try:
        with open(file) as handle:
            cached = json.load(handle)
        if 0 <= now - cached["at"] <= BUDGET_TTL:
            return [tuple(r) for r in cached["rows"]], cached["pressure"], cached["at"], cached["used"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    rows, pressure, used = ps_rows(), pressure_level(), vm_used_mb()
    if rows is None or pressure is None or used is None:
        raise QueueError("cannot read the process list, the memory pressure level or vm_stat")
    private_write(file, json.dumps({"at": now, "rows": rows, "pressure": pressure, "used": used}))
    return rows, pressure, now, used


def alive(e, rows, at):
    """The entry's process lives; a newer full process list with another start time shows a reused PID."""
    pid = e.get("pid")
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    if e.get("start") and rows and at >= (e.get("claimed") or 0) and any(r[5] for r in rows):
        match = next((r for r in rows if r[0] == pid), None)
        if match is None or (match[5] and match[5] != e["start"]):
            return False
    return True


def group_lives(e, rows):
    """A server lease outlives its shell while the shell's process group has members: the watcher moves it there."""
    group = e.get("group") if e.get("server") else None
    return bool(group) and (rows is None or any(r[4] == group and r[0] != group for r in rows))


def cleanup(state, now, rows=None, at=0.0):
    keep = []
    for e in state["jobs"]:
        if e["state"] == "parked":
            if now > (e.get("until") or 0):
                continue
        elif e.get("pid"):
            if not alive(e, rows, at) and not group_lives(e, rows):
                continue
        elif e["id"].startswith("l-"):
            if now - e.get("created", 0) > CLAIM_TTL:
                continue
        elif e["state"] == "reserved":
            if now - e.get("created", 0) > RESERVATION_TTL:
                if e.get("server"):
                    continue
                e.update(state="parked", until=now + PARK_RESERVATION, expired=True)
        elif now - e.get("created", 0) > CLAIM_TTL:
            e.update(state="parked", until=now + PARK_RESERVATION)
        keep.append(e)
    state["jobs"] = keep
    state["urgent"] = {s: t for s, t in state["urgent"].items() if now - t <= URGENT_TTL}


def tree_pids(rows, root):
    children = {}
    for r in rows:
        children.setdefault(r[1], []).append(r[0])
    known = {r[0] for r in rows}
    found, todo = set(), [root] if root in known else []
    while todo:
        pid = todo.pop()
        if pid in found:
            continue
        found.add(pid)
        todo.extend(children.get(pid, []))
    return found


def tree_rss(rows, root):
    pids = tree_pids(rows, root)
    return sum(r[2] for r in rows if r[0] in pids)


def mem_kb(r):
    # RSS where the footprint is missing: another user's process, or a row from an older budget.json.
    return r[6] if len(r) > 6 and r[6] is not None else r[2]


def tree_mem(rows, root):
    """KB the process tree uses: footprints, which count compressed pages that RSS leaves out."""
    pids = tree_pids(rows, root)
    return sum(mem_kb(r) for r in rows if r[0] in pids)


def contributions(entries, rows, used):
    """(used MB outside the running queue jobs, {job id: MB it counts for}). Their sum is the used memory, plus
    what each running job can still grow into, plus the peak of each reservation."""
    queue_pids, tree_mb = set(), {}
    for e in entries:
        if e.get("pid") and e["state"] == "running":
            pids = tree_pids(rows, e["pid"])
            queue_pids |= pids
            tree_mb[e["id"]] = sum(mem_kb(r) for r in rows if r[0] in pids) / 1024
    outside = max(0, used - sum(mem_kb(r) for r in rows if r[0] in queue_pids) / 1024)
    counted = {}
    for e in entries:
        if e["state"] == "running":
            counted[e["id"]] = max(e["peak"], tree_mb.get(e["id"], 0))
        elif e["state"] == "reserved":
            counted[e["id"]] = e["peak"]
    return outside, counted


def committed_mb(entries, rows, used):
    outside, counted = contributions(entries, rows, used)
    return outside + sum(counted.values())


def too_large(job):
    return job.get("measured", job["peak"]) > MAX_JOB_MB


def active_of(entries):
    return [e for e in entries if e["state"] in ACTIVE]


def jobs_of(entries):
    """Active entries without the server leases: a lease counts for memory and cores, not as a running job."""
    return [e for e in active_of(entries) if not e.get("server")]


def hard_blocked(job, entries, urgent):
    active = [e for e in jobs_of(entries) if e is not job]
    if job["session"] in urgent and sum(e["session"] == job["session"] for e in active) >= URGENT_MAX_RUNNING:
        return True
    return job.get("excl") == "container" and any(e.get("excl") == "container" for e in active)


def rank(entries, urgent):
    """Waiting jobs in start order: urgent sessions, then fewest running jobs, then longest wait."""
    queues = {}
    for e in sorted((e for e in entries if e["state"] == "waiting"), key=lambda e: e.get("created", 0)):
        queues.setdefault(e["session"], []).append(e)
    counts = {}
    for e in active_of(entries):
        counts[e["session"]] = counts.get(e["session"], 0) + 1

    def key(session):
        if session in urgent:
            return 0, urgent[session], 0, 0
        return 1, 0, counts.get(session, 0), queues[session][0].get("created", 0)

    order = []
    while queues:
        session = min(queues, key=key)
        order.append(queues[session].pop(0))
        counts[session] = counts.get(session, 0) + 1
        if not queues[session]:
            del queues[session]
    return order


def misfit(job, active, committed):
    """Why the job does not fit beside the active jobs, or None."""
    if committed + job["peak"] > budget_mb():
        return "budget"
    if sum(e.get("cores", 1) for e in active) + job.get("cores", 1) > MAX_CORES:
        return "cores"
    jobs = jobs_of(active)
    if any(e.get("excl") == "all" for e in jobs) or (job.get("excl") == "all" and jobs):
        return "exclusive"
    return None


def fits(job, active, committed):
    return misfit(job, active, committed) is None


def expected_end(e, now):
    return max(now, (e.get("started") or now) + e.get("dur", 0))


def fit_time(job, active, outside, counted, now):
    """Expected time when job fits, if running jobs end on time and nothing else starts."""
    remaining = list(active)
    if fits(job, remaining, outside + sum(counted.get(e["id"], 0) for e in remaining)):
        return now
    for e in sorted(active, key=lambda e: expected_end(e, now)):
        remaining.remove(e)
        if not remaining or fits(job, remaining, outside + sum(counted.get(r["id"], 0) for r in remaining)):
            return expected_end(e, now)
    return now


def decide(job, entries, rows, used, pressure, now, urgent):
    """(start now, as a backfill, why it waits or None) for a waiting job."""
    if pressure is None or pressure >= CRITICAL_PRESSURE:
        return False, False, "critical"
    if too_large(job):
        return False, False, "too_large"
    if hard_blocked(job, entries, urgent):
        return False, False, "held"
    ranked = [e for e in rank(entries, urgent) if not hard_blocked(e, entries, urgent)]
    if not any(e["id"] == job["id"] for e in ranked):
        return False, False, "order"
    head = ranked[0]
    active = [e for e in active_of(entries) if e["id"] != job["id"]]
    if pressure > NORMAL_PRESSURE:
        if head["id"] == job["id"] and not jobs_of(active):
            return True, False, None
        return False, False, "pressure"
    outside, counted = contributions(entries, rows, used)
    why = misfit(job, active, outside + sum(counted.get(e["id"], 0) for e in active))
    if head["id"] == job["id"]:
        return (True, False, None) if why is None or not jobs_of(active) else (False, False, why)
    if why is not None:
        return False, False, why
    if now - head.get("created", now) > BACKFILL_HEAD_WAIT:
        return False, False, "order"
    if any(e["state"] == "waiting" and e["session"] == job["session"] and e["id"] != job["id"]
           and e.get("created", 0) < job.get("created", 0) for e in entries):
        return False, False, "order"
    if now + job.get("dur", 0) <= fit_time(head, active, outside, counted, now):
        return True, True, None
    return False, False, "order"


def admit(job, entries, rows, used, pressure, now, urgent):
    """(start now, as a backfill) for a waiting job."""
    return decide(job, entries, rows, used, pressure, now, urgent)[:2]


def wait_reason(job, entries, rows, used, pressure, now, urgent):
    return decide(job, entries, rows, used, pressure, now, urgent)[2]


def position_eta(job, entries, rows, used, now, urgent):
    ranked = rank(entries, urgent)
    index = next((i for i, e in enumerate(ranked) if e["id"] == job["id"]), len(ranked))
    active = active_of(entries)
    outside, counted = contributions(entries, rows, used)
    eta = fit_time(job, active, outside, counted, now) - now + sum(e.get("dur", 0) for e in ranked[:index])
    return index + 1, eta


def first_run(kind, repo):
    match = next((r for r in CONFIG["repo_peaks"] if r.get("kind") == kind and repo and os.path.isdir(os.path.join(repo, r["marker"]))), None)
    peak, dur, cores = tuple(match["peak"]) if match else FIRST_RUN.get(kind, OTHER)
    return {"peak": peak, "dur": dur, "cores": cores, "fixed": kind == "container"}


def read_history(path):
    runs = []
    try:
        with open(os.path.join(path, "history.jsonl")) as handle:
            for line in handle:
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                if isinstance(item, dict):
                    runs.append(item)
    except OSError:
        pass
    return runs


def record_history(path, record):
    record = dict(record, sig=mask(str(record.get("sig"))))
    runs = read_history(path) + [record]
    counts, kept = {}, []
    for item in reversed(runs):
        sig = item.get("sig")
        counts[sig] = counts.get(sig, 0) + 1
        if counts[sig] <= HISTORY_KEEP:
            kept.append(item)
    private_write(os.path.join(path, "history.jsonl"), "".join(json.dumps(item) + "\n" for item in reversed(kept)))


def expected(history, sig, defaults, family=None):
    """The size for sig from its runs; with none, from the runs whose family(sig) matches family(sig)."""
    good = [h for h in history if h.get("rc", 0) == 0 and all(is_number(h.get(k, 0)) for k in ("peak", "dur", "cpu"))]
    runs = [h for h in good if h.get("sig") == sig]
    if not runs and family is not None:
        runs = [h for h in good if family(str(h.get("sig"))) == family(sig)]
    start = {k: defaults[k] for k in ("peak", "dur", "cores")}
    start["measured"] = start["peak"]
    if not runs or defaults.get("fixed"):
        return start
    learned_from = len(runs)
    runs = runs[-HISTORY_RUNS:]
    durations = [max(h.get("dur", 0), 0.001) for h in runs]
    measured = max(h.get("peak", 0) for h in runs)
    learned = {"peak": round(measured * PEAK_MARGIN), "measured": measured, "dur": statistics.median(durations),
               "cores": max(1.0, round(statistics.median(h.get("cpu", 0) / d for h, d in zip(runs, durations)), 1))}
    if learned_from < LEARN_RUNS:
        return {k: max(learned[k], start[k]) for k in learned}
    return learned


def find_repo(cwd):
    path = os.path.realpath(cwd) if cwd else None
    while path and path != os.path.dirname(path):
        if os.path.exists(os.path.join(path, ".git")):
            return path
        path = os.path.dirname(path)
    return None


def main_repo(repo):
    """main_repo_uncached(repo), kept MAIN_REPO_TTL seconds in a cache of at most MAIN_REPO_MAX entries."""
    now = time.monotonic()
    with MAIN_REPO_LOCK:
        hit = MAIN_REPO_CACHE.get(repo)
        if hit and 0 <= now - hit[0] < MAIN_REPO_TTL:
            return hit[1]
    value = main_repo_uncached(repo)
    with MAIN_REPO_LOCK:
        MAIN_REPO_CACHE.pop(repo, None)
        while len(MAIN_REPO_CACHE) >= MAIN_REPO_MAX:
            MAIN_REPO_CACHE.pop(next(iter(MAIN_REPO_CACHE)))
        MAIN_REPO_CACHE[repo] = (now, value)
    return value


def main_repo_uncached(repo):
    """The main checkout of a repo path, so that its linked worktrees share history; a removed worktree under
    <root>/.worktrees/<name> maps to <root>."""
    if not repo:
        return None
    if not os.path.exists(repo):
        match = re.match(r"^(.+)/\.worktrees/[^/]+$", repo)
        if not match or not os.path.exists(match.group(1)):
            return repo
        repo = match.group(1)
    try:
        with open(os.path.join(repo, ".git")) as handle:
            gitdir = handle.read().split("gitdir:", 1)[1].strip()
    except (OSError, IndexError):
        return repo
    gitdir = os.path.join(repo, gitdir)
    try:
        with open(os.path.join(gitdir, "commondir")) as handle:
            common = os.path.realpath(os.path.join(gitdir, handle.read().strip()))
    except OSError:
        return repo
    return os.path.dirname(common) if os.path.basename(common) == ".git" else common


def family(sig):
    """(kind, main repo, scope) of a signature, for the fallback to runs of other targets or worktrees."""
    parts = sig.split("|")
    return (parts[0], main_repo(parts[1]) or "", parts[2]) if len(parts) >= 3 else None


def describe(info, path):
    """A new entry for the gate's job info: signature, expected size, exclusivity."""
    kinds = info["kinds"]
    repo = info.get("repo")
    targets = " ".join(sorted(info.get("targets") or []))
    sig = mask(f"{'+'.join(kinds)}|{main_repo(repo) or ''}|{info.get('scope', 'suite')}|{info.get('app') or ''}|"
               f"{targets}")
    defaults = [first_run(k, repo) for k in kinds]
    merged = {"peak": max(d["peak"] for d in defaults), "dur": sum(d["dur"] for d in defaults),
              "cores": max(d["cores"] for d in defaults), "fixed": kinds == ["container"]}
    job = expected(read_history(path), sig, merged, family)
    excl = "all" if "exclusive" in kinds else "container" if "container" in kinds else None
    return {"session": info.get("session") or "unknown", "agent": bool(info.get("agent")), "kind": "+".join(kinds),
            "sig": sig, "excl": excl, "label": mask(info.get("label", ""))[:80], "limit": info.get("limit"),
            "fg": bool(info.get("fg")), **job}


def find(state, job_id):
    return next((e for e in state["jobs"] if e["id"] == job_id), None)


def enqueue(info, key, now=None, lock_timeout=2):
    """Called by the gate: reserve a place or queue the job, under one lock. A parked entry of the same
    session and command comes back with its id and its wait time, and so does an entry that no wait
    process claimed in RETRY_AFTER s (another hook denied that call)."""
    path, now = home(), now or time.time()
    with locked(path, lock_timeout):
        state = load_state(path)
        rows, pressure, at, used = budget_view(path, now)
        cleanup(state, now, rows, at)
        session = info.get("session") or "unknown"
        job = next((e for e in state["jobs"] if e.get("key") == key and e["session"] == session
                    and (e["state"] == "parked" or (e["state"] in ("waiting", "reserved") and not e.get("pid")
                                                    and not e.get("server")
                                                    and now - e.get("created", now) >= RETRY_AFTER))), None)
        if job:
            created = max(job["created"], now - PARK_SUBAGENT) if job["state"] == "parked" else now
            job.update(state="waiting", pid=None, start=None, until=None, expired=None,
                       created=created, limit=info.get("limit"),
                       agent=bool(info.get("agent")), fg=bool(info.get("fg")), label=mask(info.get("label", ""))[:80])
        else:
            job = {"id": f"q-{state['next']}", "state": "waiting", "created": now, "queued": now, "pid": None,
                   "started": None, "key": key, **describe(info, path)}
            state["next"] += 1
            state["jobs"].append(job)
        result = {"id": job["id"], "admitted": False, "too_large": too_large(job), "peak": job["peak"],
                  "dur": job["dur"], "position": 0, "eta": 0,
                  "urgent": [s for s in state["urgent"] if s != job["session"]]}
        if result["too_large"]:
            job.update(state="parked", until=now + PARK_RESERVATION)
        else:
            ok, backfill = admit(job, state["jobs"], rows, used, pressure, now, state["urgent"])
            if ok:
                job.update(state="reserved", backfill=backfill)
                result["admitted"] = True
            else:
                result["position"], result["eta"] = position_eta(job, state["jobs"], rows, used, now, state["urgent"])
        save_state(path, state)
    return result


def job_of(job_id, session, key, lock_timeout=2):
    """The entry of this session with this id and command key, or None."""
    path = home()
    with locked(path, lock_timeout):
        state = load_state(path)
    return next((e for e in state["jobs"] if e["id"] == job_id and e["session"] == session and e.get("key") == key),
                None)


def reserve_light(info, now=None, lock_timeout=2):
    """Called by the gate for named test files: True (a short reservation) at normal pressure with a free light slot."""
    path, now = home(), now or time.time()
    with locked(path, lock_timeout):
        state = load_state(path)
        rows, pressure, at, used = budget_view(path, now)
        cleanup(state, now, rows, at)
        job = {"id": f"l-{state['next']}", "state": "waiting", "created": now, "pid": None, "started": None,
               **describe(info, path)}
        active = sum(1 for e in state["jobs"] if e["id"].startswith("l-"))
        free = total_mb() - used - lease_headroom(state["jobs"], rows)
        ok = pressure is not None and pressure < CRITICAL_PRESSURE and active < MAX_LIGHT \
            and free >= job["peak"] + SERVER_FREE_MB
        if ok:
            job["state"] = "reserved"
            state["jobs"].append(job)
            state["next"] += 1
        save_state(path, state)
    return ok


def lease_headroom(entries, rows):
    """MB that running server leases may still grow by: their peak minus what their trees use now."""
    return sum(max(0, e["peak"] - tree_mem(rows, e["pid"]) / 1024) for e in entries
               if e.get("server") and e["state"] in ACTIVE and e.get("pid"))


def server_rule(entries, rows, used, pressure):
    """(allowed, free MB): calm pressure and 2 GB that the used memory and the queue entries leave free."""
    free = total_mb() - committed_mb(entries, rows, used)
    calm = pressure <= NORMAL_PRESSURE or (pressure < CRITICAL_PRESSURE and not jobs_of(entries))
    return calm and free >= SERVER_FREE_MB, free


def pane_check(now=None):
    """(pressure level, available MB) for a pane: total memory minus used, ignoring job peaks and reservations."""
    _, pressure, _, used = budget_view(home(), now or time.time())
    return pressure, total_mb() - used


def server_check(now=None, lock_timeout=2):
    """(allowed, pressure level, free MB) for a server: the server rule, without a lease."""
    path, now = home(), now or time.time()
    with locked(path, lock_timeout):
        state = load_state(path)
        rows, pressure, at, used = budget_view(path, now)
        cleanup(state, now, rows, at)
        save_state(path, state)
    allowed, free = server_rule(state["jobs"], rows, used, pressure)
    return allowed, pressure, free


def lease_server(info, key, now=None, lock_timeout=2):
    """Called by the gate for a server: under one lock, the server rule and, when it allows, a reserved lease that
    `wait` claims. The lease holds the server's expected peak until its processes end."""
    path, now = home(), now or time.time()
    with locked(path, lock_timeout):
        state = load_state(path)
        rows, pressure, at, used = budget_view(path, now)
        cleanup(state, now, rows, at)
        session = info.get("session") or "unknown"
        state["jobs"] = [e for e in state["jobs"] if not (e.get("server") and not e.get("pid") and e.get("key") == key
                                                          and e["session"] == session)]
        allowed, free = server_rule(state["jobs"], rows, used, pressure)
        job_id = None
        if allowed:
            job = {"id": f"q-{state['next']}", "state": "reserved", "created": now, "queued": now, "pid": None,
                   "started": None, "key": key, **describe(dict(info, scope="server"), path)}
            job.update(server=True, dur=max(job["dur"], SERVER_DUR), limit=None)
            job_id = job["id"]
            state["next"] += 1
            state["jobs"].append(job)
        save_state(path, state)
    return {"allowed": allowed, "pressure": pressure, "free": free, "id": job_id}


def release(pids, lock_timeout=2):
    """Remove the server leases held by these pids; the reaper calls it after it stops a server. Returns their ids."""
    path = home()
    with locked(path, lock_timeout):
        state = load_state(path)
        gone = [e["id"] for e in state["jobs"] if e.get("server") and e.get("pid") in pids]
        state["jobs"] = [e for e in state["jobs"] if e["id"] not in gone]
        save_state(path, state)
    return gone


def fail(message):
    print(f"heavy-queue: {message}", file=sys.stderr)
    return QUEUE_FAILURE


def leave(path, job_id, pid):
    with locked(path):
        state = load_state(path)
        state["jobs"] = [e for e in state["jobs"] if not (e["id"] == job_id and e.get("pid") == pid)]
        save_state(path, state)


def nice_target(current, urgent):
    return None if urgent else min(20, current + NICE_STEP)


def subagent_deadline(job, begin):
    return begin + max(env_number("HEAVY_QUEUE_MIN_WAIT", MIN_SUBAGENT_WAIT),
                       job["limit"] - LIMIT_MARGIN - job.get("dur", 0))


def cwd_marker(command_line):
    """The file that the Bash tool's shell writes only after the command succeeded, or None."""
    match = CWD_MARKER.search(command_line or "")
    return match.group(1) if match else None


def marker_ok(marker, since):
    """True: the command succeeded; False: it failed; None: unknown."""
    if marker is None:
        return None
    try:
        return os.path.getmtime(marker) >= since - 1
    except OSError:
        return False


def count_wait(job, why, now):
    """Add the time since the last check to the reason the job waited for."""
    old = job.get("blocked") if isinstance(job.get("blocked"), dict) else {}
    blocked = {k: v for k, v in old.items() if isinstance(k, str) and is_number(v)}
    seen = job.get("seen") if is_number(job.get("seen")) else None
    if why and seen is not None and now > seen:
        blocked[why] = blocked.get(why, 0) + now - seen
    job.update(blocked=blocked, seen=now)


def start_view(entries, rows, used, pressure):
    return {"pressure": pressure, "outside": round(contributions(entries, rows, used)[0])}


def cmd_wait(job_id):
    if not WAIT_ID.match(job_id):
        return fail(f"{job_id!r} is not a queue job id.")
    path, shell = home(), os.getppid()
    start = process_start(shell)
    if not start:
        return fail("cannot read the calling shell.")
    own_session = os.environ.get("CLAUDE_CODE_SESSION_ID")
    flags = {"sig": None, "in_lock": False}

    def on_signal(signum, _frame):
        flags["sig"] = signum
        if not flags["in_lock"]:
            raise Stop()

    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, on_signal)

    @contextmanager
    def queue_lock():
        with locked(path):
            flags["in_lock"] = True
            try:
                yield
            finally:
                flags["in_lock"] = False
        if flags["sig"] is not None:
            raise Stop()

    begin, claimed, job, urgent, expired, failing = time.time(), False, None, False, False, None
    try:
        while True:
            try:
                rows, pressure, at, used = budget_view(path, time.time())
                failing = None
            except QueueError:
                failing = failing or time.time()
                if time.time() - failing > QUEUE_ERROR_GRACE:
                    raise
                time.sleep(poll_seconds())
                continue
            with queue_lock():
                state = load_state(path)
                now = time.time()
                cleanup(state, now, rows, at)
                job = find(state, job_id)
                if not claimed:
                    if job is None:
                        save_state(path, state)
                        return fail(f"job {job_id} is unknown or already ended. Send the command again.")
                    if job["session"] != (own_session or "unknown"):
                        return fail(f"job {job_id} belongs to another session.")
                    if job.get("pid") == shell and job["state"] == "running":
                        return 0
                    if job.get("pid"):
                        return fail(f"job {job_id} already runs in another shell.")
                    count_wait(job, "parked", now)
                    job.update(pid=shell, start=start, claimed=now, **({"group": shell} if job.get("server") else {}))
                    expired = bool(job.get("expired")) and job.get("fg") and not job.get("limit")
                    if job["state"] == "parked":
                        job.update(state="waiting", until=None, expired=None)
                    elif job["state"] == "reserved":
                        job.update(state="running", started=now, **start_view(state["jobs"], rows, used, pressure))
                    claimed = True
                elif job is None or job.get("pid") != shell:
                    save_state(path, state)
                    return fail(f"job {job_id} left the queue. Send the command again.")
                if too_large(job):
                    state["jobs"].remove(job)
                    save_state(path, state)
                    return fail(f"Too large for this laptop (needs {job.get('measured', job['peak']) / GB:.1f} GB): "
                                "ask the user.")
                if job["state"] == "waiting":
                    ok, backfill, why = decide(job, state["jobs"], rows, used, pressure, now, state["urgent"])
                    count_wait(job, why, now)
                    if ok:
                        job.update(state="running", started=now, backfill=backfill,
                                   **start_view(state["jobs"], rows, used, pressure))
                    elif expired and now >= begin + env_number("HEAVY_QUEUE_EXPIRED_WAIT", EXPIRED_WAIT):
                        job.update(state="parked", pid=None, start=None, until=now + PARK_RESERVATION, expired=True)
                        save_state(path, state)
                        return fail("Place expired; send the same command again.")
                    elif job.get("limit") and now >= subagent_deadline(job, begin):
                        position, _ = position_eta(job, state["jobs"], rows, used, now, state["urgent"])
                        job.update(state="parked", pid=None, start=None, until=now + PARK_SUBAGENT)
                        save_state(path, state)
                        return fail(f"Still queued at position {position}; send the same command again.")
                save_state(path, state)
                urgent = job["session"] in state["urgent"]
            if job["state"] == "running":
                break
            if os.getppid() != shell:
                leave(path, job_id, shell)
                return QUEUE_FAILURE
            time.sleep(poll_seconds())
    except Stop:
        try:
            leave(path, job_id, shell)
        except (Broken, QueueError, OSError):
            pass
        return 128 + flags["sig"]
    except (Broken, QueueError, OSError) as error:
        try:
            leave(path, job_id, shell)
        except (Broken, QueueError, OSError):
            pass
        return fail(str(error))
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, signal.SIG_DFL)
    spawn_watcher(path, job, shell, start, cwd_marker(process_command(shell)))
    if job.get("server"):
        return 0
    try:
        target = nice_target(os.getpriority(os.PRIO_PROCESS, shell), urgent)
        if target is not None:
            os.setpriority(os.PRIO_PROCESS, shell, target)
    except OSError:
        pass
    return 0


def spawn_watcher(path, job, shell, start, marker):
    sys.stdout.flush()
    sys.stderr.flush()
    child = os.fork()
    if child:
        os.waitpid(child, 0)
        return
    try:
        os.setsid()
        if os.fork():
            os._exit(0)
        null = os.open(os.devnull, os.O_RDWR)
        for fd in (0, 1, 2):
            os.dup2(null, fd)
        os.closerange(3, 65536)
        watch(path, job, shell, start, marker)
    except BaseException:
        pass
    os._exit(0)


class Wakeup:
    """Wakes on the shell's exit and on each write in the marker's folder, so the marker is seen before
    the caller deletes it."""

    def __init__(self, shell, marker, since):
        self.marker, self.since, self.ok = marker, since, None if marker is None else False
        self.kq = select.kqueue()
        try:
            self.kq.control([select.kevent(shell, select.KQ_FILTER_PROC, select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
                                           select.KQ_NOTE_EXIT)], 0, 0)
        except OSError:
            pass
        if marker:
            try:
                fd = os.open(os.path.dirname(marker) or ".", os.O_RDONLY)
                self.kq.control([select.kevent(fd, select.KQ_FILTER_VNODE, select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                                               select.KQ_NOTE_WRITE)], 0, 0)
            except OSError:
                pass
        self.check()
        self.ended = threading.Event()
        threading.Thread(target=self.listen, daemon=True).start()

    def check(self):
        if self.marker and marker_ok(self.marker, self.since):
            self.ok = True

    def listen(self):
        # A thread of its own: the sampler's `ps` must not delay the look at the marker.
        try:
            while True:
                events = self.kq.control(None, 8, None)
                self.check()
                if any(e.filter == select.KQ_FILTER_PROC for e in events):
                    self.ended.set()
        except OSError:
            pass

    def wait(self, timeout):
        """True when the shell ended before the timeout."""
        if self.ended.wait(timeout):
            self.ended.clear()
            return True
        return False


def survivor(rows, group):
    """(pid, start) of the largest process tree left in the shell's process group, or (None, None)."""
    members = {r[0]: r for r in rows if r[4] == group and r[0] != group}
    tops = [r for r in members.values() if r[1] not in members]
    if not tops:
        return None, None
    top = max(tops, key=lambda r: (tree_rss(rows, r[0]), -r[0]))
    return top[0], top[5]


def move_lease(path, job_id, old, new, start):
    """Give the lease to a new pid; False when the entry left the queue (the reaper released it)."""
    with locked(path):
        state = load_state(path)
        e = next((e for e in state["jobs"] if e["id"] == job_id and e.get("pid") == old), None)
        if e is None:
            return False
        e.update(pid=new, start=start)
        save_state(path, state)
    return True


def watch(path, job, shell, start, marker):
    """Follow the shell's process tree until it ends, then free the place and record the size. A server lease
    moves to what the server left in the shell's process group (a `nohup ... &`) and ends with it."""
    began, poll = time.time(), poll_seconds()
    wakeup = Wakeup(shell, marker, began)
    peak_kb, cpu, samples = 0, 0.0, 0
    root, root_start = shell, start
    while True:
        ended = wakeup.wait(poll)
        rows = ps_rows() or []
        if not alive({"pid": root, "start": root_start, "claimed": 0}, rows, time.time()):
            new, new_start = survivor(rows, shell) if job.get("server") else (None, None)
            if new is None or not move_lease(path, job["id"], root, new, new_start):
                break
            root, root_start, ended = new, new_start, False
        tree = tree_pids(rows, root)
        if tree and not ended:
            peak_kb = max(peak_kb, sum(mem_kb(r) for r in rows if r[0] in tree))
            cpu = max(cpu, sum(r[3] for r in rows if r[0] in tree))
            samples += 1
    wakeup.check()
    lived = time.time() - began >= SERVER_MIN_RUN
    with locked(path):
        state = load_state(path)
        state["jobs"] = [e for e in state["jobs"] if not (e["id"] == job["id"] and e.get("pid") == root)]
        save_state(path, state)
        if samples and (wakeup.ok or (job.get("server") and lived)):
            queued, started = job.get("queued", job.get("created")), job.get("started")
            record_history(path, {"sig": job.get("sig"), "peak": round(peak_kb / 1024), "dur": round(time.time() - began, 1),
                                  "cpu": round(cpu, 1), "rc": 0, "end": time.time(), "backfill": bool(job.get("backfill")),
                                  "queued": queued, "started": started,
                                  "wait": round(started - queued, 1) if is_number(queued) and is_number(started) else None,
                                  "blocked": {k: round(v, 1) for k, v in (job.get("blocked") or {}).items()},
                                  "pressure": job.get("pressure"),
                                  "outside": job.get("outside")})


def minutes(seconds):
    n = max(1, round(seconds / 60))
    return f"about {n} minute{'' if n == 1 else 's'} (estimate)"


def cmd_status():
    path, now = home(), time.time()
    with locked(path):
        state = load_state(path)
        rows, pressure, at, used = budget_view(path, now)
        cleanup(state, now, rows, at)
        save_state(path, state)
    entries, urgent = state["jobs"], state["urgent"]
    committed = committed_mb(entries, rows, used)
    print(f"Used {used / GB:.1f} GB (Activity Monitor), available {(total_mb() - used) / GB:.1f} GB, committed "
          f"{committed / GB:.1f} GB of {budget_mb() / GB:.1f} GB. Pressure level {pressure} (1 is normal, 4 is critical).")
    ranked = rank(entries, urgent)
    for e in active_of(entries):
        elapsed = now - (e.get("started") or e.get("created", now))
        note = " OVERRUN (backfill, over 2x its expected time)" if e.get("backfill") and elapsed > 2 * e.get("dur", 0) else ""
        print(f"{e['id']}  {e['state']}  session {e['session'][:8]}  {e.get('kind', '')}  {e['peak'] / GB:.1f} GB  "
              f"{round(elapsed / 60)} min of {minutes(e.get('dur', 0))}{note}  {mask(e.get('label', ''))}")
    for i, e in enumerate(ranked, 1):
        _, eta = position_eta(e, entries, rows, used, now, urgent)
        flag = " urgent" if e["session"] in urgent else ""
        print(f"{e['id']}  waiting  rank {i}  session {e['session'][:8]}{flag}  {e.get('kind', '')}  "
              f"{e['peak'] / GB:.1f} GB  starts in {minutes(eta)}  {mask(e.get('label', ''))}")
    for e in entries:
        if e["state"] == "parked":
            print(f"{e['id']}  parked until a new call  session {e['session'][:8]}  {mask(e.get('label', ''))}")
    sessions = sorted({e["session"] for e in entries} | set(urgent))
    for s in sessions:
        mark = f"  urgent, ends in {round((URGENT_TTL - (now - urgent[s])) / 60)} min" if s in urgent else ""
        print(f"session {s}  {sum(e['session'] == s for e in entries)} job(s){mark}")
    if not entries:
        print("No queue jobs.")
    return 0


def resolve_session(state, prefix):
    own = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if not prefix:
        return own
    if prefix == own:
        return own
    known = {e["session"] for e in state["jobs"]} | set(state["urgent"])
    matches = [s for s in known if s.startswith(prefix)]
    if len(matches) == 1:
        return matches[0]
    if not matches and len(prefix) >= 36:
        return prefix
    return None


def cmd_mark(prefix, urgent):
    path, now = home(), time.time()
    with locked(path):
        state = load_state(path)
        cleanup(state, now)
        session = resolve_session(state, prefix)
        own = os.environ.get("CLAUDE_CODE_SESSION_ID")
        if own and session != own:
            print("heavy-queue: a Claude session can mark only its own session. Ask the user to run it in a terminal.",
                  file=sys.stderr)
            return 2
        if not session:
            print("heavy-queue: name one session (a unique prefix from `status`), or run it inside a Claude session.",
                  file=sys.stderr)
            return 2
        if urgent:
            state["urgent"].setdefault(session, now)
        else:
            state["urgent"].pop(session, None)
        save_state(path, state)
    print(f"Session {session} is {'urgent for 3 hours' if urgent else 'normal'}.")
    return 0


def prune_parked(max_age, now=None, dry_run=False):
    """Remove entries parked by a reservation timeout more than max_age seconds ago; a subagent park ends by itself."""
    path, now = home(), now or time.time()
    with locked(path):
        state = load_state(path)
        cleanup(state, now)
        old = [e for e in state["jobs"] if e["state"] == "parked" and is_number(e.get("until"))
               and e["until"] - now > PARK_SUBAGENT and now - (e["until"] - PARK_RESERVATION) > max_age]
        if old and not dry_run:
            state["jobs"] = [e for e in state["jobs"] if e not in old]
            save_state(path, state)
    return old


def cmd_prune(args):
    dry_run = "--dry-run" in args
    rest = [a for a in args if a != "--dry-run"]
    try:
        hours = float(rest[0]) if rest else 6.0
    except ValueError:
        hours = -1.0
    if len(rest) > 1 or hours < 0:
        print("usage: heavy_queue.py prune-parked [--dry-run] [hours]", file=sys.stderr)
        return 2
    for e in prune_parked(hours * 3600, dry_run=dry_run):
        print(f"{'would prune' if dry_run else 'pruned'} {e['id']}  session {e['session'][:8]}  {mask(e.get('label', ''))}")
    return 0


def main(argv):
    if len(argv) == 2 and argv[0] == "wait":
        return cmd_wait(argv[1])
    if argv == ["status"]:
        return cmd_status()
    if argv[:1] in (["urgent"], ["normal"]) and len(argv) <= 2:
        return cmd_mark(argv[1] if len(argv) == 2 else None, argv[0] == "urgent")
    if argv[:1] == ["prune-parked"]:
        return cmd_prune(argv[1:])
    if argv[:1] == ["release"] and len(argv) > 1 and all(a.isdigit() for a in argv[1:]):
        for job_id in release({int(a) for a in argv[1:]}):
            print(f"released {job_id}")
        return 0
    print("usage: heavy_queue.py wait <job> | status | urgent [session] | normal [session] | prune-parked [--dry-run] [hours]"
          " | release <pid>...", file=sys.stderr)
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception as error:  # a queue bug must never print a traceback into the agent's command output
        sys.exit(fail(f"{type(error).__name__}: {error}"))
