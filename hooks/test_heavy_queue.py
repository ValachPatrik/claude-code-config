import json
import os
import re
import select
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import heavy_queue as q  # noqa: E402

SCRIPT = os.path.join(HERE, "heavy_queue.py")
GB = 1024
# Copied verbatim from `ps -o command= -p $$` inside a Bash tool call (Claude Code, 2026-11-22).
REAL_SHELL_ARGV = ("/bin/zsh -c source /Users/example/.claude/shell-snapshots/snapshot-zsh-1795350580778-9yxzx4.sh "
                   "2>/dev/null || true && \\builtin setopt NO_EXTENDED_GLOB NO_BARE_GLOB_QUAL NO_BRACE_CCL "
                   "NO_MAGIC_EQUAL_SUBST NO_EQUALS 2>/dev/null || true && { \\builtin unalias -- 'which'; \\builtin "
                   "unset -f -- 'which'; } >/dev/null 2>&1 || true && { \\builtin unalias -- 'unsetenv'; \\builtin unset "
                   "-f -- 'unsetenv'; } >/dev/null 2>&1 || true && eval 'ps -o pid,ppid,nice,command -p $PPID | cut "
                   "-c1-600; echo; ps -o pid,ppid,command -p $$ | cut -c1-600' < /dev/null && pwd -P >| "
                   "/tmp/claude-d10d-cwd")


def entry(job_id, session="s1", state="waiting", peak=1000, dur=60, cores=1, created=0.0, pid=None, started=None,
          excl=None, kind="test", **kw):
    return {"id": job_id, "session": session, "state": state, "peak": peak, "dur": dur, "cores": cores,
            "created": created, "pid": pid, "started": started, "excl": excl, "kind": kind, "label": kind, **kw}


def row(pid, ppid=1, rss_kb=0, cpu=0.0, pgid=None, start=None):
    return (pid, ppid, rss_kb, cpu, pgid if pgid is not None else pid, start)


def rows_with_outside(mb):
    return [row(1, 0, mb * 1024)]


def used_of(rows):
    """In a fake process list, the real used memory is the sum of its RSS."""
    return sum(r[2] for r in rows) / 1024


# Copied verbatim from `vm_stat` on the 16 GB laptop (macOS, 16 KB pages), 2026-12-01.
REAL_VM_STAT = """\
Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                                    10913.
Pages active:                                 259194.
Pages inactive:                               257209.
Pages speculative:                               516.
Pages throttled:                                   0.
Pages wired down:                             172085.
Pages purgeable:                                2496.
"Translation faults":                    32671562344.
Pages copy-on-write:                      6227387071.
Pages zero filled:                        5798496237.
Pages reactivated:                        1274455698.
Pages purged:                               55613334.
File-backed pages:                            123887.
Anonymous pages:                              393032.
Pages stored in compressor:                   596655.
Pages occupied by compressor:                 308916.
Decompressions:                           1212006048.
Compressions:                             1363306451.
Pageins:                                   196637571.
Pageouts:                                      68051.
Swapins:                                    10579392.
Swapouts:                                   13084695.
"""
VM_LABELS = {"free": "Pages free", "active": "Pages active", "inactive": "Pages inactive",
             "speculative": "Pages speculative", "wired": "Pages wired down", "purgeable": "Pages purgeable",
             "file": "File-backed pages", "anonymous": "Anonymous pages", "stored": "Pages stored in compressor",
             "compressor": "Pages occupied by compressor"}


def vm_stat_text(page=16384, **pages):
    """REAL_VM_STAT with the named counters (VM_LABELS keys) and the page size replaced."""
    text = REAL_VM_STAT.replace("page size of 16384 bytes", f"page size of {page} bytes")
    for name, count in pages.items():
        text, n = re.subn(rf"^({re.escape(VM_LABELS[name])}:\s+)\d+\.", rf"\g<1>{count}.", text, flags=re.M)
        assert n == 1, name
    return text


def vm_stat_file(used_mb, folder=None):
    """A vm_stat fixture whose used memory (anonymous - purgeable + wired + compressor) is used_mb."""
    path = os.path.join(folder or tempfile.mkdtemp(), "vm_stat.txt")
    with open(path, "w") as handle:
        handle.write(vm_stat_text(anonymous=round(used_mb * 64), purgeable=0, wired=0, compressor=0))
    return path


def fake_view(mb, pressure):
    return lambda path, now: (rows_with_outside(mb), pressure, now, mb)


def dead_pid():
    proc = subprocess.Popen(["true"])
    proc.wait()
    return proc.pid


def wait_until(check, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        if check():
            return True
        time.sleep(0.05)
    return False


class Rank(unittest.TestCase):
    def test_urgent_session_passes_a_waiting_job(self):
        a = entry("q-1", session="a", created=1)
        b = entry("q-2", session="b", created=50)
        self.assertEqual([e["id"] for e in q.rank([a, b], {})], ["q-1", "q-2"])
        self.assertEqual([e["id"] for e in q.rank([a, b], {"b": 10})], ["q-2", "q-1"])

    def test_first_marked_urgent_session_goes_first(self):
        a = entry("q-1", session="a", created=1)
        b = entry("q-2", session="b", created=2)
        self.assertEqual([e["id"] for e in q.rank([a, b], {"a": 20, "b": 10})], ["q-2", "q-1"])

    def test_session_with_fewer_running_jobs_goes_first(self):
        running = entry("q-0", session="a", state="running", started=0)
        a = entry("q-1", session="a", created=1)
        b = entry("q-2", session="b", created=5)
        self.assertEqual([e["id"] for e in q.rank([running, a, b], {})], ["q-2", "q-1"])

    def test_jobs_of_one_session_keep_their_order_and_sessions_alternate(self):
        jobs = [entry("q-1", "a", created=1), entry("q-2", "a", created=2), entry("q-3", "a", created=3),
                entry("q-4", "b", created=4)]
        self.assertEqual([e["id"] for e in q.rank(jobs, {})], ["q-1", "q-4", "q-2", "q-3"])

    def test_longest_wait_breaks_a_tie(self):
        a = entry("q-1", session="a", created=9)
        b = entry("q-2", session="b", created=3)
        self.assertEqual([e["id"] for e in q.rank([a, b], {})], ["q-2", "q-1"])

    def test_parked_entries_have_no_rank(self):
        parked = entry("q-1", session="a", state="parked", created=1, until=999)
        b = entry("q-2", session="b", created=5)
        self.assertEqual([e["id"] for e in q.rank([parked, b], {})], ["q-2"])


class Admit(unittest.TestCase):
    def setUp(self):
        os.environ["HEAVY_QUEUE_TOTAL_MB"] = str(16 * GB)
        self.addCleanup(os.environ.pop, "HEAVY_QUEUE_TOTAL_MB", None)

    def admit(self, job, entries, outside=4 * GB, pressure=1, now=100.0, urgent=None):
        return q.admit(job, entries, rows_with_outside(outside), outside, pressure, now, urgent or {})

    def test_fits_when_committed_plus_peak_stays_in_the_budget(self):
        job = entry("q-1", peak=2 * GB)
        self.assertTrue(self.admit(job, [job], outside=12 * GB)[0])
        self.assertFalse(self.admit(job, [job, entry("q-0", state="running", started=90, peak=1)], outside=12 * GB + 1)[0])

    def test_critical_pressure_blocks_every_start(self):
        job = entry("q-1", peak=100)
        self.assertFalse(self.admit(job, [job], pressure=4)[0])
        self.assertFalse(self.admit(job, [job], pressure=None)[0])

    def test_warn_pressure_lets_the_head_start_only_when_no_queue_job_runs(self):
        job = entry("q-1", peak=100)
        self.assertEqual(self.admit(job, [job], pressure=2), (True, False))
        busy = entry("q-0", session="z", state="running", started=90, peak=100)
        self.assertFalse(self.admit(job, [job, busy], pressure=2)[0])
        reserved = entry("q-0", session="z", state="reserved", created=99, peak=100)
        self.assertFalse(self.admit(job, [job, reserved], pressure=2)[0])

    def test_warn_pressure_allows_no_backfill(self):
        head = entry("q-1", session="a", created=10, peak=6 * GB)
        short = entry("q-2", session="b", created=20, peak=1 * GB, dur=1)
        running = entry("q-0", session="z", state="running", started=0, dur=600, peak=4 * GB)
        self.assertTrue(self.admit(short, [running, head, short], outside=6 * GB)[0])
        self.assertFalse(self.admit(short, [running, head, short], outside=6 * GB, pressure=2)[0])
        self.assertFalse(self.admit(short, [head, short], outside=6 * GB, pressure=2)[0])

    def reason(self, job, entries, outside=4 * GB, pressure=1, now=100.0, urgent=None):
        return q.wait_reason(job, entries, rows_with_outside(outside), outside, pressure, now, urgent or {})

    def test_wait_reason_names_the_rule_that_holds_the_job(self):
        job = entry("q-1", peak=2 * GB)
        busy = entry("q-0", session="z", state="running", started=90, peak=100)
        self.assertIsNone(self.reason(job, [job]))
        self.assertEqual(self.reason(job, [job], pressure=4), "critical")
        self.assertEqual(self.reason(job, [job], pressure=None), "critical")
        self.assertEqual(self.reason(job, [job, busy], pressure=2), "pressure")
        self.assertEqual(self.reason(job, [job, busy], outside=13 * GB), "budget")
        many = entry("q-0", session="z", state="running", started=90, peak=100, cores=12)
        self.assertEqual(self.reason(job, [job, many]), "cores")
        alone = entry("q-0", session="z", state="running", started=90, peak=100, excl="all")
        self.assertEqual(self.reason(job, [job, alone]), "exclusive")
        head = entry("q-1", session="a", created=10, peak=6 * GB)
        late = entry("q-2", session="b", created=20, peak=1 * GB, dur=3600)
        running = entry("q-0", session="z", state="running", started=0, dur=600, peak=4 * GB)
        self.assertEqual(self.reason(late, [running, head, late], outside=6 * GB), "order")
        container = entry("q-1", excl="container")
        self.assertEqual(self.reason(container, [container, dict(busy, excl="container")]), "held")
        self.assertEqual(self.reason(entry("q-1", peak=13 * GB), [entry("q-1", peak=13 * GB)]), "too_large")

    def test_wait_reason_agrees_with_admit(self):
        head = entry("q-1", session="a", created=10, peak=6 * GB)
        short = entry("q-2", session="b", created=20, peak=1 * GB, dur=1)
        running = entry("q-0", session="z", state="running", started=0, dur=600, peak=4 * GB)
        cases = [(short, [running, head, short], 6 * GB, 1), (short, [running, head, short], 6 * GB, 2),
                 (head, [running, head, short], 6 * GB, 1), (head, [running, head, short], 2 * GB, 1),
                 (head, [head], 13 * GB, 2), (head, [head], 13 * GB, 4)]
        for job, entries, outside, pressure in cases:
            ok = self.admit(job, entries, outside=outside, pressure=pressure)[0]
            self.assertEqual(ok, self.reason(job, entries, outside=outside, pressure=pressure) is None,
                             (job["id"], outside, pressure))
        self.assertEqual(len(cases), 6)

    def test_with_nothing_running_the_head_starts_even_when_it_does_not_fit(self):
        job = entry("q-1", peak=6 * GB)
        self.assertTrue(self.admit(job, [job], outside=13 * GB)[0])
        busy = entry("q-0", session="z", state="running", started=90, peak=100)
        self.assertFalse(self.admit(job, [job, busy], outside=13 * GB)[0])

    def test_reservations_count_in_the_budget(self):
        job = entry("q-1", peak=3 * GB, created=10)
        reserved = entry("q-0", session="z", state="reserved", peak=3 * GB, created=99)
        self.assertFalse(self.admit(job, [job, reserved], outside=9 * GB)[0])
        self.assertTrue(self.admit(job, [job], outside=9 * GB)[0])

    def test_running_job_counts_the_larger_of_its_peak_and_its_tree_rss(self):
        running = entry("q-0", session="z", state="running", started=90, peak=1 * GB, pid=500)
        rows = [row(1, 0, 6 * GB * 1024), row(500, 1, 100 * 1024), row(501, 500, 4 * GB * 1024)]
        self.assertEqual(q.committed_mb([running], rows, used_of(rows)), 6 * GB + 4 * GB + 100)
        job = entry("q-1", peak=5 * GB)
        self.assertFalse(q.admit(job, [running, job], rows, used_of(rows), 1, 100.0, {})[0])
        job["peak"] = 4 * GB - 100
        self.assertTrue(q.admit(job, [running, job], rows, used_of(rows), 1, 100.0, {})[0])

    def test_a_short_backfill_starts_and_a_long_one_does_not_delay_the_head(self):
        running = entry("q-0", session="z", state="running", started=0, dur=600, peak=4 * GB)
        head = entry("q-1", session="a", created=10, peak=6 * GB)
        short = entry("q-2", session="b", created=20, peak=1 * GB, dur=60)
        long = entry("q-3", session="c", created=30, peak=1 * GB, dur=3600)
        entries = [running, head, short, long]
        self.assertFalse(self.admit(head, entries, outside=6 * GB)[0])
        ok, backfill = self.admit(short, entries, outside=6 * GB)
        self.assertTrue(ok)
        self.assertTrue(backfill)
        self.assertFalse(self.admit(long, entries, outside=6 * GB)[0])

    def test_a_backfill_never_passes_an_earlier_job_of_its_own_session(self):
        running = entry("q-0", session="z", state="running", started=0, dur=600, peak=4 * GB)
        head = entry("q-1", session="a", created=10, peak=6 * GB)
        earlier = entry("q-2", session="b", created=20, peak=6 * GB, dur=60)
        later = entry("q-3", session="b", created=30, peak=1 * GB, dur=60)
        other = entry("q-4", session="c", created=40, peak=1 * GB, dur=60)
        entries = [running, head, earlier, later, other]
        self.assertFalse(self.admit(later, entries, outside=6 * GB)[0])
        self.assertTrue(self.admit(other, entries, outside=6 * GB)[0])

    def test_a_backfill_that_does_not_fit_never_starts(self):
        running = entry("q-0", session="z", state="running", started=0, dur=600, peak=4 * GB)
        head = entry("q-1", session="a", created=10, peak=6 * GB)
        big = entry("q-2", session="b", created=20, peak=5 * GB, dur=10)
        self.assertFalse(self.admit(big, [running, head, big], outside=6 * GB)[0])

    def test_head_waiting_over_15_minutes_stops_all_backfill(self):
        running = entry("q-0", session="z", state="running", started=0, dur=6000, peak=4 * GB)
        head = entry("q-1", session="a", created=0, peak=6 * GB)
        short = entry("q-2", session="b", created=20, peak=1 * GB, dur=60)
        entries = [running, head, short]
        self.assertTrue(self.admit(short, entries, outside=6 * GB, now=899.0)[0])
        self.assertFalse(self.admit(short, entries, outside=6 * GB, now=901.0)[0])

    def test_urgent_head_blocks_a_backfill_that_would_delay_it(self):
        running = entry("q-0", session="z", state="running", started=0, dur=300, peak=4 * GB)
        other = entry("q-1", session="a", created=1, peak=1 * GB, dur=600)
        urgent = entry("q-2", session="u", created=50, peak=6 * GB)
        entries = [running, other, urgent]
        self.assertTrue(self.admit(other, entries, outside=6 * GB)[0])
        self.assertFalse(self.admit(other, entries, outside=6 * GB, urgent={"u": 1})[0])

    def test_urgent_session_runs_at_most_two_jobs(self):
        r1 = entry("q-0", session="u", state="running", started=90, peak=100)
        r2 = entry("q-1", session="u", state="running", started=90, peak=100)
        third = entry("q-2", session="u", created=5, peak=100)
        other = entry("q-3", session="a", created=9, peak=100)
        entries = [r1, r2, third, other]
        self.assertFalse(self.admit(third, entries, urgent={"u": 1})[0])
        self.assertTrue(self.admit(other, entries, urgent={"u": 1})[0])

    def test_container_builds_run_one_at_a_time(self):
        running = entry("q-0", session="z", state="running", started=90, peak=500, excl="container", kind="container")
        job = entry("q-1", peak=500, excl="container", kind="container")
        self.assertFalse(self.admit(job, [running, job])[0])
        self.assertTrue(self.admit(job, [job])[0])

    def test_exclusive_starts_only_when_no_other_queue_job_runs(self):
        running = entry("q-0", session="z", state="running", started=90, peak=100)
        job = entry("q-1", peak=1 * GB, excl="all", kind="exclusive")
        self.assertFalse(self.admit(job, [running, job])[0])
        self.assertTrue(self.admit(job, [job])[0])
        exclusive = entry("q-2", session="z", state="running", started=90, peak=100, excl="all")
        small = entry("q-3", peak=100)
        self.assertFalse(self.admit(small, [exclusive, small])[0])

    def test_expected_cores_stay_at_12_or_less(self):
        running = [entry(f"q-{i}", session=f"z{i}", state="running", started=90, peak=100, cores=4) for i in range(2)]
        job = entry("q-9", peak=100, cores=4)
        self.assertTrue(self.admit(job, running + [job])[0])
        running.append(entry("q-5", session="z5", state="running", started=90, peak=100, cores=1))
        self.assertFalse(self.admit(job, running + [job])[0])

    def test_too_large_uses_the_measured_peak_without_the_margin(self):
        self.assertTrue(q.too_large(entry("q-1", peak=12 * GB + 1)))
        self.assertFalse(q.too_large(entry("q-1", peak=12 * GB)))
        self.assertFalse(q.too_large(entry("q-1", peak=12320, measured=11200)))
        self.assertTrue(q.too_large(entry("q-1", peak=14000, measured=12 * GB + 1)))


class Budget(unittest.TestCase):
    def test_tree_rss_sums_the_whole_process_tree(self):
        rows = [row(10, 1, 100), row(11, 10, 200), row(12, 11, 300), row(13, 1, 999)]
        self.assertEqual(q.tree_rss(rows, 10), 600)
        self.assertEqual(q.tree_rss(rows, 99), 0)

    def test_a_waiting_shell_counts_as_real_use_and_adds_no_peak(self):
        waiter = entry("q-1", pid=20)
        rows = [row(1, 0, 1024 * 1024), row(20, 1, 50 * 1024)]
        self.assertEqual(q.committed_mb([waiter], rows, used_of(rows)), 1074)

    def vm_seam(self, text):
        with tempfile.NamedTemporaryFile("w", suffix=".vm", delete=False) as handle:
            handle.write(text)
        self.addCleanup(os.unlink, handle.name)
        os.environ["HEAVY_QUEUE_VM_STAT_FILE"] = handle.name
        self.addCleanup(os.environ.pop, "HEAVY_QUEUE_VM_STAT_FILE", None)

    def test_used_memory_is_activity_monitor_memory_used_from_vm_stat(self):
        self.vm_seam(REAL_VM_STAT)
        self.assertAlmostEqual(q.vm_used_mb(), (393032 - 2496 + 172085 + 308916) * 16384 / 2 ** 20)

    def test_used_memory_takes_the_page_size_from_the_header(self):
        self.vm_seam(vm_stat_text(page=4096))
        self.assertAlmostEqual(q.vm_used_mb(), (393032 - 2496 + 172085 + 308916) * 4096 / 2 ** 20)

    def test_used_memory_is_none_when_vm_stat_cannot_be_read(self):
        os.environ["HEAVY_QUEUE_VM_STAT_FILE"] = "/nonexistent/vm_stat.txt"
        self.addCleanup(os.environ.pop, "HEAVY_QUEUE_VM_STAT_FILE", None)
        self.assertIsNone(q.vm_used_mb())
        self.vm_seam("Mach Virtual Memory Statistics: (page size of 16384 bytes)\nPages free: 1.\n")
        self.assertIsNone(q.vm_used_mb())

    def seam(self, name, text):
        with tempfile.NamedTemporaryFile("w", delete=False) as handle:
            handle.write(text)
        self.addCleanup(os.unlink, handle.name)
        os.environ[name] = handle.name
        self.addCleanup(os.environ.pop, name, None)

    def test_ps_rows_carry_the_footprint_and_none_where_it_cannot_be_read(self):
        self.seam("HEAVY_QUEUE_PS_FILE", "  500     1   500  79872  0:01.00\n  501   500   500  1024  0:01.00\n")
        self.seam("HEAVY_QUEUE_FOOTPRINT_FILE", "500 1843200\n")
        self.assertEqual(q.ps_rows(), [(500, 1, 79872, 1.0, 500, None, 1843200), (501, 500, 1024, 1.0, 500, None, None)])

    def test_real_footprints_read_own_processes_in_one_call(self):
        got = q.footprints([os.getpid(), 1])
        self.assertGreater(got[os.getpid()], 0)
        self.assertNotIn(1, got)

    def test_a_lease_with_pages_in_the_compressor_has_room_of_peak_minus_footprint(self):
        lease = entry("q-0", session="z", state="running", started=0, pid=500, peak=3692, server=True, kind="server")
        rows = [row(1, 0, 9 * GB * 1024) + (9 * GB * 1024,), row(500, 1, 78 * 1024) + (1800 * 1024,)]
        self.assertEqual(q.tree_mem(rows, 500), 1800 * 1024)
        self.assertEqual(q.lease_headroom([lease], rows), 3692 - 1800)
        self.assertAlmostEqual(q.committed_mb([lease], rows, 12 * GB), 12 * GB + 3692 - 1800)
        no_footprint = [row(1, 0, 9 * GB * 1024), row(500, 1, 78 * 1024)]
        self.assertAlmostEqual(q.committed_mb([lease], no_footprint, 12 * GB), 12 * GB + 3692 - 78)

    def test_a_running_job_tree_counts_once(self):
        # vm_stat of 2026-12-01: free 14785, wired 185439, purgeable 8898, anonymous 332170, compressor 302613.
        self.vm_seam(vm_stat_text(free=14785, active=253592, inactive=250469, speculative=1931, wired=185439,
                                  purgeable=8898, file=173822, anonymous=332170, stored=571122, compressor=302613))
        used = q.vm_used_mb()
        self.assertAlmostEqual(used, (332170 - 8898 + 185439 + 302613) * 16 / 1024)
        self.assertAlmostEqual(used / 1024, 12.38, places=2)
        running = entry("q-0", session="z", state="running", started=90, peak=3 * GB, pid=500)
        rows = [row(1, 0, 9 * GB * 1024), row(500, 1, 100 * 1024), row(501, 500, 2 * GB * 1024 - 100 * 1024)]
        self.assertAlmostEqual(q.committed_mb([running], rows, used), used + 1 * GB)
        running["peak"] = 1 * GB
        self.assertAlmostEqual(q.committed_mb([running], rows, used), used)
        reserved = entry("q-1", state="reserved", peak=2 * GB)
        self.assertAlmostEqual(q.committed_mb([running, reserved], rows, used), used + 2 * GB)

    def test_budget_view_shares_the_used_memory_in_the_snapshot(self):
        home = tempfile.mkdtemp()
        ps = os.path.join(home, "fake.ps")
        with open(ps, "w") as handle:
            handle.write("1 0 1024 0:01.00\n")
        env = {"HEAVY_QUEUE_PS_FILE": ps, "HEAVY_QUEUE_PRESSURE": "1", "HEAVY_QUEUE_VM_STAT_FILE": vm_stat_file(5000)}
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        self.addCleanup(lambda: [os.environ.pop(k) if v is None else os.environ.update({k: v}) for k, v in old.items()])
        rows, pressure, at, used = q.budget_view(home, 100.0)
        self.assertEqual((rows, pressure, at, used), ([(1, 0, 1024, 1.0, 1, None, None)], 1, 100.0, 5000))
        with open(os.path.join(home, "budget.json")) as handle:
            self.assertEqual(json.load(handle)["used"], 5000)
        os.environ["HEAVY_QUEUE_VM_STAT_FILE"] = vm_stat_file(6000)
        self.assertEqual(q.budget_view(home, 101.0)[3], 5000)
        with open(os.path.join(home, "budget.json"), "w") as handle:
            json.dump({"at": 101.0, "rows": [[1, 0, 1024, 1.0, 1, None]], "pressure": 1}, handle)
        self.assertEqual(q.budget_view(home, 101.5)[3], 6000)
        os.environ["HEAVY_QUEUE_VM_STAT_FILE"] = "/nonexistent/vm_stat.txt"
        with self.assertRaises(q.QueueError):
            q.budget_view(home, 200.0)

    def test_ps_time_parses(self):
        self.assertAlmostEqual(q.cpu_seconds("37:38.51"), 2258.51)
        self.assertAlmostEqual(q.cpu_seconds("1:02:03.5"), 3723.5)
        self.assertAlmostEqual(q.cpu_seconds("0:00.03"), 0.03)

    def test_ps_rows_read_the_seam_file_with_and_without_group_and_start(self):
        with tempfile.NamedTemporaryFile("w", suffix=".ps", delete=False) as handle:
            handle.write("    1     0  20112  37:38.51\n"
                         "  292     1   292  14752  19:44.45 Sun Nov 22 14:20:01 2026\n"
                         "garbage\n")
        self.addCleanup(os.unlink, handle.name)
        os.environ["HEAVY_QUEUE_PS_FILE"] = handle.name
        self.addCleanup(os.environ.pop, "HEAVY_QUEUE_PS_FILE", None)
        self.assertEqual(q.ps_rows(), [(1, 0, 20112, 2258.51, 1, None, None),
                                       (292, 1, 14752, 1184.45, 292, "Sun Nov 22 14:20:01 2026", None)])

    def test_real_ps_rows_carry_this_process_with_its_start_time(self):
        os.environ.pop("HEAVY_QUEUE_PS_FILE", None)
        rows = q.ps_rows()
        mine = [r for r in rows if r[0] == os.getpid()]
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0][5], q.process_start(os.getpid()))
        self.assertEqual(mine[0][4], os.getpgid(0))


class TotalMemory(unittest.TestCase):
    def test_total_comes_from_sysctl_unless_the_env_sets_it(self):
        from unittest import mock
        fake = mock.Mock(returncode=0, stdout=str(8 * 1024 * 1024 * 1024) + "\n")
        with mock.patch.dict(os.environ, {}, clear=False), mock.patch.object(q.subprocess, "run", return_value=fake):
            os.environ.pop("HEAVY_QUEUE_TOTAL_MB", None)
            self.assertEqual(q.total_mb(), 8 * GB)
            os.environ["HEAVY_QUEUE_TOTAL_MB"] = "4096"
            self.assertEqual(q.total_mb(), 4096)

    def test_total_falls_back_when_sysctl_fails(self):
        from unittest import mock
        with mock.patch.dict(os.environ, {}, clear=False), mock.patch.object(q.subprocess, "run", side_effect=OSError):
            os.environ.pop("HEAVY_QUEUE_TOTAL_MB", None)
            self.assertEqual(q.total_mb(), q.DEFAULT_TOTAL_MB)


class Locale(unittest.TestCase):
    def test_start_time_does_not_depend_on_the_locale(self):
        code = f"import sys; sys.path.insert(0, {HERE!r}); import heavy_queue as q, os; print(q.process_start(os.getpid()))"
        env = dict(os.environ, LANG="de_DE.UTF-8", LC_ALL="de_DE.UTF-8", LC_TIME="de_DE.UTF-8")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env).stdout.strip()
        self.assertRegex(out, r"^(Mon|Tue|Wed|Thu|Fri|Sat|Sun) [A-Z][a-z]{2} +\d+ \d\d:\d\d:\d\d \d{4}$")


class Liveness(unittest.TestCase):
    def test_a_reused_pid_does_not_keep_an_entry_alive(self):
        me = os.getpid()
        start = q.process_start(me)
        self.assertTrue(start)
        own = entry("q-1", state="running", pid=me, start=start, claimed=10.0)
        reused = entry("q-2", state="running", pid=me, start="Mon Jan  1 00:00:00 2001", claimed=10.0)
        rows = [row(me, 1, 100, 0.0, me, start)]
        self.assertTrue(q.alive(own, rows, 20.0))
        self.assertFalse(q.alive(reused, rows, 20.0))

    def test_a_snapshot_older_than_the_claim_cannot_disprove(self):
        me = os.getpid()
        reused = entry("q-2", state="running", pid=me, start="Mon Jan  1 00:00:00 2001", claimed=30.0)
        self.assertTrue(q.alive(reused, [row(me, 1, 100, 0.0, me, "Sun Nov 22 14:20:01 2026")], 20.0))

    def test_rows_without_start_times_cannot_disprove(self):
        me = os.getpid()
        e = entry("q-2", state="running", pid=me, start="Mon Jan  1 00:00:00 2001", claimed=1.0)
        self.assertTrue(q.alive(e, rows_with_outside(10), 20.0))

    def test_a_dead_pid_is_dead(self):
        self.assertFalse(q.alive(entry("q-1", pid=dead_pid(), start="x", claimed=1.0), None, 0.0))

    def test_cleanup_drops_an_entry_whose_pid_was_reused(self):
        me = os.getpid()
        start = q.process_start(me)
        state = {"jobs": [entry("q-1", state="running", pid=me, start="Mon Jan  1 00:00:00 2001", claimed=1.0),
                          entry("q-2", state="running", pid=me, start=start, claimed=1.0)], "urgent": {}}
        q.cleanup(state, 100.0, [row(me, 1, 1, 0.0, me, start)], 50.0)
        self.assertEqual([e["id"] for e in state["jobs"]], ["q-2"])


class Cleanup(unittest.TestCase):
    def test_dead_and_live_shells(self):
        state = {"jobs": [entry("q-1", pid=dead_pid(), created=0), entry("q-2", pid=os.getpid(), created=0)],
                 "urgent": {}}
        q.cleanup(state, 100.0)
        self.assertEqual([e["id"] for e in state["jobs"]], ["q-2"])

    def test_unclaimed_waiter_is_parked_after_30_s_and_an_admitted_reservation_after_5_minutes(self):
        state = {"jobs": [entry("q-3", created=0), entry("q-4", created=375), entry("q-5", state="reserved", created=60),
                          entry("q-6", state="reserved", created=150)],
                 "urgent": {}}
        q.cleanup(state, 400.0)
        got = {e["id"]: (e["state"], e.get("until"), e.get("expired")) for e in state["jobs"]}
        self.assertEqual(got, {"q-3": ("parked", 400.0 + 24 * 3600, None), "q-4": ("waiting", None, None),
                               "q-5": ("parked", 400.0 + 24 * 3600, True), "q-6": ("reserved", None, None)})

    def test_unclaimed_light_reservation_leaves_after_30_s(self):
        state = {"jobs": [entry("l-1", state="reserved", created=60), entry("l-2", state="reserved", created=90)],
                 "urgent": {}}
        q.cleanup(state, 100.0)
        self.assertEqual([e["id"] for e in state["jobs"]], ["l-2"])

    def test_parked_entry_leaves_when_its_time_ends(self):
        state = {"jobs": [entry("q-1", state="parked", until=99.0), entry("q-2", state="parked", until=101.0)],
                 "urgent": {}}
        q.cleanup(state, 100.0)
        self.assertEqual([e["id"] for e in state["jobs"]], ["q-2"])

    def test_urgent_ends_after_three_hours(self):
        state = {"jobs": [], "urgent": {"a": 0.0, "b": 100.0}}
        q.cleanup(state, 3 * 3600 + 50.0)
        self.assertEqual(state["urgent"], {"b": 100.0})


class Expected(unittest.TestCase):
    def test_first_run_estimates(self):
        self.assertEqual(q.first_run("test", None)["peak"], 1500)
        self.assertEqual(q.first_run("test", None)["cores"], 2)
        self.assertEqual(q.first_run("build", None)["peak"], 1500)
        self.assertEqual(q.first_run("typecheck", None)["peak"], 1500)
        self.assertEqual(q.first_run("container", None)["peak"], 500)
        self.assertEqual(q.first_run("server", None)["dur"], 3600)
        self.assertEqual(q.first_run("other-kind", None)["peak"], q.OTHER[0])

    def test_config_sets_a_peak_per_kind_and_per_repo(self):
        config = {"heavy_queue": {"start_peaks": {"build": [2900, 240, 1], "slow": [800, 10, 1]},
                                  "repo_peaks": [{"marker": "app2/src", "kind": "test", "peak": [700, 270, 1]}]}}
        handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        json.dump(config, handle)
        handle.close()
        self.addCleanup(os.unlink, handle.name)
        repo = tempfile.mkdtemp()
        os.makedirs(os.path.join(repo, "app2", "src"))
        code = ("import sys, json; sys.path.insert(0, %r); import heavy_queue as q; "
                "print(json.dumps([q.first_run('build', None)['peak'], q.first_run('slow', None)['peak'], "
                "q.first_run('test', None)['peak'], q.first_run('test', %r)['peak'], "
                "q.first_run('test', %r)['peak']]))") % (HERE, repo, tempfile.mkdtemp())
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                             env=dict(os.environ, CLAUDE_HOOKS_CONFIG=handle.name))
        self.assertEqual((out.returncode, json.loads(out.stdout)), (0, [2900, 800, 1500, 700, 1500]))

    def test_learned_size_is_max_of_last_five_plus_10_percent_and_median_duration(self):
        history = [{"sig": "x", "peak": 9000, "dur": 1, "cpu": 1}] + [
            {"sig": "x", "peak": p, "dur": d, "cpu": d * 2} for p, d in [(1000, 10), (2000, 30), (1500, 20), (1200, 40), (800, 50)]
        ] + [{"sig": "y", "peak": 99999, "dur": 9, "cpu": 9}]
        got = q.expected(history, "x", {"peak": 1, "dur": 1, "cores": 1})
        self.assertEqual((got["peak"], got["measured"]), (2200, 2000))
        self.assertEqual(got["dur"], 30)
        self.assertEqual(got["cores"], 2)

    def test_failed_runs_and_runs_of_unknown_result_do_not_teach(self):
        history = [{"sig": "x", "peak": 3000, "dur": 600, "cpu": 600, "rc": 0}] * 3 + \
                  [{"sig": "x", "peak": 40, "dur": 4, "cpu": 1, "rc": 2}] * 5 + \
                  [{"sig": "x", "peak": 40, "dur": 4, "cpu": 1, "rc": None}] * 5
        self.assertEqual(q.expected(history, "x", {"peak": 1, "dur": 1, "cores": 1})["peak"], 3300)

    def test_estimate_stays_at_the_start_value_until_three_runs(self):
        start = {"peak": 700, "dur": 270, "cores": 1}
        small = {"sig": "x", "peak": 26, "dur": 2, "cpu": 1, "rc": 0}
        two = q.expected([small] * 2, "x", start)
        self.assertEqual((two["peak"], two["dur"], two["measured"]), (700, 270, 700))
        three = q.expected([small] * 3, "x", start)
        self.assertEqual((three["peak"], three["dur"], three["measured"]), (29, 2, 26))
        big = dict(small, peak=900)
        self.assertEqual(q.expected([big], "x", start)["peak"], 990)

    def test_container_keeps_its_fixed_size(self):
        history = [{"sig": "container|r|suite|", "peak": 3, "dur": 5, "cpu": 1}]
        self.assertEqual(q.expected(history, "container|r|suite|", q.first_run("container", None))["peak"], 500)


class Signature(unittest.TestCase):
    def test_signature_holds_the_sorted_targets_and_a_whole_suite_has_none(self):
        path = tempfile.mkdtemp()
        suite = q.describe({"kinds": ["test"], "repo": "/r", "targets": []}, path)["sig"]
        folder = q.describe({"kinds": ["test"], "repo": "/r", "targets": ["test/tools"]}, path)["sig"]
        two = q.describe({"kinds": ["test"], "repo": "/r", "targets": ["b", "a"]}, path)["sig"]
        self.assertEqual(suite, "test|/r|suite||")
        self.assertEqual(folder, "test|/r|suite||test/tools")
        self.assertEqual(two, q.describe({"kinds": ["test"], "repo": "/r", "targets": ["a", "b"]}, path)["sig"])
        self.assertNotEqual(suite, folder)


class SecretFiles(unittest.TestCase):
    def test_signature_and_history_keep_no_secret(self):
        path = tempfile.mkdtemp()
        sig = q.describe({"kinds": ["test"], "repo": "/r", "targets": ["tests/", "#abc", "dbhost://u:pw@h/db",
                                                                       "--token=hunter2x"]}, path)["sig"]
        q.record_history(path, {"sig": sig + " --password hunter2x", "peak": 1, "dur": 5, "cpu": 1, "rc": 0})
        with open(os.path.join(path, "history.jsonl")) as handle:
            text = handle.read()
        for secret in ("hunter2x", "pw@"):
            self.assertNotIn(secret, sig)
            self.assertNotIn(secret, text)


class Mask(unittest.TestCase):
    def test_env_values_are_masked(self):
        self.assertEqual(q.mask("DB_PASSWORD=FAKE-SECRET-123 DATABASE_URL=dbhost://u:pw@h/db test -q"),
                         "DB_PASSWORD=*** DATABASE_URL=*** test -q")
        self.assertEqual(q.mask("cd x && TOKEN='a b' cargo test --jobs 4 --quiet"),
                         "cd x && TOKEN=*** cargo test --jobs 4 --quiet")

    def test_other_secret_forms_are_masked(self):
        cases = {
            "DB_PASSWORD=a\\ b\\ c test": "DB_PASSWORD=*** test",
            "test --db-url=dbhost://admin:S3cretPW@db.example:3306/app": "test --db-url=***",
            "test --dsn dbhost://u:pw@h/db": "test --dsn ***",
            "git clone https://user:S3cretPW@host/x; test": "git clone https://***@host/x; test",
            'curl -H "Authorization: Bearer test-token" x; test': 'curl -H "Authorization: Bearer *** x; test',
            "curl -H 'Authorization: Basic dXNlcjpwdw==' x": "curl -H 'Authorization: Basic *** x",  # gitleaks:allow
            "tool --api-key abc123 --token=xyz --password hunter2 --auth s --cred c test":
                "tool --api-key *** --token=*** --password *** --auth *** --cred *** test",
        }
        for raw, want in cases.items():
            with self.subTest(raw=raw):
                got = q.mask(raw)
                self.assertEqual(got, want)
                for secret in ("S3cretPW", "test-token", "dXNlcjpwdw", "hunter2", "abc123", " b\\ c", "pw@h"):
                    self.assertNotIn(secret, got)


class State(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        os.environ["HEAVY_QUEUE_HOME"] = self.home
        self.addCleanup(os.environ.pop, "HEAVY_QUEUE_HOME", None)
        os.environ["HEAVY_QUEUE_TOTAL_MB"] = str(16 * GB)
        self.addCleanup(os.environ.pop, "HEAVY_QUEUE_TOTAL_MB", None)
        self.addCleanup(setattr, q, "budget_view", q.budget_view)
        q.budget_view = fake_view(1024, 1)

    def write_state(self, data):
        with open(os.path.join(self.home, "state.json"), "w") as handle:
            handle.write(data if isinstance(data, str) else json.dumps(data))

    def assert_broken(self):
        with self.assertRaises(q.Broken):
            q.load_state(self.home)
        self.assertFalse(os.path.exists(os.path.join(self.home, "state.json")))
        self.assertTrue(any(n.startswith("state.json.broken") for n in os.listdir(self.home)))

    def test_broken_state_is_moved_aside(self):
        self.write_state("{not json")
        self.assert_broken()

    def test_wrong_typed_state_is_moved_aside(self):
        good = entry("q-1", created=1.0)
        cases = [
            {"next": 2, "jobs": [good], "urgent": {"x": "oops"}},
            {"next": "2", "jobs": [good], "urgent": {}},
            {"next": 2, "jobs": [dict(good, peak="big")], "urgent": {}},
            {"next": 2, "jobs": [dict(good, pid="12")], "urgent": {}},
            {"next": 2, "jobs": [dict(good, state="flying")], "urgent": {}},
            {"next": 2, "jobs": [dict(good, session=None)], "urgent": {}},
            {"next": 2, "jobs": [dict(good, id="../x")], "urgent": {}},
            [],
        ]
        for case in cases:
            with self.subTest(case=case):
                for name in os.listdir(self.home):
                    os.unlink(os.path.join(self.home, name))
                self.write_state(case)
                self.assert_broken()

    def test_missing_state_is_empty_and_ids_do_not_restart_at_one(self):
        state = q.load_state(self.home)
        self.assertEqual(state["jobs"], [])
        self.assertGreater(state["next"], 1000)

    def test_files_are_private(self):
        result = q.enqueue({"session": "s", "kinds": ["test"], "label": "DB_PASSWORD=x test"}, "k1")
        q.record_history(self.home, {"sig": "a", "peak": 1, "dur": 5, "cpu": 1, "rc": 0})
        self.assertTrue(result["id"].startswith("q-"))
        self.assertEqual(os.stat(self.home).st_mode & 0o777, 0o700)
        for name in ("state.json", "history.jsonl"):
            self.assertEqual(os.stat(os.path.join(self.home, name)).st_mode & 0o777, 0o600, name)

    def test_existing_open_home_is_made_private(self):
        os.chmod(self.home, 0o755)
        q.home()
        self.assertEqual(os.stat(self.home).st_mode & 0o777, 0o700)

    def test_enqueue_writes_no_job_file_and_stores_no_env_value(self):
        q.enqueue({"session": "s", "kinds": ["test"], "label": "DB_PASSWORD=FAKE-SECRET-123 test"}, "k1")
        self.assertFalse(os.path.exists(os.path.join(self.home, "jobs")))
        with open(os.path.join(self.home, "state.json")) as handle:
            text = handle.read()
        self.assertNotIn("FAKE-SECRET", text)
        self.assertIn("DB_PASSWORD=*** test", text)

    def test_parked_entry_of_the_same_session_and_command_keeps_its_id_and_place(self):
        q.budget_view = fake_view(15 * GB, 1)
        state = q.load_state(self.home)
        created = time.time() - 100
        state["jobs"] = [entry("q-0", session="z", state="running", pid=os.getpid(), started=1.0, peak=1000),
                         entry("q-7", session="s", state="parked", created=created, until=time.time() + 300, key="k1")]
        q.save_state(self.home, state)
        result = q.enqueue({"session": "s", "kinds": ["test"], "label": "test"}, "k1")
        self.assertEqual(result["id"], "q-7")
        got = q.find(q.load_state(self.home), "q-7")
        self.assertEqual((got["state"], got["created"]), ("waiting", created))
        other = q.enqueue({"session": "other", "kinds": ["test"], "label": "test"}, "k1")
        self.assertNotEqual(other["id"], "q-7")

    def test_retry_reuses_an_entry_that_no_wait_process_claimed(self):
        q.budget_view = fake_view(15 * GB, 1)
        info = {"session": "s", "kinds": ["test"], "label": "test"}
        for phantom in ("waiting", "reserved"):
            with self.subTest(phantom=phantom):
                state = q.load_state(self.home)
                state["jobs"] = [entry("q-0", session="z", state="running", pid=os.getpid(), started=1.0, peak=1000),
                                 entry("q-9", session="s", state=phantom, created=time.time() - 10, key="k1")]
                q.save_state(self.home, state)
                before = time.time()
                result = q.enqueue(info, "k1")
                self.assertEqual(result["id"], "q-9")
                jobs = q.load_state(self.home)["jobs"]
                self.assertEqual(sorted(e["id"] for e in jobs), ["q-0", "q-9"])
                got = q.find({"jobs": jobs}, "q-9")
                self.assertEqual(got["state"], "waiting")
                self.assertGreaterEqual(got["created"], before)

    def test_retry_does_not_reuse_a_claimed_or_new_entry_or_another_session(self):
        q.budget_view = fake_view(15 * GB, 1)
        state = q.load_state(self.home)
        state["jobs"] = [entry("q-0", session="z", state="running", pid=os.getpid(), started=1.0, peak=1000),
                         entry("q-8", session="s", state="waiting", created=time.time() - 5, pid=os.getpid(),
                               key="k1"),
                         entry("q-9", session="o", state="waiting", created=time.time() - 5, key="k1"),
                         entry("q-10", session="s", state="waiting", created=time.time() - 1, key="k1")]
        q.save_state(self.home, state)
        result = q.enqueue({"session": "s", "kinds": ["test"], "label": "test"}, "k1")
        self.assertNotIn(result["id"], ("q-8", "q-9", "q-10"))
        self.assertEqual(len(q.load_state(self.home)["jobs"]), 5)

    def test_too_large_job_is_parked_so_that_wait_can_report_it(self):
        with open(os.path.join(self.home, "history.jsonl"), "w") as handle:
            handle.write(json.dumps({"sig": "test||suite||", "peak": 13 * GB, "dur": 5, "cpu": 1, "rc": 0}) + "\n")
        result = q.enqueue({"session": "s", "kinds": ["test"], "label": "test"}, "k1")
        self.assertTrue(result["too_large"])
        self.assertEqual(q.find(q.load_state(self.home), result["id"])["state"], "parked")

    def test_job_of_session_and_key(self):
        result = q.enqueue({"session": "s", "kinds": ["test"], "label": "test"}, "k1")
        self.assertEqual(q.job_of(result["id"], "s", "k1")["state"], "reserved")
        self.assertIsNone(q.job_of(result["id"], "s", "k2"))
        self.assertIsNone(q.job_of(result["id"], "other", "k1"))
        self.assertIsNone(q.job_of("q-999999999", "s", "k1"))

    LIGHT = {"session": "s", "kinds": ["test"], "label": "test a.py"}

    def test_light_run_is_admitted_when_the_budget_is_full_at_normal_pressure(self):
        q.budget_view = fake_view(11 * GB, 1)
        state = q.load_state(self.home)
        state["jobs"] = [entry("q-0", state="reserved", created=time.time() - 5, peak=3 * GB)]
        q.save_state(self.home, state)
        self.assertTrue(q.reserve_light(self.LIGHT))
        self.assertEqual([e["id"][:2] for e in q.load_state(self.home)["jobs"]], ["q-", "l-"])

    def test_light_run_is_refused_when_real_free_memory_is_below_peak_plus_2_gb(self):
        q.budget_view = fake_view(q.total_mb() - 2 * GB, 1)
        self.assertFalse(q.reserve_light(self.LIGHT))
        self.assertEqual(q.load_state(self.home)["jobs"], [])

    def test_light_run_is_refused_at_critical_pressure(self):
        q.budget_view = fake_view(1024, q.CRITICAL_PRESSURE)
        self.assertFalse(q.reserve_light(self.LIGHT))
        self.assertEqual(q.load_state(self.home)["jobs"], [])

    def test_light_run_is_admitted_at_warn_pressure_with_free_memory(self):
        q.budget_view = fake_view(1024, 2)
        self.assertTrue(q.reserve_light(self.LIGHT))

    def test_fourth_light_run_is_refused_while_three_are_active(self):
        now = time.time()
        results = [q.reserve_light(self.LIGHT, now=now) for _ in range(4)]
        self.assertEqual(results, [True, True, True, False])
        self.assertEqual(len(q.load_state(self.home)["jobs"]), 3)

    def test_light_run_frees_its_slot_when_it_ends(self):
        now = time.time()
        for _ in range(3):
            self.assertTrue(q.reserve_light(self.LIGHT, now=now))
        self.assertFalse(q.reserve_light(self.LIGHT, now=now))
        self.assertTrue(q.reserve_light(self.LIGHT, now=now + q.CLAIM_TTL + 1))

    def test_queued_jobs_do_not_use_light_slots(self):
        state = q.load_state(self.home)
        state["jobs"] = [entry(f"q-{i}", state="running", pid=os.getpid(), started=1.0) for i in range(3)]
        q.save_state(self.home, state)
        self.assertTrue(q.reserve_light(self.LIGHT))

    def test_revived_entry_takes_the_new_call_and_at_most_5_minutes_of_wait(self):
        now = time.time()
        state = q.load_state(self.home)
        state["jobs"] = [entry("q-7", session="s", state="parked", created=now - 20 * 3600, until=now + 3600, key="k1",
                               limit=600, agent=True)]
        q.save_state(self.home, state)
        q.enqueue({"session": "s", "kinds": ["test"], "label": "test -x", "limit": None, "agent": False}, "k1")
        got = q.find(q.load_state(self.home), "q-7")
        self.assertAlmostEqual(got["created"], now - 300, delta=5)
        self.assertEqual((got["limit"], got["agent"], got["label"]), (None, False, "test -x"))

    def test_history_keeps_the_last_20_runs_per_signature(self):
        for i in range(25):
            q.record_history(self.home, {"sig": "a", "peak": i, "dur": 5, "cpu": 1, "rc": 0})
        q.record_history(self.home, {"sig": "b", "peak": 1, "dur": 5, "cpu": 1, "rc": 0})
        runs = q.read_history(self.home)
        self.assertEqual([r["peak"] for r in runs if r["sig"] == "a"], list(range(5, 25)))
        self.assertEqual(len([r for r in runs if r["sig"] == "b"]), 1)

    def test_leave_removes_only_the_entry_of_its_own_shell(self):
        state = q.load_state(self.home)
        state["jobs"] = [entry("q-1", state="running", pid=111), entry("q-2", state="running", pid=222)]
        q.save_state(self.home, state)
        q.leave(self.home, "q-1", 999)
        self.assertEqual(len(q.load_state(self.home)["jobs"]), 2)
        q.leave(self.home, "q-1", 111)
        self.assertEqual([e["id"] for e in q.load_state(self.home)["jobs"]], ["q-2"])


class ServerCheck(unittest.TestCase):
    def setUp(self):
        os.environ["HEAVY_QUEUE_HOME"] = tempfile.mkdtemp()
        os.environ["HEAVY_QUEUE_TOTAL_MB"] = str(16 * GB)
        self.addCleanup(os.environ.pop, "HEAVY_QUEUE_HOME", None)
        self.addCleanup(os.environ.pop, "HEAVY_QUEUE_TOTAL_MB", None)
        self.addCleanup(setattr, q, "budget_view", q.budget_view)

    def check(self, pressure, outside=4 * GB, running=False):
        if running:
            state = q.load_state(q.home())
            state["jobs"] = [entry("q-0", state="running", pid=os.getpid(), started=1.0, peak=100)]
            q.save_state(q.home(), state)
        q.budget_view = fake_view(outside, pressure)
        return q.server_check()[0]

    def test_pane_check_ignores_job_peaks_and_reservations(self):
        state = q.load_state(q.home())
        state["jobs"] = [entry("q-0", state="running", pid=os.getpid(), started=1.0, peak=6 * GB),
                         entry("q-1", state="reserved", peak=4 * GB, server=True)]
        q.save_state(q.home(), state)
        q.budget_view = fake_view(4 * GB, 1)
        self.assertEqual(q.pane_check(), (1, 12 * GB))
        self.assertLess(q.server_check()[2], 12 * GB)

    def test_server_rule(self):
        self.assertTrue(self.check(1))
        self.assertTrue(self.check(2))
        self.assertFalse(self.check(4))
        self.assertFalse(self.check(1, outside=14 * GB + 100))
        self.assertFalse(self.check(2, running=True))


class Race(unittest.TestCase):
    def test_parallel_enqueues_never_admit_two_jobs_that_do_not_fit_together(self):
        import multiprocessing
        home = tempfile.mkdtemp()
        env = {"HEAVY_QUEUE_HOME": home, "HEAVY_QUEUE_TOTAL_MB": str(16 * GB)}
        real_view = q.budget_view

        def slow_view(path, now):
            time.sleep(0.2)
            return rows_with_outside(12 * GB), 1, now, 12 * GB

        def worker(results, n):
            os.environ.update(env)
            q.budget_view = slow_view
            results.put(q.enqueue({"session": "s1", "kinds": ["test"], "label": "test"}, f"k{n}")["admitted"])

        ctx = multiprocessing.get_context("fork")
        results = ctx.Queue()
        procs = [ctx.Process(target=worker, args=(results, n)) for n in range(5)]
        for proc in procs:
            proc.start()
        admitted = [results.get(timeout=10) for _ in procs]
        for proc in procs:
            proc.join()
        q.budget_view = real_view
        self.assertEqual(len(admitted), 5)
        self.assertEqual(admitted.count(True), 1)


class Marker(unittest.TestCase):
    def test_cwd_marker_is_read_from_the_real_bash_tool_command_line(self):
        self.assertEqual(q.cwd_marker(REAL_SHELL_ARGV), "/tmp/claude-d10d-cwd")
        self.assertIsNone(q.cwd_marker("/bin/zsh -c 'test'"))

    def test_marker_result(self):
        path = os.path.join(tempfile.mkdtemp(), "m")
        self.assertIsNone(q.marker_ok(None, 0.0))
        self.assertFalse(q.marker_ok(path, 0.0))
        open(path, "w").close()
        self.assertTrue(q.marker_ok(path, time.time() - 5))
        self.assertFalse(q.marker_ok(path, time.time() + 5))


class Cli(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.ps = os.path.join(self.home, "fake.ps")
        self.set_outside(2 * GB)
        self.env = dict(os.environ, HEAVY_QUEUE_HOME=self.home, HEAVY_QUEUE_PS_FILE=self.ps, HEAVY_QUEUE_PRESSURE="1",
                        HEAVY_QUEUE_VM_STAT_FILE=os.path.join(self.home, "vm_stat.txt"),
                        HEAVY_QUEUE_TOTAL_MB=str(16 * GB), HEAVY_QUEUE_POLL="0.1")
        self.env["CLAUDE_CODE_SESSION_ID"] = "s1"
        self.env.pop("HEAVY_QUEUE_MIN_WAIT", None)
        self.env.pop("HEAVY_QUEUE_EXPIRED_WAIT", None)
        self.terminal = {k: v for k, v in self.env.items() if k != "CLAUDE_CODE_SESSION_ID"}

    def real_ps(self):
        self.env.pop("HEAVY_QUEUE_PS_FILE")
        self.env.pop("HEAVY_QUEUE_VM_STAT_FILE")
        self.env["HEAVY_QUEUE_TOTAL_MB"] = str(10 ** 7)

    def set_outside(self, mb):
        with open(self.ps, "w") as handle:
            handle.write(f"1 0 {mb * 1024} 0:01.00\n")
        vm_stat_file(mb, self.home)

    def add_job(self, job_id="q-1", session="s1", state="reserved", sig="test|r|suite|", **kw):
        job = entry(job_id, session=session, state=state, created=time.time(), **kw)
        job.setdefault("sig", sig)
        with q.locked(self.home):
            data = q.load_state(self.home)
            data["jobs"].append(job)
            q.save_state(self.home, data)
        return job

    def edit_state(self, change):
        with q.locked(self.home):
            data = q.load_state(self.home)
            change(data)
            q.save_state(self.home, data)

    def state(self):
        return q.load_state(self.home)

    def script(self, command, job_id="q-1"):
        return f"{SCRIPT} wait {job_id} || exit 125\n{command}"

    def shell(self, command, job_id="q-1", prelude="", timeout=30, marker=None, session="s1"):
        body = self.script(command, job_id)
        text = f"{prelude}eval '{body}' < /dev/null" + (f" && pwd -P >| {marker}" if marker else "")
        return subprocess.run(["/bin/zsh", "-c", text], capture_output=True, text=True,
                              env=dict(self.env, CLAUDE_CODE_SESSION_ID=session), timeout=timeout, cwd=self.home)

    def run_cli(self, *args, timeout=20, env=None):
        return subprocess.run([sys.executable, SCRIPT, *args], capture_output=True, text=True,
                              env=env or self.terminal, timeout=timeout, cwd=self.home)

    def history(self):
        return q.read_history(self.home)

    def test_command_runs_in_the_calling_shell_and_keeps_its_exit_code(self):
        self.add_job()
        out = self.shell('echo PID=$$; cat $HEAVY_QUEUE_HOME/state.json; echo; exit 3')
        self.assertEqual(out.returncode, 3, out.stderr)
        lines = out.stdout.splitlines()
        shell_pid = int(lines[0].split("=")[1])
        job = json.loads(lines[1])["jobs"][0]
        self.assertEqual((job["state"], job["pid"]), ("running", shell_pid))
        self.assertEqual(job["start"], job["start"].strip())
        self.assertTrue(job["start"])
        self.assertTrue(wait_until(lambda: self.state()["jobs"] == []))

    def test_session_shell_setup_cd_and_functions_keep_working(self):
        self.add_job()
        os.makedirs(os.path.join(self.home, "sub"))
        out = self.shell("cd sub; echo *.zzq-none; f", prelude="setopt nonomatch; f() { echo fn-ok }; ")
        self.assertEqual((out.returncode, out.stdout), (0, "*.zzq-none\nfn-ok\n"), out.stderr)
        self.add_job(job_id="q-2")
        out = subprocess.run(["/bin/zsh", "-c", f"eval '{self.script('cd sub', 'q-2')}'; pwd -P"],
                             capture_output=True, text=True, env=self.env, cwd=self.home, timeout=30)
        self.assertEqual(out.stdout.strip(), os.path.join(os.path.realpath(self.home), "sub"), out.stderr)

    def test_the_call_returns_when_the_command_ends_and_the_watcher_keeps_no_pipe(self):
        self.add_job()
        self.env["HEAVY_QUEUE_POLL"] = "4"
        start = time.monotonic()
        out = self.shell("echo ok")
        self.assertEqual(out.stdout, "ok\n")
        self.assertLess(time.monotonic() - start, 3)
        self.assertEqual(len(self.state()["jobs"]), 1)
        self.assertTrue(wait_until(lambda: self.state()["jobs"] == [], timeout=10))

    def test_the_watcher_keeps_no_other_inherited_file(self):
        self.add_job()
        self.env["HEAVY_QUEUE_POLL"] = "4"
        read_end, write_end = os.pipe()
        start = time.monotonic()
        proc = subprocess.Popen(["/bin/zsh", "-c", f"eval '{self.script('echo ok')}'"], env=self.env, cwd=self.home,
                                stdout=subprocess.DEVNULL, pass_fds=(write_end,))
        os.close(write_end)
        self.addCleanup(os.close, read_end)
        while select.select([read_end], [], [], 3)[0] and os.read(read_end, 100):
            pass
        self.assertLess(time.monotonic() - start, 3)
        proc.wait()
        self.assertTrue(wait_until(lambda: self.state()["jobs"] == [], timeout=10))

    def test_a_successful_run_teaches_its_size(self):
        self.real_ps()
        self.add_job()
        marker = os.path.join(self.home, "cwd-marker")
        out = self.shell("sleep 0.6", marker=marker)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertTrue(wait_until(lambda: self.state()["jobs"] == []))
        runs = self.history()
        self.assertEqual(len(runs), 1)
        self.assertEqual((runs[0]["sig"], runs[0]["rc"]), ("test|r|suite|", 0))
        self.assertGreater(runs[0]["peak"], 0)

    def test_history_records_the_wait_and_why_the_job_waited(self):
        self.real_ps()
        self.env["HEAVY_QUEUE_PRESSURE"] = "2"
        self.blocker(1.5)
        before = time.time()
        self.add_job(state="waiting", peak=2 * GB)
        marker = os.path.join(self.home, "cwd-marker")
        out = self.shell("sleep 0.6", marker=marker)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertTrue(wait_until(lambda: len(self.history()) == 1))
        run = self.history()[0]
        self.assertGreaterEqual(run["queued"], before)
        self.assertGreater(run["started"], run["queued"])
        self.assertAlmostEqual(run["wait"], run["started"] - run["queued"], places=0)
        self.assertGreater(run["wait"], 1.0)
        self.assertEqual(set(run["blocked"]), {"pressure"})
        self.assertGreater(run["blocked"]["pressure"], 0.8)
        self.assertLessEqual(run["blocked"]["pressure"], run["wait"] + 0.5)
        self.assertEqual(run["pressure"], 2)
        self.assertGreater(run["outside"], 0)

    def test_time_parked_before_a_resend_does_not_count_as_blocked(self):
        self.real_ps()
        self.env["HEAVY_QUEUE_PRESSURE"] = "2"
        self.blocker(1.0)
        self.add_job(state="waiting", peak=2 * GB, seen=time.time() - 100, blocked={"pressure": 3.0})
        marker = os.path.join(self.home, "cwd-marker")
        self.assertEqual(self.shell("sleep 0.6", marker=marker).returncode, 0)
        self.assertTrue(wait_until(lambda: len(self.history()) == 1))
        blocked = self.history()[0]["blocked"]
        self.assertGreater(blocked["pressure"], 3.5)
        self.assertLess(blocked["pressure"], 10)
        self.assertAlmostEqual(blocked["parked"], 100, delta=5)

    def test_a_bad_blocked_value_in_the_state_does_not_break_the_wait(self):
        self.real_ps()
        self.env["HEAVY_QUEUE_PRESSURE"] = "2"
        self.blocker(0.5)
        self.add_job(state="waiting", seen=time.time() - 1, blocked={"pressure": "3", "budget": 2.0})
        out = self.shell("echo ran")
        self.assertEqual((out.returncode, out.stdout), (0, "ran\n"), out.stderr)

    def test_blocked_time_is_not_rounded_per_poll(self):
        job = {"seen": 0.0, "blocked": {}}
        for i in range(1, 101):
            q.count_wait(job, "budget", i * 2.03)
        self.assertAlmostEqual(job["blocked"]["budget"], 203.0, places=3)

    def test_history_of_a_job_admitted_at_once_shows_no_wait(self):
        self.real_ps()
        self.add_job()
        marker = os.path.join(self.home, "cwd-marker")
        self.assertEqual(self.shell("sleep 0.6", marker=marker).returncode, 0)
        self.assertTrue(wait_until(lambda: len(self.history()) == 1))
        run = self.history()[0]
        self.assertLess(run["wait"], 1.0)
        self.assertEqual(run["blocked"], {})
        self.assertEqual(run["pressure"], 1)

    def test_success_counts_when_the_caller_deletes_the_marker_at_once(self):
        # Claude Code reads and deletes its cwd file soon after the shell ends (seen in a headless run); a
        # watcher that misses it under load only skips one size sample.
        self.real_ps()
        self.add_job()
        marker = os.path.join(self.home, "cwd-marker")
        body = self.script("sleep 2.5")
        proc = subprocess.Popen(["/bin/zsh", "-c", f"eval '{body}' < /dev/null && pwd -P >| {marker}"],
                                env=self.env, cwd=self.home)
        proc.wait()
        time.sleep(0.05)
        os.unlink(marker)
        self.assertTrue(wait_until(lambda: self.state()["jobs"] == []))
        time.sleep(0.3)
        self.assertEqual([r["rc"] for r in self.history()], [0])

    def test_a_run_without_a_success_marker_does_not_teach(self):
        self.real_ps()
        self.add_job()
        self.assertEqual(self.shell("sleep 0.6").returncode, 0)
        self.assertTrue(wait_until(lambda: self.state()["jobs"] == []))
        time.sleep(0.3)
        self.assertEqual(self.history(), [])

    def test_a_failed_run_does_not_teach(self):
        self.real_ps()
        self.add_job()
        out = self.shell("sleep 0.6; false", marker=os.path.join(self.home, "cwd-marker"))
        self.assertEqual(out.returncode, 1)
        self.assertTrue(wait_until(lambda: self.state()["jobs"] == []))
        time.sleep(0.3)
        self.assertEqual(self.history(), [])

    def test_a_run_shorter_than_one_sample_does_not_teach(self):
        self.real_ps()
        self.env["HEAVY_QUEUE_POLL"] = "1.5"
        self.add_job()
        self.assertEqual(self.shell("true", marker=os.path.join(self.home, "cwd-marker")).returncode, 0)
        self.assertTrue(wait_until(lambda: self.state()["jobs"] == []))
        time.sleep(0.3)
        self.assertEqual(self.history(), [])

    def test_the_place_is_freed_when_the_shell_ends_also_when_a_child_lives_on(self):
        self.real_ps()
        for how in ("exit", "kill"):
            with self.subTest(how=how):
                self.add_job()
                marker = os.path.join(self.home, f"child-{how}.pid")
                tail = "true" if how == "exit" else "wait; true"
                proc = subprocess.Popen(["/bin/zsh", "-c", f"eval '{self.script(f'sleep 30 & echo $! > {marker}; sleep 0.5; {tail}')}'"],
                                        env=self.env, cwd=self.home, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self.assertTrue(wait_until(lambda: os.path.exists(marker) and os.path.getsize(marker) > 0))
                child = int(open(marker).read())
                self.addCleanup(lambda c=child: subprocess.run(["kill", str(c)], capture_output=True))
                if how == "kill":
                    time.sleep(0.7)
                    proc.kill()
                proc.wait()
                self.assertTrue(wait_until(lambda: self.state()["jobs"] == []))
                os.kill(child, 0)

    def test_job_id_must_be_a_queue_id(self):
        for job_id in ["../../evil/x", "q-1;x", "", "1"]:
            with self.subTest(job_id=job_id):
                out = self.run_cli("wait", job_id)
                self.assertEqual(out.returncode, 125)
                self.assertIn("heavy-queue:", out.stderr)

    def test_unknown_job_fails_with_125_and_the_command_does_not_run(self):
        out = self.shell("echo ran", job_id="q-404")
        self.assertEqual((out.returncode, out.stdout), (125, ""))
        self.assertIn("q-404", out.stderr)

    def test_a_job_already_claimed_by_another_live_shell_does_not_run_twice(self):
        self.add_job(state="running", pid=os.getpid(), start=q.process_start(os.getpid()), claimed=time.time())
        out = self.shell("echo ran")
        self.assertEqual((out.returncode, out.stdout), (125, ""))
        self.assertIn("already runs in another shell", out.stderr)

    def test_a_job_of_another_session_does_not_run(self):
        self.add_job(session="owner")
        self.env["CLAUDE_CODE_SESSION_ID"] = "intruder"
        out = self.shell("echo ran")
        self.assertEqual((out.returncode, out.stdout), (125, ""))
        self.assertIn("another session", out.stderr)

    def test_without_a_session_variable_a_job_of_a_named_session_does_not_run(self):
        self.add_job(session="owner")
        self.env.pop("CLAUDE_CODE_SESSION_ID")
        out = subprocess.run(["/bin/zsh", "-c", f"eval '{self.script('echo ran')}'"], capture_output=True, text=True,
                             env=self.env, cwd=self.home, timeout=30)
        self.assertEqual((out.returncode, out.stdout), (125, ""))
        self.assertIn("another session", out.stderr)

    def test_a_short_failure_of_the_process_list_does_not_stop_a_waiter(self):
        os.unlink(self.ps)
        self.add_job(state="waiting")
        threading.Timer(0.6, lambda: self.set_outside(2 * GB)).start()
        out = self.shell("echo ran")
        self.assertEqual((out.returncode, out.stdout), (0, "ran\n"), out.stderr)

    def test_expired_admitted_place_in_a_main_foreground_call_ends_with_125(self):
        self.set_outside(3 * GB)
        self.blocker(30)
        self.env["HEAVY_QUEUE_EXPIRED_WAIT"] = "1"
        job = self.add_job(state="parked", until=time.time() + 3600, expired=True, fg=True, peak=2 * GB)
        start = time.monotonic()
        out = self.shell("echo never")
        self.assertEqual((out.returncode, out.stdout), (125, ""))
        self.assertIn("Place expired; send the same command again.", out.stderr)
        self.assertLess(time.monotonic() - start, 4)
        kept = q.find(self.state(), "q-1")
        self.assertEqual((kept["state"], kept["created"]), ("parked", job["created"]))

    def test_expired_admitted_place_runs_when_it_fits(self):
        self.add_job(state="parked", until=time.time() + 3600, expired=True, fg=True)
        self.assertEqual(self.shell("echo ran").stdout, "ran\n")

    def test_too_large_job_fails_with_125(self):
        self.add_job(state="parked", peak=13 * GB, until=time.time() + 30)
        out = self.shell("echo ran")
        self.assertEqual((out.returncode, out.stdout), (125, ""))
        self.assertIn("Too large for this laptop (needs 13.0 GB): ask the user.", out.stderr)
        self.assertEqual(self.state()["jobs"], [])

    def test_expired_reservation_is_claimed_and_runs(self):
        self.add_job(state="parked", until=time.time() + 3600)
        self.assertEqual(self.shell("echo ran").stdout, "ran\n")

    def blocker(self, seconds, peak=10 * GB, session="z"):
        # Orphaned through sh so that launchd reaps it: a zombie child of the test would still look alive.
        pid = int(subprocess.run(["sh", "-c", f"sleep {seconds} >/dev/null 2>&1 & echo $!"], capture_output=True,
                                 text=True).stdout)
        self.addCleanup(lambda: subprocess.run(["kill", str(pid)], capture_output=True))
        data = self.state()
        data["jobs"].append(entry("q-0", session=session, state="running", started=time.time(), pid=pid,
                                  peak=peak, dur=3600))
        q.save_state(self.home, data)
        return pid

    def test_waiting_job_starts_when_the_blocking_job_ends(self):
        self.set_outside(3 * GB)
        self.blocker(1.5)
        self.add_job(state="waiting", peak=2 * GB)
        start = time.monotonic()
        out = self.shell("echo done")
        self.assertEqual((out.returncode, out.stdout), (0, "done\n"), out.stderr)
        self.assertGreater(time.monotonic() - start, 1.0)

    def test_stopped_waiter_leaves_the_queue_at_once(self):
        self.set_outside(3 * GB)
        self.blocker(30)
        self.add_job(state="waiting", peak=2 * GB)
        proc = subprocess.Popen([sys.executable, SCRIPT, "wait", "q-1"], env=self.env, cwd=self.home,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.assertTrue(wait_until(lambda: q.find(self.state(), "q-1").get("pid") is not None))
        proc.send_signal(signal.SIGTERM)
        proc.communicate(timeout=5)
        self.assertEqual(proc.returncode, 128 + signal.SIGTERM)
        self.assertEqual([e["id"] for e in self.state()["jobs"]], ["q-0"])

    def test_waiter_whose_shell_died_leaves(self):
        self.set_outside(3 * GB)
        self.blocker(30)
        self.add_job(state="waiting", peak=2 * GB)
        proc = subprocess.Popen(["/bin/zsh", "-c", f"eval '{self.script('echo never')}'"], env=self.env,
                                cwd=self.home, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.assertTrue(wait_until(lambda: q.find(self.state(), "q-1").get("pid") == proc.pid))
        proc.kill()
        proc.wait()
        self.assertTrue(wait_until(lambda: [e["id"] for e in self.state()["jobs"]] == ["q-0"]))
        out = subprocess.run(["pgrep", "-f", f"{SCRIPT} wait q-1( |$)"], capture_output=True, text=True)
        self.assertTrue(wait_until(lambda: subprocess.run(["pgrep", "-f", f"{SCRIPT} wait q-1( |$)"],
                                                          capture_output=True).returncode == 1), out.stdout)

    def test_subagent_wait_stops_in_time_and_keeps_its_place_for_5_minutes(self):
        self.set_outside(3 * GB)
        self.blocker(30)
        self.env["HEAVY_QUEUE_MIN_WAIT"] = "0"
        job = self.add_job(state="waiting", peak=2 * GB, dur=1, limit=2)
        start = time.monotonic()
        out = self.shell("echo never")
        self.assertEqual((out.returncode, out.stdout), (125, ""))
        self.assertIn("Still queued at position 1; send the same command again.", out.stderr)
        self.assertLess(time.monotonic() - start, 3)
        kept = q.find(self.state(), "q-1")
        self.assertEqual((kept["state"], kept["created"], kept["pid"]), ("parked", job["created"], None))
        self.assertAlmostEqual(kept["until"], time.time() + 300, delta=5)

    def test_subagent_wait_has_a_floor_when_the_job_is_longer_than_the_limit(self):
        self.set_outside(3 * GB)
        self.blocker(1.5)
        self.env["HEAVY_QUEUE_MIN_WAIT"] = "5"
        self.add_job(state="waiting", peak=2 * GB, dur=700, limit=600)
        out = self.shell("echo ran")
        self.assertEqual((out.returncode, out.stdout), (0, "ran\n"), out.stderr)

    def test_non_urgent_job_runs_5_nice_steps_lower_and_urgent_keeps_its_nice(self):
        base = os.getpriority(os.PRIO_PROCESS, 0)
        self.assertEqual(q.nice_target(0, False), 5)
        self.assertEqual(q.nice_target(5, False), 10)
        self.assertEqual(q.nice_target(18, False), 20)
        self.assertIsNone(q.nice_target(0, True))
        self.add_job()
        out = self.shell("ps -o nice= -p $$")
        self.assertEqual(int(out.stdout), min(20, base + 5), out.stderr)
        self.add_job(job_id="q-2", session="u")
        self.edit_state(lambda data: data.update(urgent={"u": time.time()}))
        out = self.shell("ps -o nice= -p $$", job_id="q-2", session="u")
        self.assertEqual(int(out.stdout), base)

    def test_broken_or_wrong_typed_state_gives_a_message_not_a_traceback(self):
        for text in ["garbage{", json.dumps({"next": 1, "jobs": [], "urgent": {"x": "oops"}})]:
            for args in (["status"], ["wait", "q-1"], ["urgent", "abc"]):
                with self.subTest(text=text, args=args):
                    with open(os.path.join(self.home, "state.json"), "w") as handle:
                        handle.write(text)
                    out = self.run_cli(*args)
                    self.assertEqual(out.returncode, 125)
                    self.assertIn("heavy-queue:", out.stderr)
                    self.assertNotIn("Traceback", out.stderr)

    def test_status_lists_jobs_sessions_and_urgent(self):
        self.blocker(30, peak=1 * GB, session="abcdef123456")
        self.add_job(job_id="q-1", session="fedcba654321", state="waiting", pid=os.getpid())
        data = self.state()
        data["urgent"] = {"fedcba654321": time.time()}
        q.save_state(self.home, data)
        out = self.run_cli("status")
        self.assertEqual(out.returncode, 0, out.stderr)
        for text in ["q-0", "running", "abcdef12", "q-1", "waiting", "fedcba65", "urgent", "estimate"]:
            self.assertIn(text, out.stdout)

    def test_status_first_line_shows_used_available_and_committed_memory(self):
        self.set_outside(13 * GB)
        self.add_job(job_id="q-1", state="reserved", peak=2 * GB)
        first = self.run_cli("status").stdout.splitlines()[0]
        self.assertTrue(first.startswith("Used 13.0 GB (Activity Monitor), available 3.0 GB, committed 15.0 GB of "
                                         "14.0 GB."), first)

    def test_status_masks_env_values(self):
        job = self.add_job(state="waiting", pid=os.getpid())
        data = self.state()
        data["jobs"][0]["label"] = "DB_PASSWORD=FAKE-SECRET-123 test"
        q.save_state(self.home, data)
        out = self.run_cli("status")
        self.assertNotIn("FAKE-SECRET", out.stdout)
        self.assertIn("DB_PASSWORD=*** test", out.stdout, job)

    def test_status_says_about_1_minute(self):
        self.add_job(state="waiting", pid=os.getpid(), dur=60)
        self.assertIn("about 1 minute (estimate)", self.run_cli("status").stdout)

    def test_status_flags_a_backfill_that_runs_over_twice_its_expected_time(self):
        data = self.state()
        late = entry("q-8", session="b", state="running", started=time.time() - 300, pid=os.getpid(), dur=100)
        on_time = entry("q-9", session="c", state="running", started=time.time() - 150, pid=os.getpid(), dur=100)
        late["backfill"] = on_time["backfill"] = True
        data["jobs"] += [late, on_time]
        q.save_state(self.home, data)
        lines = self.run_cli("status").stdout.splitlines()
        self.assertIn("OVERRUN", next(line for line in lines if line.startswith("q-8")))
        self.assertNotIn("OVERRUN", next(line for line in lines if line.startswith("q-9")))

    def test_urgent_and_normal_by_prefix_and_by_own_session(self):
        self.add_job(session="abcdef123456", state="waiting", pid=os.getpid())
        self.assertEqual(self.run_cli("urgent", "abcd").returncode, 0)
        self.assertIn("abcdef123456", self.state()["urgent"])
        self.assertEqual(self.run_cli("normal", "abcd").returncode, 0)
        self.assertEqual(self.state()["urgent"], {})
        env = dict(self.env, CLAUDE_CODE_SESSION_ID="mine-1")
        self.assertEqual(self.run_cli("urgent", env=env).returncode, 0)
        self.assertIn("mine-1", self.state()["urgent"])
        self.assertEqual(self.run_cli("normal", env=env).returncode, 0)
        self.assertNotIn("mine-1", self.state()["urgent"])

    def test_a_claude_session_marks_only_itself(self):
        self.add_job(session="user-picked-session-aaaa", state="waiting", pid=os.getpid())
        self.assertEqual(self.run_cli("urgent", "user-picked").returncode, 0)
        other = dict(self.terminal, CLAUDE_CODE_SESSION_ID="other-agent-bbbb")
        out = self.run_cli("normal", "user-picked", env=other)
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("only its own session", out.stderr)
        self.assertIn("user-picked-session-aaaa", self.state()["urgent"])
        self.assertNotEqual(self.run_cli("urgent", "user-picked-session-aaaa", env=other).returncode, 0)
        self.assertEqual(self.run_cli("urgent", "other-agent-bbbb", env=other).returncode, 0)
        self.assertIn("other-agent-bbbb", self.state()["urgent"])

    def test_urgent_with_an_unknown_or_ambiguous_prefix_fails(self):
        self.add_job(job_id="q-1", session="ab11", state="waiting", pid=os.getpid())
        self.add_job(job_id="q-2", session="ab22", state="waiting", pid=os.getpid())
        self.assertNotEqual(self.run_cli("urgent", "ab").returncode, 0)
        self.assertNotEqual(self.run_cli("urgent", "zz").returncode, 0)
        self.assertEqual(self.state()["urgent"], {})


class PruneParked(unittest.TestCase):
    setUp, set_outside, add_job, state, run_cli = Cli.setUp, Cli.set_outside, Cli.add_job, Cli.state, Cli.run_cli

    def park(self, job_id, parked_ago, until_after=None, session="s2"):
        now = time.time()
        until = now - parked_ago + q.PARK_RESERVATION if until_after is None else now + until_after
        return self.add_job(job_id, session=session, state="parked", until=until, key="k-" + job_id)

    def test_removes_only_reservation_parks_older_than_the_limit(self):
        self.park("q-1", parked_ago=7 * 3600)
        self.park("q-2", parked_ago=5 * 3600)
        self.park("q-3", parked_ago=0, until_after=q.PARK_SUBAGENT)
        self.add_job("q-4", state="waiting")
        out = self.run_cli("prune-parked", "6")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(sorted(e["id"] for e in self.state()["jobs"]), ["q-2", "q-3", "q-4"])
        self.assertIn("q-1", out.stdout)

    def test_dry_run_keeps_the_state(self):
        self.park("q-1", parked_ago=7 * 3600)
        out = self.run_cli("prune-parked", "--dry-run", "6")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("q-1", out.stdout)
        self.assertEqual([e["id"] for e in self.state()["jobs"]], ["q-1"])

    def test_default_limit_is_six_hours(self):
        self.park("q-1", parked_ago=6 * 3600 + 60)
        self.park("q-2", parked_ago=6 * 3600 - 60)
        out = self.run_cli("prune-parked")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual([e["id"] for e in self.state()["jobs"]], ["q-2"])

    def test_bad_hours_is_a_usage_error(self):
        self.assertEqual(self.run_cli("prune-parked", "soon").returncode, 2)


def git_repo_with_worktree():
    base = os.path.realpath(tempfile.mkdtemp())
    main = os.path.join(base, "main")
    os.makedirs(main)
    git = ["git", "-c", "user.email=t@t", "-c", "user.name=t", "-C", main]
    subprocess.run(git + ["init", "-q"], check=True)
    subprocess.run(git + ["commit", "-q", "--allow-empty", "-m", "x"], check=True)
    linked = os.path.join(main, ".worktrees", "wt")
    subprocess.run(git + ["worktree", "add", "-q", linked], check=True, capture_output=True)
    return main, linked


class SharedHistory(unittest.TestCase):
    def test_a_linked_worktree_maps_to_its_main_repo(self):
        main, linked = git_repo_with_worktree()
        self.assertEqual(q.main_repo(linked), main)
        self.assertEqual(q.main_repo(main), main)
        self.assertEqual(q.main_repo(os.path.join(main, ".worktrees", "gone")), main)
        self.assertIsNone(q.main_repo(None))

    def test_worktrees_of_one_repo_share_one_signature(self):
        main, linked = git_repo_with_worktree()
        path = tempfile.mkdtemp()
        a = q.describe({"kinds": ["build"], "repo": linked, "targets": []}, path)["sig"]
        self.assertEqual(a, q.describe({"kinds": ["build"], "repo": main, "targets": []}, path)["sig"])
        self.assertEqual(a, f"build|{main}|suite||")

    def test_no_exact_history_falls_back_to_the_same_kind_repo_and_scope(self):
        main, linked = git_repo_with_worktree()
        path = tempfile.mkdtemp()
        gone = os.path.join(main, ".worktrees", "old-wt")
        for sig in (f"build|{gone}|suite||a.t", f"build|{gone}|suite||", f"build|{main}|suite||b"):
            q.record_history(path, {"sig": sig, "peak": 700, "dur": 60, "cpu": 60, "rc": 0})
        q.record_history(path, {"sig": f"build|{main}|files||c.t", "peak": 9000, "dur": 1, "cpu": 1, "rc": 0})
        q.record_history(path, {"sig": f"test|{main}|suite||", "peak": 9000, "dur": 1, "cpu": 1, "rc": 0})
        job = q.describe({"kinds": ["build"], "repo": linked, "targets": ["new.t"]}, path)
        self.assertEqual((job["peak"], job["measured"]), (770, 700))
        other = q.describe({"kinds": ["build"], "repo": "/elsewhere", "targets": []}, path)
        self.assertEqual(other["peak"], q.FIRST_RUN["build"][0])

    def test_exact_history_wins_over_the_fallback(self):
        main, _ = git_repo_with_worktree()
        path = tempfile.mkdtemp()
        q.record_history(path, {"sig": f"build|{main}|suite||", "peak": 700, "dur": 60, "cpu": 60, "rc": 0})
        for _ in range(3):
            q.record_history(path, {"sig": f"build|{main}|suite||x", "peak": 1000, "dur": 60, "cpu": 60, "rc": 0})
        self.assertEqual(q.describe({"kinds": ["build"], "repo": main, "targets": ["x"]}, path)["peak"], 1100)


SERVER_INFO = {"session": "s1", "kinds": ["server"], "label": "serve-app", "repo": None}


class ServerLease(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        os.environ["HEAVY_QUEUE_HOME"] = self.home
        os.environ["HEAVY_QUEUE_TOTAL_MB"] = str(16 * GB)
        self.addCleanup(os.environ.pop, "HEAVY_QUEUE_HOME", None)
        self.addCleanup(os.environ.pop, "HEAVY_QUEUE_TOTAL_MB", None)
        self.addCleanup(setattr, q, "budget_view", q.budget_view)
        self.view(1)

    def view(self, pressure, outside=4 * GB):
        q.budget_view = fake_view(outside, pressure)

    def jobs(self):
        return q.load_state(self.home)["jobs"]

    def test_an_allowed_server_takes_a_reserved_lease_of_its_kind(self):
        got = q.lease_server(SERVER_INFO, "k1")
        self.assertTrue(got["allowed"])
        [job] = self.jobs()
        self.assertEqual((job["id"], job["state"], job["server"], job["peak"], job["kind"]),
                         (got["id"], "reserved", True, 1000, "server"))
        self.assertGreaterEqual(job["dur"], q.SERVER_DUR)

    def test_a_denied_server_keeps_the_server_rule_and_takes_no_lease(self):
        for pressure, outside in ((4, 4 * GB), (1, 14 * GB + 100)):
            self.view(pressure, outside)
            got = q.lease_server(SERVER_INFO, "k1")
            self.assertEqual((got["allowed"], got["id"], got["pressure"]), (False, None, pressure))
        self.assertEqual(self.jobs(), [])

    def test_the_server_rule_counts_other_leases(self):
        self.view(1, outside=int(13.5 * GB))
        self.assertTrue(q.lease_server(SERVER_INFO, "k1")["allowed"])
        self.assertFalse(q.lease_server(SERVER_INFO, "k2")["allowed"])
        self.assertFalse(q.server_check()[0])

    def test_a_resent_command_replaces_its_unclaimed_lease(self):
        q.lease_server(SERVER_INFO, "k1")
        q.lease_server(SERVER_INFO, "k1")
        self.assertEqual(len(self.jobs()), 1)

    def test_queue_jobs_count_a_running_lease_in_the_budget(self):
        lease = entry("q-0", session="z", state="running", started=0, pid=None, peak=2900, dur=3600, kind="server",
                      server=True)
        job = entry("q-1", peak=2 * GB)
        rows = rows_with_outside(10 * GB)
        self.assertEqual(q.decide(job, [job], rows, used_of(rows), 1, 100.0, {})[0], True)
        head = entry("q-2", session="y", peak=GB, created=0)
        self.assertEqual(q.decide(job, [head, job, lease], rows, used_of(rows), 1, 100.0, {}), (False, False, "budget"))

    def test_an_idle_server_lease_does_not_block_the_head_job_at_normal_pressure(self):
        lease = entry("q-0", session="z", state="running", started=0, pid=os.getpid(), peak=100, dur=3600,
                      kind="server", server=True)
        job = entry("q-1", peak=10 * GB)
        self.assertEqual(q.decide(job, [job, lease], rows_with_outside(8 * GB), 8 * GB, 1, 100.0, {})[:2], (True, False))

    def test_a_lease_alone_does_not_hold_jobs_at_warn_pressure(self):
        lease = entry("q-0", session="z", state="running", started=0, pid=os.getpid(), peak=100, dur=3600,
                      kind="server", server=True)
        job = entry("q-1", peak=100)
        self.assertEqual(q.decide(job, [job, lease], rows_with_outside(GB), GB, 2, 100.0, {})[:2], (True, False))
        exclusive = entry("q-2", peak=100, excl="all", kind="exclusive")
        self.assertEqual(q.decide(exclusive, [exclusive, lease], rows_with_outside(GB), GB, 1, 100.0, {})[:2], (True, False))
        state = q.load_state(self.home)
        state["jobs"] = [lease]
        q.save_state(self.home, state)
        self.view(2)
        self.assertTrue(q.server_check()[0])

    def test_an_unclaimed_lease_leaves_after_the_reservation_time(self):
        state = {"jobs": [entry("q-1", state="reserved", created=0, server=True),
                          entry("q-2", state="reserved", created=200, server=True)], "urgent": {}}
        q.cleanup(state, q.RESERVATION_TTL + 100.0)
        self.assertEqual([e["id"] for e in state["jobs"]], ["q-2"])

    def test_a_lease_with_a_dead_shell_stays_while_its_process_group_lives(self):
        shell = dead_pid()
        lease = entry("q-1", state="running", pid=shell, start="x", claimed=1.0, server=True, group=shell)
        job = entry("q-2", state="running", pid=shell, start="x", claimed=1.0, group=shell)
        state = {"jobs": [lease, job], "urgent": {}}
        q.cleanup(state, 100.0, [row(1, 0), row(4242, 1, 10, 0.0, shell, "y")], 50.0)
        self.assertEqual([e["id"] for e in state["jobs"]], ["q-1"])
        q.cleanup(state, 100.0, [row(1, 0)], 50.0)
        self.assertEqual(state["jobs"], [])

    def test_light_jobs_count_the_unused_part_of_a_lease(self):
        state = q.load_state(self.home)
        state["jobs"] = [entry("q-0", session="z", state="running", started=0, pid=os.getpid(), peak=10 * GB,
                               kind="server", server=True)]
        q.save_state(self.home, state)
        light = {"session": "s1", "kinds": ["test"], "label": "test a.py", "scope": "files"}
        self.view(1, outside=4 * GB)
        self.assertFalse(q.reserve_light(light))
        state["jobs"] = []
        q.save_state(self.home, state)
        self.assertTrue(q.reserve_light(light))

    def test_release_removes_only_leases_of_the_named_pids(self):
        state = q.load_state(self.home)
        me = os.getpid()
        state["jobs"] = [entry("q-1", state="running", pid=me, server=True),
                         entry("q-2", state="running", pid=me),
                         entry("q-3", state="running", pid=os.getppid(), server=True)]
        q.save_state(self.home, state)
        out = subprocess.run([sys.executable, SCRIPT, "release", str(me)], capture_output=True, text=True,
                             env=dict(os.environ, HEAVY_QUEUE_PRESSURE="1"))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual([e["id"] for e in self.jobs()], ["q-2", "q-3"])


class ServerLeaseCli(unittest.TestCase):
    setUp, set_outside, add_job, state, script = Cli.setUp, Cli.set_outside, Cli.add_job, Cli.state, Cli.script

    def run_shell(self, command, job_id="q-1"):
        # A Bash tool shell leads its own process group (`ps -o pgid` in a real call, 2026-11-27).
        return subprocess.run(["/bin/zsh", "-c", f"eval '{self.script(command, job_id)}' < /dev/null"],
                              capture_output=True, text=True, env=self.env, timeout=30, cwd=self.home,
                              start_new_session=True)

    def test_the_lease_moves_to_the_server_that_outlives_its_shell_and_ends_with_it(self):
        self.env.pop("HEAVY_QUEUE_PS_FILE")
        self.env.pop("HEAVY_QUEUE_VM_STAT_FILE")
        self.env["HEAVY_QUEUE_TOTAL_MB"] = str(10 ** 7)
        self.add_job(server=True, kind="server", peak=2900, dur=3600)
        out = self.run_shell("nohup sleep 60 >/dev/null 2>&1 & echo $!")
        self.assertEqual(out.returncode, 0, out.stderr)
        server = int(out.stdout.split()[-1])
        self.addCleanup(lambda: subprocess.run(["kill", str(server)], capture_output=True))
        self.assertTrue(wait_until(lambda: [e.get("pid") for e in self.state()["jobs"]] == [server]),
                        self.state()["jobs"])
        self.assertEqual(self.state()["jobs"][0]["start"], q.process_start(server))
        os.kill(server, signal.SIGTERM)
        self.assertTrue(wait_until(lambda: self.state()["jobs"] == []))

    def test_a_server_in_the_foreground_holds_the_lease_until_its_shell_ends(self):
        self.add_job(server=True, kind="server", peak=2900, dur=3600)
        proc = subprocess.Popen(["/bin/zsh", "-c", f"eval '{self.script('sleep 1.5')}' < /dev/null"], env=self.env,
                                cwd=self.home, start_new_session=True)
        self.assertTrue(wait_until(lambda: [e["state"] for e in self.state()["jobs"]] == ["running"]))
        proc.wait(timeout=10)
        self.assertTrue(wait_until(lambda: self.state()["jobs"] == []))


if __name__ == "__main__":
    unittest.main()
