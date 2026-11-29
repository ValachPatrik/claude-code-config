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
import colima_ondemand as co  # noqa: E402

SCRIPT = os.path.join(HERE, "colima_ondemand.py")
# Copied from `colima list --json` on this laptop, 2026-11-24.
RUNNING = '{"name":"default","status":"Running","arch":"aarch64","cpus":2,"memory":4294967296,"disk":21474836480,"runtime":"docker"}'
STOPPED = RUNNING.replace('"Running"', '"Stopped"')

FAKE_PG = r'''
import socket, sys
s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("127.0.0.1", int(sys.argv[1]))); s.listen(8)
mode, held = sys.argv[2], []
while True:
    c, _ = s.accept()
    if mode == "hold":
        held.append(c)
        continue
    if mode == "pg":
        c.recv(8); c.sendall(b"N")
    c.close()
'''

FAKE_COLIMA = """#!/bin/sh
echo "colima $*" >> "$FAKE_LOG"
case "$1" in
  list) cat "$FAKE_STATUS" ;;
  start) sleep "${FAKE_START_DELAY:-0}"; printf '%s\\n' '""" + RUNNING + """' > "$FAKE_STATUS" ;;
  stop) sleep "${FAKE_STOP_DELAY:-0}"; kill "$(cat "$FAKE_PG_PID" 2>/dev/null)" 2>/dev/null
        printf '%s\\n' '""" + STOPPED + """' > "$FAKE_STATUS" ;;
esac
"""

FAKE_DOCKER = """#!/bin/sh
echo "docker $*" >> "$FAKE_LOG"
case "$1" in
  ps) if [ -n "$FAKE_PS_FAIL" ]; then exit 1; fi
      if [ "$2" = "-a" ]; then cat "$FAKE_ALL"; else cat "$FAKE_CONTAINERS"; fi ;;
  exec) if [ -n "$FAKE_EXEC_FAIL" ]; then exit 1; fi; cat "$FAKE_PG_COUNT" ;;
  start) /usr/bin/python3 "$FAKE_PG" "$COLIMA_ONDEMAND_PORT" pg >/dev/null 2>&1 &
         echo $! > "$FAKE_PG_PID" ;;
esac
"""

# The ssh forward of a running Colima, as `lsof -nP -iTCP:55432 -FT` prints it (field shape copied from this laptop).
FAKE_LSOF = """#!/bin/sh
printf 'p97484\\nf11\\nTST=LISTEN\\n'
"""


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class Fixture(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.port = free_port()
        self.servers = []
        self.files = {name: os.path.join(self.dir, name) for name in
                      ("log", "status", "containers", "fakepg.py", "pg.pid", "ps", "colima", "docker", "all",
                       "count", "lsof")}
        with open(self.files["fakepg.py"], "w") as h:
            h.write(FAKE_PG)
        for name, body in (("colima", FAKE_COLIMA), ("docker", FAKE_DOCKER), ("lsof", FAKE_LSOF)):
            with open(self.files[name], "w") as h:
                h.write(body)
            os.chmod(self.files[name], 0o755)
        self.set_status(RUNNING)
        self.set_containers("test-pg\n")
        with open(self.files["all"], "w") as h:
            h.write("test-pg\ntest-pg2\n")
        with open(self.files["count"], "w") as h:
            h.write("0|0\n")
        self.set_ps("1 /sbin/launchd\n")
        open(self.files["log"], "w").close()
        queue = os.path.join(self.dir, "queue")
        os.makedirs(queue)
        with open(os.path.join(queue, "fake.ps"), "w") as h:
            h.write("1 0 %d 0:01.00\n" % (2048 * 1024))
        self.env = {
            "COLIMA_ONDEMAND_COLIMA": self.files["colima"], "COLIMA_ONDEMAND_DOCKER": self.files["docker"],
            "COLIMA_ONDEMAND_LSOF": self.files["lsof"],
            "COLIMA_ONDEMAND_PORT": str(self.port), "COLIMA_ONDEMAND_STATE": os.path.join(self.dir, "state"),
            "COLIMA_ONDEMAND_PS_FILE": self.files["ps"], "COLIMA_ONDEMAND_WAIT": "2", "COLIMA_ONDEMAND_READY_WAIT": "10",
            "COLIMA_ONDEMAND_POLL": "0.2", "COLIMA_ONDEMAND_CONTAINERS": "test-pg,test-pg2",
            "FAKE_LOG": self.files["log"], "FAKE_STATUS": self.files["status"], "FAKE_CONTAINERS": self.files["containers"],
            "FAKE_PG": self.files["fakepg.py"], "FAKE_PG_PID": self.files["pg.pid"],
            "FAKE_ALL": self.files["all"], "FAKE_PG_COUNT": self.files["count"],
            "HEAVY_QUEUE_HOME": queue, "HEAVY_QUEUE_PS_FILE": os.path.join(queue, "fake.ps"),
            "HEAVY_QUEUE_PRESSURE": "1", "HEAVY_QUEUE_TOTAL_MB": "16384",
        }
        self.old_env = dict(os.environ)
        os.environ.update(self.env)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old_env)
        for proc in self.servers:
            proc.kill()
            proc.wait()
        try:
            with open(self.files["pg.pid"]) as h:
                os.kill(int(h.read().strip()), signal.SIGKILL)
        except (OSError, ValueError):
            pass

    def script(self, body):
        path = os.path.join(self.dir, f"script{len(os.listdir(self.dir))}")
        with open(path, "w") as h:
            h.write("#!/bin/sh\n" + body + "\n")
        os.chmod(path, 0o755)
        return path

    def set_status(self, line):
        with open(self.files["status"], "w") as h:
            h.write(line + "\n")

    def set_containers(self, text):
        with open(self.files["containers"], "w") as h:
            h.write(text)

    def set_ps(self, text):
        with open(self.files["ps"], "w") as h:
            h.write(text)

    def set_outside_mb(self, mb):
        with open(self.env["HEAVY_QUEUE_PS_FILE"], "w") as h:
            h.write("1 0 %d 0:01.00\n" % (mb * 1024))

    def serve(self, mode):
        proc = subprocess.Popen([sys.executable, self.files["fakepg.py"], str(self.port), mode])
        self.servers.append(proc)
        with open(self.files["pg.pid"], "w") as h:
            h.write(str(proc.pid))
        end = time.time() + 5
        while time.time() < end:
            try:
                socket.create_connection(("127.0.0.1", self.port), 0.2).close()
                return proc
            except OSError:
                time.sleep(0.05)
        self.fail("fake server did not start")

    def calls(self):
        with open(self.files["log"]) as h:
            return h.read().splitlines()

    def run_script(self, *args):
        return subprocess.run([sys.executable, SCRIPT, *args], capture_output=True, text=True, env=dict(os.environ),
                              timeout=60)

    def state(self):
        with open(os.path.join(self.env["COLIMA_ONDEMAND_STATE"], "colima-ondemand.json")) as h:
            return json.load(h)


class NeedsPostgres(unittest.TestCase):
    def test_markers(self):
        cases = {
            "TEST_POSTGRES_URL=postgresql://u@127.0.0.1:55432/x pytest test/a.py": True,
            "export TEST_POSTGRES_URL=x && pytest": True,
            "pytest -m postgres": True,
            "pytest -m 'postgres and not slow' test/": True,
            'uv run pytest -m "postgres"': True,
            "psql -h 127.0.0.1 -p 55432 -U app": True,
            "pytest -m 'not postgres'": False,
            'pytest -m "not postgres and not slow"': False,
            "pytest test/": False,
            "pytest -m slow": False,
            "echo 554320": False,
            "ls": False,
        }
        for text, want in cases.items():
            self.assertEqual(co.needs_postgres(text), want, text)
        self.assertEqual(len(cases), 12)


class Probe(Fixture):
    def test_closed_port_is_not_ready(self):
        self.assertFalse(co.postgres_ready(self.port))

    def test_forward_without_postgres_is_not_ready(self):
        self.serve("close")
        self.assertFalse(co.postgres_ready(self.port))

    def test_postgres_answer_is_ready(self):
        self.serve("pg")
        self.assertTrue(co.postgres_ready(self.port))


class Ensure(Fixture):
    def test_ready_postgres_needs_no_colima_call(self):
        self.serve("pg")
        out = self.run_script("ensure")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.calls(), [])
        self.assertIn("last_use", self.state())

    def test_stopped_colima_starts_at_the_set_size_then_containers(self):
        self.set_status(STOPPED)
        out = self.run_script("ensure")
        self.assertEqual(out.returncode, 0, out.stderr)
        calls = self.calls()
        self.assertIn("colima start --cpu 2 --memory 4", calls)
        self.assertIn("docker start test-pg test-pg2", calls)
        self.assertLess(calls.index("colima start --cpu 2 --memory 4"),
                        calls.index("docker start test-pg test-pg2"))
        self.assertTrue(co.postgres_ready(self.port))

    def test_running_colima_with_stopped_containers_starts_only_containers(self):
        out = self.run_script("ensure")
        self.assertEqual(out.returncode, 0, out.stderr)
        calls = self.calls()
        self.assertNotIn("colima start --cpu 2 --memory 4", calls)
        self.assertIn("docker start test-pg test-pg2", calls)

    def test_low_memory_waits_then_fails_without_start(self):
        self.set_status(STOPPED)
        self.set_outside_mb(15 * 1024 + 600)
        began = time.time()
        out = self.run_script("ensure")
        self.assertEqual(out.returncode, 125)
        self.assertIn("colima-ondemand:", out.stderr)
        self.assertIn("needs 1 GB", out.stderr)
        self.assertGreaterEqual(time.time() - began, 2)
        self.assertNotIn("colima start --cpu 2 --memory 4", self.calls())

    def test_critical_pressure_blocks_the_start(self):
        self.set_status(STOPPED)
        os.environ["HEAVY_QUEUE_PRESSURE"] = "4"
        out = self.run_script("ensure")
        self.assertEqual(out.returncode, 125)
        self.assertNotIn("colima start --cpu 2 --memory 4", self.calls())

    def test_port_that_never_answers_fails(self):
        os.environ["COLIMA_ONDEMAND_READY_WAIT"] = "1"
        os.environ["FAKE_PG"] = os.path.join(self.dir, "missing.py")
        out = self.run_script("ensure")
        self.assertEqual(out.returncode, 125)
        self.assertIn("does not answer", out.stderr)


class IdleCheck(Fixture):
    def test_idle_for_the_window_stops_colima(self):
        os.environ["COLIMA_ONDEMAND_IDLE"] = "0"
        result = co.idle_check(now=1000.0)
        self.assertEqual(result, "stopped")
        self.assertIn("colima stop", self.calls())

    def test_first_idle_sighting_starts_the_window(self):
        result = co.idle_check(now=1000.0)
        self.assertEqual(result, "idle 0 min")
        self.assertNotIn("colima stop", self.calls())
        self.assertEqual(co.idle_check(now=1000.0 + 600), "idle 10 min")
        self.assertEqual(co.idle_check(now=1000.0 + 1200), "stopped")
        self.assertIn("colima stop", self.calls())

    def test_gap_in_checks_restarts_the_window(self):
        co.idle_check(now=1000.0)
        self.assertEqual(co.idle_check(now=1000.0 + 3600), "idle 0 min")
        self.assertNotIn("colima stop", self.calls())

    def test_established_connection_is_use_when_clients_cannot_be_counted(self):
        os.environ.update(COLIMA_ONDEMAND_IDLE="0", COLIMA_ONDEMAND_LSOF="lsof", FAKE_EXEC_FAIL="1")
        self.serve("hold")
        client = socket.create_connection(("127.0.0.1", self.port))
        try:
            time.sleep(0.2)
            self.assertIn(f"connection to port {self.port}", co.idle_check(now=1000.0))
        finally:
            client.close()
        self.assertNotIn("colima stop", self.calls())

    def test_idle_clients_and_an_established_socket_are_not_use(self):
        os.environ.update(COLIMA_ONDEMAND_IDLE="0",
                          COLIMA_ONDEMAND_LSOF=self.script("printf 'p97484\\nf11\\nTST=ESTABLISHED\\n'"))
        with open(self.files["count"], "w") as h:
            h.write("0|28\n")
        self.assertEqual(co.use_reasons(), [])
        self.assertEqual(co.idle_check(now=1000.0), "stopped")

    def test_busy_client_among_idle_ones_is_use(self):
        os.environ["COLIMA_ONDEMAND_IDLE"] = "0"
        with open(self.files["count"], "w") as h:
            h.write("1|28\n")
        self.assertIn("1 busy client(s) on test-pg", co.use_reasons())

    def test_client_query_counts_recent_idle_clients_by_the_idle_window(self):
        self.assertIn("make_interval(secs => 1200)", co.client_query(1200))
        self.assertIn("<> 'idle'", co.client_query(1200))

    def test_postgres_job_process_is_use(self):
        os.environ["COLIMA_ONDEMAND_IDLE"] = "0"
        self.set_ps("4242 /bin/zsh -c cd backend && export TEST_POSTGRES_URL=x && pytest -m postgres\n")
        self.assertTrue(co.idle_check(now=1000.0).startswith("in use"))
        self.assertNotIn("colima stop", self.calls())

    def test_ensure_line_in_a_shell_is_use(self):
        os.environ["COLIMA_ONDEMAND_IDLE"] = "0"
        self.set_ps(f"4242 /bin/zsh -c '{SCRIPT}' ensure || exit 125\n")
        self.assertTrue(co.idle_check(now=1000.0).startswith("in use"))

    def test_other_container_is_use(self):
        os.environ["COLIMA_ONDEMAND_IDLE"] = "0"
        self.set_containers("test-pg\nsandbox-pg-app\n")
        self.assertTrue(co.idle_check(now=1000.0).startswith("in use"))
        self.assertNotIn("colima stop", self.calls())

    def test_recent_ensure_is_use(self):
        os.environ["COLIMA_ONDEMAND_IDLE"] = "1200"
        co.idle_check(now=1000.0)
        co.mark_use(now=1500.0)
        self.assertEqual(co.idle_check(now=2300.0), "idle 13 min")

    def test_stopped_colima_is_left_alone(self):
        self.set_status(STOPPED)
        os.environ["COLIMA_ONDEMAND_IDLE"] = "0"
        self.assertEqual(co.idle_check(now=1000.0), "not running")
        self.assertEqual([c for c in self.calls() if not c.startswith("colima list")], [])

    def test_dry_run_does_not_stop_or_write(self):
        os.environ["COLIMA_ONDEMAND_IDLE"] = "0"
        self.assertEqual(co.idle_check(now=1000.0, dry_run=True), "would stop")
        self.assertNotIn("colima stop", self.calls())
        self.assertFalse(os.path.exists(os.path.join(self.env["COLIMA_ONDEMAND_STATE"], "colima-ondemand.json")))

    def test_busy_start_lock_skips_the_stop(self):
        os.environ["COLIMA_ONDEMAND_IDLE"] = "0"
        with co.start_lock(blocking=True):
            self.assertEqual(co.idle_check(now=1000.0), "starting")
        self.assertNotIn("colima stop", self.calls())

    def test_unreadable_status_is_left_alone(self):
        self.set_status("not json")
        os.environ["COLIMA_ONDEMAND_IDLE"] = "0"
        self.assertEqual(co.idle_check(now=1000.0), "status unknown")
        self.assertNotIn("colima stop", self.calls())


class FixRound1(Fixture):
    def test_m1_use_seen_under_the_lock_cancels_the_stop(self):
        os.environ["COLIMA_ONDEMAND_IDLE"] = "0"
        answers = iter([[], ["connection to port"]])
        original = co.use_reasons
        co.use_reasons = lambda: next(answers)
        try:
            self.assertTrue(co.idle_check(now=1000.0).startswith("in use"))
        finally:
            co.use_reasons = original
        self.assertNotIn("colima stop", self.calls())

    def test_m1_ensure_marked_after_the_first_read_cancels_the_stop(self):
        os.environ["COLIMA_ONDEMAND_IDLE"] = "1200"
        co.idle_check(now=1000.0)
        original = co.use_reasons
        co.use_reasons = lambda: (co.mark_use(now=2299.0), [])[1]
        try:
            self.assertEqual(co.idle_check(now=2300.0), "idle 0 min")
        finally:
            co.use_reasons = original
        self.assertNotIn("colima stop", self.calls())

    def test_b2_ensure_during_a_stop_waits_and_starts_again(self):
        self.serve("pg")
        os.environ.update(COLIMA_ONDEMAND_IDLE="0", FAKE_STOP_DELAY="3", COLIMA_ONDEMAND_WAIT="20")
        stopper = subprocess.Popen([sys.executable, SCRIPT, "idle-check"], env=dict(os.environ),
                                   stdout=subprocess.PIPE, text=True)
        time.sleep(1.2)
        out = self.run_script("ensure")
        stopper.communicate(timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertTrue(co.postgres_ready(self.port))
        self.assertIn("colima start --cpu 2 --memory 4", self.calls())

    def test_b6_busy_lock_is_bounded(self):
        os.environ["COLIMA_ONDEMAND_WAIT"] = "1"
        with co.start_lock(blocking=True):
            began = time.time()
            out = self.run_script("ensure")
        self.assertEqual(out.returncode, 125)
        self.assertIn("busy", out.stderr)
        self.assertLess(time.time() - began, 10)

    def test_m2_slow_colima_start_is_not_killed_and_not_doubled(self):
        self.set_status(STOPPED)
        os.environ.update(FAKE_START_DELAY="6", COLIMA_ONDEMAND_START_WAIT="1")
        out = self.run_script("ensure")
        self.assertEqual(out.returncode, 125)
        self.assertIn("still starting", out.stderr)
        again = self.run_script("ensure")
        self.assertEqual(again.returncode, 125)
        self.assertEqual(self.calls().count("colima start --cpu 2 --memory 4"), 1)
        end = time.time() + 15
        while time.time() < end and "Running" not in open(self.files["status"]).read():
            time.sleep(0.2)
        self.assertIn("Running", open(self.files["status"]).read())

    def test_b8_unknown_status_does_not_start(self):
        self.set_status("not json")
        os.environ["COLIMA_ONDEMAND_DOCKER"] = "/usr/bin/true"
        out = self.run_script("ensure")
        self.assertEqual(out.returncode, 125)
        self.assertNotIn("colima start --cpu 2 --memory 4", self.calls())

    def test_l1_starts_only_containers_that_exist(self):
        with open(self.files["all"], "w") as h:
            h.write("test-pg\n")
        out = self.run_script("ensure")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("docker start test-pg", self.calls())

    def test_postgres_client_backend_is_use(self):
        os.environ["COLIMA_ONDEMAND_IDLE"] = "0"
        with open(self.files["count"], "w") as h:
            h.write("2|2\n")
        self.assertTrue(co.idle_check(now=1000.0).startswith("in use"))
        self.assertNotIn("colima stop", self.calls())

    def test_failed_postgres_query_is_use(self):
        os.environ.update(COLIMA_ONDEMAND_IDLE="0", FAKE_EXEC_FAIL="1")
        self.assertTrue(co.idle_check(now=1000.0).startswith("in use"))
        self.assertNotIn("colima stop", self.calls())

    def test_live_docker_exec_process_is_use(self):
        os.environ["COLIMA_ONDEMAND_IDLE"] = "0"
        self.set_ps("4242 docker exec -i test-pg psql -U app\n")
        self.assertTrue(co.idle_check(now=1000.0).startswith("in use"))

    def test_m3_failed_docker_ps_is_use(self):
        os.environ.update(COLIMA_ONDEMAND_IDLE="0", FAKE_PS_FAIL="1")
        self.assertTrue(co.idle_check(now=1000.0).startswith("in use"))
        self.assertNotIn("colima stop", self.calls())

    def test_m3_failed_lsof_is_use(self):
        os.environ.update(COLIMA_ONDEMAND_IDLE="0", COLIMA_ONDEMAND_LSOF=self.script("echo 'lsof: WARNING' >&2; exit 1"))
        self.assertTrue(co.idle_check(now=1000.0).startswith("in use"))

    def test_m3_failed_ps_is_use(self):
        os.environ.update(COLIMA_ONDEMAND_IDLE="0", COLIMA_ONDEMAND_PS_FILE=os.path.join(self.dir, "missing"))
        self.assertTrue(co.idle_check(now=1000.0).startswith("in use"))

    def test_l6_future_last_use_is_clamped(self):
        os.environ["COLIMA_ONDEMAND_IDLE"] = "1200"
        co.idle_check(now=1000.0)
        co.mark_use(now=10 ** 10)
        self.assertEqual(co.idle_check(now=1600.0), "idle 0 min")
        self.assertEqual(co.idle_check(now=2900.0), "stopped")


class MarkersRound1(unittest.TestCase):
    def test_b4_b7_markers(self):
        cases = {
            "uv run pytest -mpostgres test/drawings": True,
            'PYTEST_ADDOPTS="-m postgres" uv run pytest test/drawings': True,
            'uv run pytest --override-ini="addopts=-m postgres" test/drawings': True,
            "docker exec test-pg psql -U app": True,
            "psql postgresql://app@127.0.0.1:55432/app": True,
            "psql -h 127.0.0.1 -p 55432": True,
            "pg_dump --port=55432 app": True,
            "kill 55432": False,
            "gh run view 55432": False,
            'PYTEST_ADDOPTS="-m not postgres" pytest': False,
            "docker exec other-container ls": False,
        }
        for text, want in cases.items():
            self.assertEqual(co.needs_postgres(text), want, text)
        self.assertEqual(len(cases), 11)


class Round2(Fixture):
    def test_n1_no_socket_on_the_port_is_idle_when_docker_answers(self):
        os.environ.update(COLIMA_ONDEMAND_IDLE="0", COLIMA_ONDEMAND_LSOF=self.script("exit 1"))
        self.assertEqual(co.idle_check(now=1000.0), "stopped")

    def test_n1_no_socket_and_no_docker_answer_is_use(self):
        os.environ.update(COLIMA_ONDEMAND_IDLE="0", COLIMA_ONDEMAND_LSOF=self.script("exit 1"), FAKE_PS_FAIL="1")
        self.assertTrue(co.idle_check(now=1000.0).startswith("in use"))
        self.assertNotIn("colima stop", self.calls())

    def test_n1_no_socket_but_a_client_is_use(self):
        os.environ.update(COLIMA_ONDEMAND_IDLE="0", COLIMA_ONDEMAND_LSOF=self.script("exit 1"))
        with open(self.files["count"], "w") as h:
            h.write("1|1\n")
        self.assertTrue(co.idle_check(now=1000.0).startswith("in use"))

    def test_n2_reused_start_pid_does_not_block_a_start(self):
        self.set_status(STOPPED)
        sleeper = subprocess.Popen(["sleep", "60"])
        self.addCleanup(sleeper.kill)
        os.makedirs(self.env["COLIMA_ONDEMAND_STATE"], exist_ok=True)
        with open(os.path.join(self.env["COLIMA_ONDEMAND_STATE"], "colima-ondemand.json"), "w") as h:
            json.dump({"start_pid": sleeper.pid, "start_time": "Mon Jan  1 00:00:00 2024"}, h)
        out = self.run_script("ensure")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("colima start --cpu 2 --memory 4", self.calls())

    def test_n2_start_record_is_cleared_after_the_start(self):
        self.set_status(STOPPED)
        out = self.run_script("ensure")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertNotIn("start_pid", self.state())

    def test_b3_failed_ensure_still_marks_use(self):
        self.set_status("not json")
        out = self.run_script("ensure")
        self.assertEqual(out.returncode, 125)
        self.assertIn("last_use", self.state())


if __name__ == "__main__":
    unittest.main()
