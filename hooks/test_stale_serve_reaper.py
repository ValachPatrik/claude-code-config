import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import stale_serve_reaper as reaper  # noqa: E402

SCRIPT = os.path.join(HERE, "stale_serve_reaper.py")
QUEUE_NEXT = os.path.join(HERE, "heavy_queue.py")

# A fake server: listens on a port, holds accepted connections, can start a child, ignore SIGTERM or dial out.
FAKE_SERVER = r'''
import os, socket, subprocess, sys, signal, time
port_file, mode = sys.argv[1], sys.argv[2]
if "ignore-term" in mode:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen(8)
held = []
if "child" in mode:
    code = "import time; time.sleep(600)"
    if "burnchild" in mode:
        code = "import time\ne = time.process_time() + 0.5\nwhile time.process_time() < e: pass\ntime.sleep(600)"
    child = subprocess.Popen([sys.executable, "-c", code], close_fds=True)
    with open(port_file + ".child", "w") as h: h.write(str(child.pid))
if "dial:" in mode:
    held.append(socket.create_connection(("127.0.0.1", int(mode.split("dial:")[1].split(",")[0]))))
with open(port_file + ".tmp", "w") as h: h.write(str(s.getsockname()[1]))
os.rename(port_file + ".tmp", port_file)
if "shellchild" in mode:
    shell = subprocess.Popen(["/bin/sh", "-c", "sleep 600; true"])
    with open(port_file + ".shell", "w") as h: h.write(str(shell.pid))
while True:
    c, _ = s.accept()
    if "close" in mode:
        c.recv(64)
        if "log" in mode:
            print("GET / 200", flush=True)
        if "work:" in mode:
            end = time.process_time() + float(mode.split("work:")[1].split(",")[0]) / 1000
            while time.process_time() < end:
                pass
        c.close()
    else:
        held.append(c)
'''

FAKE_WRAPPER = r'''
import subprocess, sys, time
subprocess.call(sys.argv[1:])
time.sleep(600)
'''


# Stands in for a dev-server wrapper CLI: it starts the listening server as a child and stays when the child ends.
FAKE_DEV_WRAPPER = r'''
import subprocess, sys, time
subprocess.call(sys.argv[2:])
time.sleep(600)
'''


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    return out.returncode == 0 and not out.stdout.strip().startswith("Z")


class Fixture(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp())
        self.repo = os.path.join(self.dir, "repo")
        self.tree = os.path.join(self.repo, ".worktrees", "wt", "backend")
        self.outside = os.path.join(self.dir, "elsewhere")
        os.makedirs(self.tree)
        os.makedirs(self.outside)
        self.server = os.path.join(self.dir, "uvicorn_fake.py")
        with open(self.server, "w") as h:
            h.write(FAKE_SERVER)
        self.procs = []
        self.state = os.path.join(self.dir, "state")
        self.queue = os.path.join(self.dir, "queue")
        os.makedirs(self.queue)
        self.config = os.path.join(self.dir, "config.json")
        self.write_config()
        self.env = {
            "CLAUDE_HOOKS_CONFIG": self.config, "STALE_REAPER_ROOTS": self.repo, "STALE_REAPER_STATE_DIR": self.state, "STALE_REAPER_IDLE": "0",
            "STALE_REAPER_MIN_AGE": "0", "STALE_REAPER_GRACE": "1", "STALE_REAPER_QUEUE": QUEUE_NEXT,
            "HEAVY_QUEUE_HOME": self.queue,
            "VM_ONDEMAND_STATE": self.state,
        }
        self.old_env = dict(os.environ)
        os.environ.pop("STALE_REAPER_PROTECTED", None)
        os.environ.update(self.env)

    def write_config(self, **reaper_section):
        # The VM commands do not exist: its status stays unknown and the helper stops nothing.
        vm = "/nonexistent/vm"
        with open(self.config, "w") as h:
            json.dump({"stale_serve_reaper": {"wrapper_patterns": [r"\bdevwrap\s+serve\b"], **reaper_section},
                       "vm_ondemand": {"status_command": [vm, "status"], "stop_command": [vm, "stop"]}}, h)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old_env)
        for proc in self.procs:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        for name in os.listdir(self.dir):
            if name.endswith(".child") or name.endswith(".shell"):
                try:
                    with open(os.path.join(self.dir, name)) as h:
                        os.kill(int(h.read()), signal.SIGKILL)
                except (OSError, ValueError):
                    pass

    def start(self, mode="plain", cwd=None, argv_prefix=(), stdout=None):
        port_file = os.path.join(self.dir, f"port-{len(self.procs)}")
        proc = subprocess.Popen([*argv_prefix, sys.executable, self.server, port_file, mode], cwd=cwd or self.tree,
                                stdout=stdout)
        self.procs.append(proc)
        end = time.time() + 10
        while not os.path.exists(port_file):
            if time.time() > end:
                self.fail("fake server did not start")
            time.sleep(0.05)
        with open(port_file) as h:
            port = int(h.read())
        child = None
        if os.path.exists(port_file + ".child"):
            with open(port_file + ".child") as h:
                child = int(h.read())
        return proc, port, child

    def run_reaper(self, *args):
        return subprocess.run([sys.executable, SCRIPT, *args], capture_output=True, text=True, env=dict(os.environ),
                              timeout=120)

    def listening(self, port):
        out = subprocess.run(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"], capture_output=True, text=True)
        return bool(out.stdout.strip())

    def log(self):
        with open(os.path.join(self.state, "stale-serve-reaper.log")) as h:
            return h.read()


class Defaults(unittest.TestCase):
    def test_protected_ports_and_roots(self):
        self.assertEqual(reaper.PROTECTED_PORTS, {3000})
        home = os.path.expanduser("~")
        self.assertEqual(reaper.DEFAULT_REPOS, (os.path.join(home, "repo"),))
        self.assertEqual((reaper.IDLE, reaper.MIN_AGE), (3600, 3600))

    def test_server_shapes(self):
        # Command lines copied from `ps -ww -o command=` on this laptop, 2026-11-24.
        servers = [
            "/Users/example/other/.worktrees/polish/app/.venv/bin/python .venv/bin/gunicorn app.server:app -b :9102",
            ".venv/bin/python /Users/example/repo/_local/bin/withenv.py -m uvicorn app.server:app --port 9104",
            "ruby bin/rails server -p 4021",
            "node /Users/example/repo/.worktrees/x/node_modules/.bin/vite --port 3003",
            "python manage.py runserver 9107",
        ]
        others = [
            "ssh: /Users/example/.vm/ssh.sock [mux]",
            "/opt/bin/vmagent hostagent --pidfile /Users/example/.vm/ha.pid",
            "claude -n chat-2 Read /Users/example/.claude/handovers/x.md",
            "/bin/zsh -c uvicorn app.server:app --port 9105",
        ]
        self.assertEqual([reaper.is_server(c) for c in servers], [True] * len(servers))
        self.assertEqual([reaper.is_server(c) for c in others], [False] * len(others))


class ConfigDrives(Fixture):
    def test_configured_patterns_replace_the_defaults(self):
        self.write_config(server_patterns=[r"\bzigserve\b"])
        self.assertTrue(reaper.is_server("/opt/bin/zigserve --port 8001"))
        self.assertFalse(reaper.is_server("python -m uvicorn app.server:app --port 8001"))

    def test_configured_protected_port_is_added_to_the_default(self):
        self.write_config(protected_ports=[4711])
        self.assertEqual(reaper.protected_ports(), {3000, 4711})

    def test_configured_program_is_not_a_server(self):
        self.write_config(not_server_programs=["uvicorn"])
        self.assertFalse(reaper.is_server("uvicorn app.server:app --port 8001"))


class Reap(Fixture):
    def test_idle_server_in_a_worktree_stops_with_its_child(self):
        proc, port, child = self.start("child")
        out = self.run_reaper()
        self.assertEqual(out.returncode, 0, out.stderr)
        proc.wait(timeout=10)
        self.assertFalse(alive(child))
        self.assertFalse(self.listening(port))
        self.assertIn(f"port {port} free", self.log())

    def test_server_with_an_inbound_connection_stays(self):
        proc, port, _ = self.start()
        client = socket.create_connection(("127.0.0.1", port))
        try:
            time.sleep(0.5)
            out = self.run_reaper()
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIsNone(proc.poll())
        finally:
            client.close()

    def test_outbound_connection_is_not_use(self):
        db, db_port, _ = self.start(cwd=self.outside)
        proc, port, _ = self.start(f"dial:{db_port}")
        self.run_reaper()
        proc.wait(timeout=10)
        self.assertFalse(self.listening(port))
        self.assertIsNone(db.poll())

    def test_server_outside_the_worktrees_stays(self):
        proc, _, _ = self.start(cwd=self.outside)
        self.run_reaper()
        self.assertIsNone(proc.poll())

    def test_command_path_in_a_worktree_counts(self):
        server = os.path.join(os.path.dirname(self.tree), "uvicorn_fake.py")
        with open(server, "w") as h:
            h.write(FAKE_SERVER)
        self.server = server
        proc, port, _ = self.start(cwd=self.outside)
        self.run_reaper()
        proc.wait(timeout=10)
        self.assertFalse(self.listening(port))

    def test_non_server_listener_in_a_worktree_stays(self):
        plain = os.path.join(self.dir, "mcp_helper.py")
        with open(plain, "w") as h:
            h.write(FAKE_SERVER)
        self.server = plain
        proc, _, _ = self.start()
        self.run_reaper()
        self.assertIsNone(proc.poll())

    def test_protected_port_stays(self):
        proc, port, _ = self.start()
        os.environ["STALE_REAPER_PROTECTED"] = str(port)
        self.run_reaper()
        self.assertIsNone(proc.poll())

    def test_young_process_stays(self):
        proc, _, _ = self.start()
        os.environ["STALE_REAPER_MIN_AGE"] = "7200"
        self.run_reaper()
        self.assertIsNone(proc.poll())

    def test_sigterm_ignored_gets_sigkill(self):
        proc, port, _ = self.start("ignore-term")
        out = self.run_reaper()
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(proc.wait(timeout=10), -signal.SIGKILL)
        self.assertFalse(self.listening(port))
        self.assertIn("SIGKILL", self.log())

    def test_b5_wrapper_parent_in_the_worktree_stays(self):
        wrapper = os.path.join(os.path.dirname(self.tree), "run_wrapper.py")
        with open(wrapper, "w") as h:
            h.write(FAKE_WRAPPER)
        proc, port, _ = self.start(argv_prefix=(sys.executable, wrapper))
        self.run_reaper()
        end = time.time() + 10
        while time.time() < end and self.listening(port):
            time.sleep(0.2)
        self.assertFalse(self.listening(port))
        self.assertIsNone(proc.poll())

    def test_dry_run_stops_nothing_and_writes_no_state(self):
        proc, port, _ = self.start()
        out = self.run_reaper("--dry-run")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn(f"would stop pid {proc.pid}", out.stdout)
        self.assertIn(f"port {port}", out.stdout)
        self.assertIsNone(proc.poll())
        self.assertFalse(os.path.exists(os.path.join(self.state, "stale-serve-reaper.json")))


class DefaultWindow(Fixture):
    """The default idle window and minimum age are 1 hour."""

    def stale_after(self, idle_minutes, age_seconds):
        os.environ.pop("STALE_REAPER_IDLE", None)
        os.environ.pop("STALE_REAPER_MIN_AGE", None)
        self.start()
        now = time.time()
        table = {pid: (ppid, age_seconds, cpu, cmd) for pid, (ppid, _, cpu, cmd) in reaper.ps_table().items()}
        first = reaper.scan(table, now - idle_minutes * 60, {})
        saved = {s["key"]: {"idle_since": s["idle_since"], "last_check": now - 60, "cpu": s["cpu"],
                            "lowest": s["lowest"], "logs": s["logs"]} for s in first}
        return [s["stale"] for s in reaper.scan(table, now, saved)]

    def test_idle_61_minutes_and_older_than_1_hour_is_stale(self):
        self.assertEqual(self.stale_after(61, 3700), [True])

    def test_idle_59_minutes_stays(self):
        self.assertEqual(self.stale_after(59, 3700), [False])

    def test_younger_than_1_hour_stays(self):
        self.assertEqual(self.stale_after(61, 3500), [False])


class Streak(Fixture):
    def test_idle_streak_must_last_the_full_window(self):
        os.environ["STALE_REAPER_IDLE"] = "7200"
        proc, _, _ = self.start()
        now = time.time()
        reaper.reap(now=now)
        reaper.reap(now=now + 600)
        self.assertIsNone(proc.poll())
        for step in range(2, 13):
            reaper.reap(now=now + step * 600)
        proc.wait(timeout=10)

    def test_gap_in_checks_restarts_the_streak(self):
        os.environ["STALE_REAPER_IDLE"] = "7200"
        proc, _, _ = self.start()
        now = time.time()
        reaper.reap(now=now)
        reaper.reap(now=now + 7300)
        self.assertIsNone(proc.poll())

    def test_use_restarts_the_streak(self):
        os.environ["STALE_REAPER_IDLE"] = "7200"
        proc, port, _ = self.start()
        now = time.time()
        reaper.reap(now=now)
        client = socket.create_connection(("127.0.0.1", port))
        time.sleep(0.5)
        reaper.reap(now=now + 1200)
        client.close()
        time.sleep(0.5)
        for step in range(3, 13):
            reaper.reap(now=now + step * 600)
        self.assertIsNone(proc.poll())


class Queue(Fixture):
    def park(self, job_id, parked_ago):
        now = time.time()
        job = {"id": job_id, "session": "s1", "state": "parked", "peak": 1000, "dur": 60, "cores": 1, "created": now,
               "pid": None, "started": None, "until": now - parked_ago + 24 * 3600, "label": "pytest", "kind": "pytest"}
        with open(os.path.join(self.queue, "state.json"), "w") as h:
            json.dump({"next": 2, "jobs": [job], "urgent": {}}, h)

    def jobs(self):
        with open(os.path.join(self.queue, "state.json")) as h:
            return [e["id"] for e in json.load(h)["jobs"]]

    def test_old_parked_entry_is_pruned(self):
        self.park("q-1", 7 * 3600)
        out = self.run_reaper()
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.jobs(), [])
        self.assertIn("pruned q-1", self.log())

    def test_dry_run_only_lists_the_prune(self):
        self.park("q-1", 7 * 3600)
        out = self.run_reaper("--dry-run")
        self.assertIn("would prune q-1", out.stdout)
        self.assertEqual(self.jobs(), ["q-1"])

    def test_queue_without_the_subcommand_is_skipped(self):
        old = os.path.join(self.queue, "old_heavy_queue.py")
        with open(old, "w") as h:
            h.write("import sys\nprint('usage: heavy_queue.py {wait,status}', file=sys.stderr)\nsys.exit(2)\n")
        os.environ["STALE_REAPER_QUEUE"] = old
        self.park("q-1", 7 * 3600)
        out = self.run_reaper()
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("prune-parked", self.log())
        self.assertEqual(self.jobs(), ["q-1"])


class Lease(Fixture):
    park, jobs = Queue.park, Queue.jobs

    def lease(self, job_id, pid):
        job = {"id": job_id, "session": "s1", "state": "running", "peak": 2900, "dur": 3600, "cores": 1,
               "created": time.time(), "pid": pid, "started": time.time(), "label": "dev server", "kind": "serve",
               "server": True}
        with open(os.path.join(self.queue, "state.json")) as h:
            data = json.load(h)
        data["jobs"].append(job)
        with open(os.path.join(self.queue, "state.json"), "w") as h:
            json.dump(data, h)

    def test_a_stopped_server_gives_back_its_lease_and_a_kept_one_keeps_it(self):
        self.park("q-9", 0)
        proc, port, _ = self.start()
        kept = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
        self.procs.append(kept)
        self.lease("q-1", proc.pid)
        self.lease("q-2", kept.pid)
        out = self.run_reaper()
        self.assertEqual(out.returncode, 0, out.stderr)
        proc.wait(timeout=10)
        self.assertEqual(self.jobs(), ["q-9", "q-2"])
        self.assertIn("queue: released q-1", self.log())


class VmCheck(Fixture):
    def test_idle_check_result_is_logged(self):
        out = self.run_reaper()
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("vm: status unknown", self.log())


class Round1(Fixture):
    def test_b1_short_requests_between_checks_are_use(self):
        # A request every 2 s for 10 min; 1.4 ms CPU each, as measured for a light web request (recheck B1).
        os.environ["STALE_REAPER_IDLE"] = "1200"
        proc, port, _ = self.start("close,work:1.4")
        now = time.time()
        reaper.reap(now=now)
        reaper.reap(now=now + 600)
        for _ in range(300):
            with socket.create_connection(("127.0.0.1", port)) as c:
                c.sendall(b"GET / HTTP/1.0\r\n\r\n")
                c.recv(1)
        reaper.reap(now=now + 1200)
        self.assertIsNone(proc.poll())

    def test_idle_cpu_under_the_threshold_still_goes_stale(self):
        os.environ["STALE_REAPER_IDLE"] = "600"
        proc, port, _ = self.start("close,work:500")
        now = time.time()
        reaper.reap(now=now)
        with socket.create_connection(("127.0.0.1", port)) as c:
            c.sendall(b"x")
            c.recv(1)
        reaper.reap(now=now + 600)
        proc.wait(timeout=10)

    def test_threshold_default_is_set(self):
        self.assertEqual(reaper.CPU_CAP, 2.0)

    def test_b1_quiet_server_still_stops(self):
        os.environ["STALE_REAPER_IDLE"] = "600"
        proc, _, _ = self.start("close")
        now = time.time()
        reaper.reap(now=now)
        reaper.reap(now=now + 600)
        proc.wait(timeout=10)

    def test_m3_failed_established_read_is_use(self):
        fake = os.path.join(self.dir, "lsof")
        with open(fake, "w") as h:
            h.write('#!/bin/sh\ncase "$*" in *ESTABLISHED*) exit 2;; esac\nexec lsof "$@"\n')
        os.chmod(fake, 0o755)
        os.environ["STALE_REAPER_LSOF"] = fake
        proc, _, _ = self.start()
        out = self.run_reaper()
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIsNone(proc.poll())

    def test_b5_shell_child_is_not_in_the_kill_set(self):
        proc, port, _ = self.start("shellchild")
        shell_file = os.path.join(self.dir, "port-0.shell")
        end = time.time() + 5
        while not os.path.exists(shell_file) and time.time() < end:
            time.sleep(0.05)
        with open(shell_file) as h:
            shell = int(h.read())
        self.run_reaper()
        proc.wait(timeout=10)
        self.assertTrue(alive(shell))

    def test_l3_corrupt_state_entry_does_not_crash(self):
        os.makedirs(self.state, exist_ok=True)
        proc, _, _ = self.start()
        key = f"{proc.pid}:{reaper.start_time(proc.pid)}"
        with open(os.path.join(self.state, "stale-serve-reaper.json"), "w") as h:
            json.dump({"servers": {key: [1, 2]}}, h)
        out = self.run_reaper()
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_l4_usage_error_is_not_a_missing_command(self):
        fake = os.path.join(self.dir, "queue.py")
        with open(fake, "w") as h:
            h.write("import sys\nprint('usage: heavy_queue.py prune-parked [--dry-run] [hours]', file=sys.stderr)\n"
                    "sys.exit(2)\n")
        os.environ["STALE_REAPER_QUEUE"] = fake
        self.run_reaper()
        self.assertIn("prune-parked failed", self.log())

    def test_l7_log_is_rotated(self):
        os.makedirs(self.state, exist_ok=True)
        path = os.path.join(self.state, "stale-serve-reaper.log")
        with open(path, "w") as h:
            h.write("x" * 2000)
        os.environ["STALE_REAPER_LOG_MAX"] = "1000"
        self.run_reaper()
        self.assertTrue(os.path.exists(path + ".1"))
        self.assertLess(os.path.getsize(path), 1000)


class Round2(Fixture):
    def quiet_then(self, proc, action):
        os.environ["STALE_REAPER_IDLE"] = "1200"
        now = time.time()
        reaper.reap(now=now)
        reaper.reap(now=now + 600)
        action()
        reaper.reap(now=now + 1200)

    def request(self, port):
        with socket.create_connection(("127.0.0.1", port)) as c:
            c.sendall(b"GET / HTTP/1.0\r\n\r\n")
            c.recv(1)

    def test_b1_log_growth_is_use(self):
        log = open(os.path.join(self.dir, "serve.log"), "w")
        self.addCleanup(log.close)
        proc, port, _ = self.start("close,log", stdout=log)
        self.quiet_then(proc, lambda: self.request(port))
        self.assertIsNone(proc.poll())

    def test_b1_quiet_log_server_goes_stale(self):
        log = open(os.path.join(self.dir, "serve.log"), "w")
        self.addCleanup(log.close)
        proc, _, _ = self.start("close,log", stdout=log)
        self.quiet_then(proc, lambda: None)
        proc.wait(timeout=10)

    def test_threshold_is_three_times_the_lowest_delta(self):
        self.assertEqual(reaper.cpu_threshold(None), reaper.CPU_CAP)
        self.assertEqual(reaper.cpu_threshold(0.0), reaper.CPU_FLOOR)
        self.assertAlmostEqual(reaper.cpu_threshold(0.3), 0.9)
        self.assertEqual(reaper.cpu_threshold(5.0), reaper.CPU_CAP)
        self.assertEqual((reaper.CPU_FLOOR, reaper.CPU_CAP), (0.05, 2.0))

    def test_cpu_over_the_learned_threshold_is_use(self):
        proc, port, _ = self.start("close,work:200")
        self.quiet_then(proc, lambda: self.request(port))
        self.assertIsNone(proc.poll())

    def test_n3_wrapper_parent_of_the_same_worktree_stops_too(self):
        wrapper = os.path.join(os.path.dirname(self.tree), "devwrap")
        with open(wrapper, "w") as h:
            h.write(FAKE_DEV_WRAPPER)
        proc, port, _ = self.start(argv_prefix=(sys.executable, wrapper, "serve"))
        self.run_reaper()
        self.assertEqual(proc.wait(timeout=10), -signal.SIGTERM)
        self.assertFalse(self.listening(port))

    def test_n3_wrapper_parent_of_another_worktree_stays(self):
        other = os.path.join(self.repo, ".worktrees", "other")
        os.makedirs(other)
        wrapper = os.path.join(other, "devwrap")
        with open(wrapper, "w") as h:
            h.write(FAKE_DEV_WRAPPER)
        proc, port, _ = self.start(argv_prefix=(sys.executable, wrapper, "serve"), cwd=self.tree)
        self.run_reaper()
        end = time.time() + 10
        while time.time() < end and self.listening(port):
            time.sleep(0.2)
        self.assertIsNone(proc.poll())


APP_PYTHON = os.environ.get("REAPER_TEST_PYTHON", sys.executable)
APP = ("async def app(scope, receive, send):\n"
       "    await send({'type': 'http.response.start', 'status': 200, 'headers': []})\n"
       "    await send({'type': 'http.response.body', 'body': b'ok'})\n")


def has_uvicorn():
    return os.path.exists(APP_PYTHON) and subprocess.run(
        [APP_PYTHON, "-c", "import uvicorn"], capture_output=True).returncode == 0


@unittest.skipUnless(has_uvicorn(), "needs a Python with uvicorn")
class RealUvicorn(Fixture):
    def serve(self, stdout):
        with open(os.path.join(self.tree, "app.py"), "w") as h:
            h.write(APP)
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        proc = subprocess.Popen([APP_PYTHON, "-m", "uvicorn", "app:app", "--port", str(port)], cwd=self.tree,
                                stdout=stdout, stderr=stdout)
        self.procs.append(proc)
        end = time.time() + 30
        while not self.listening(port):
            if time.time() > end:
                self.fail("uvicorn did not start")
            time.sleep(0.2)
        return proc, port

    def run_case(self, stdout):
        import urllib.request
        proc, port = self.serve(stdout)
        os.environ["STALE_REAPER_IDLE"] = "1200"
        now = time.time()
        reaper.reap(now=now)
        reaper.reap(now=now + 600)
        for _ in range(300):
            urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5).read()
        reaper.reap(now=now + 1200)
        self.assertIsNone(proc.poll())

    def test_one_request_per_2_s_with_a_log_file_stays_alive(self):
        log = open(os.path.join(self.dir, "uvicorn.log"), "w")
        self.addCleanup(log.close)
        self.run_case(log)

    def test_one_request_per_2_s_without_a_log_stays_alive(self):
        self.run_case(subprocess.DEVNULL)


class Round3(Fixture):
    def test_r1_sleep_gap_does_not_pull_the_threshold_to_the_floor(self):
        lowest, used = None, []
        rises = [(600, 1.2)] * 3 + [(8 * 3600, 0.01)] + [(600, 1.2)] * 12
        for span, rise in rises:
            busy, lowest = reaper.cpu_step(rise, span, lowest)
            used.append(busy)
        self.assertEqual(used, [False] * len(rises))
        self.assertAlmostEqual(lowest, 1.2)
        self.assertEqual(reaper.cpu_threshold(lowest), reaper.CPU_CAP)

    def test_r1_rate_is_per_10_min_of_wall_time(self):
        self.assertEqual(reaper.cpu_step(0.3, 60, 0.0)[0], True)
        self.assertEqual(reaper.cpu_step(0.04, 600, 0.0)[0], False)
        self.assertEqual(reaper.cpu_step(0.01, 60, None)[1], None)
        self.assertEqual(reaper.cpu_step(0.01, 1500, None)[1], None)
        self.assertAlmostEqual(reaper.cpu_step(0.5, 900, None)[1], 0.5 * 600 / 900)

    def test_r1_sleep_between_real_runs_keeps_the_baseline(self):
        os.environ["STALE_REAPER_IDLE"] = "100000"
        proc, port, _ = self.start("close,work:500")
        now = time.time()
        reaper.reap(now=now)
        with socket.create_connection(("127.0.0.1", port)) as c:
            c.sendall(b"x")
            c.recv(1)
        reaper.reap(now=now + 600)
        reaper.reap(now=now + 600 + 8 * 3600)
        with open(os.path.join(self.state, "stale-serve-reaper.json")) as h:
            entry = next(iter(json.load(h)["servers"].values()))
        self.assertGreater(entry["lowest"], 0.3)


class Round4(Fixture):
    def test_r6_zero_rate_is_learned_as_the_ps_step_not_0(self):
        self.assertEqual(reaper.cpu_step(0.0, 600, None)[1], reaper.CPU_STEP)
        self.assertEqual(reaper.cpu_step(0.0, 600, 1.2)[1], reaper.CPU_STEP)
        self.assertGreater(reaper.CPU_STEP, 0)

    def test_r6_child_exit_counts_as_use_and_teaches_nothing(self):
        os.environ["STALE_REAPER_IDLE"] = "1200"
        proc, _, child = self.start("burnchild")
        time.sleep(1.0)
        now = time.time()
        reaper.reap(now=now)
        os.kill(child, signal.SIGKILL)
        time.sleep(0.5)
        reaper.reap(now=now + 600)
        with open(os.path.join(self.state, "stale-serve-reaper.json")) as h:
            entry = next(iter(json.load(h)["servers"].values()))
        self.assertIsNone(entry["lowest"])
        self.assertEqual(entry["idle_since"], now + 600)
        reaper.reap(now=now + 1200)
        self.assertIsNone(proc.poll())
        reaper.reap(now=now + 1800)
        proc.wait(timeout=10)


if __name__ == "__main__":
    unittest.main()
