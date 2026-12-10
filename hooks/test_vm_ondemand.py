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
import vm_ondemand as co  # noqa: E402
from test_heavy_queue import vm_stat_file  # noqa: E402

SCRIPT = os.path.join(HERE, "vm_ondemand.py")
RUNNING = "Running"
STOPPED = "Stopped"

FAKE_DB = r'''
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

FAKE_VM = """#!/bin/sh
echo "vm $*" >> "$FAKE_LOG"
case "$1" in
  status) case "$(cat "$FAKE_STATUS")" in Running) exit 0 ;; Stopped) exit 1 ;; *) exit 127 ;; esac ;;
  start) sleep "${FAKE_START_DELAY:-0}"; printf '%s\\n' '""" + RUNNING + """' > "$FAKE_STATUS" ;;
  stop) sleep "${FAKE_STOP_DELAY:-0}"; kill "$(cat "$FAKE_DB_PID" 2>/dev/null)" 2>/dev/null
        printf '%s\\n' '""" + STOPPED + """' > "$FAKE_STATUS" ;;
esac
"""

FAKE_ENGINE = """#!/bin/sh
echo "engine $*" >> "$FAKE_LOG"
case "$1" in
  ps) if [ -n "$FAKE_PS_FAIL" ]; then exit 1; fi
      cat "$FAKE_CONTAINERS" ;;
  info) if [ -n "$FAKE_INFO_FAIL" ]; then exit 1; fi
        grep -q 'Running' "$FAKE_STATUS" ;;
esac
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
                      ("log", "status", "containers", "fakedb.py", "pg.pid", "vm", "engine")}
        with open(self.files["fakedb.py"], "w") as h:
            h.write(FAKE_DB)
        for name, body in (("vm", FAKE_VM), ("engine", FAKE_ENGINE)):
            with open(self.files[name], "w") as h:
                h.write(body)
            os.chmod(self.files[name], 0o755)
        self.set_status(RUNNING)
        self.set_containers("")
        open(self.files["log"], "w").close()
        queue = os.path.join(self.dir, "queue")
        os.makedirs(queue)
        with open(os.path.join(queue, "fake.ps"), "w") as h:
            h.write("1 0 %d 0:01.00\n" % (2048 * 1024))
        self.config = os.path.join(self.dir, "config.json")
        self.write_config()
        self.env = {
            "CLAUDE_HOOKS_CONFIG": self.config,
            "VM_ONDEMAND_PORT": str(self.port), "VM_ONDEMAND_STATE": os.path.join(self.dir, "state"),
            "VM_ONDEMAND_WAIT": "2", "VM_ONDEMAND_READY_WAIT": "10",
            "VM_ONDEMAND_POLL": "0.2",
            "FAKE_LOG": self.files["log"], "FAKE_STATUS": self.files["status"], "FAKE_CONTAINERS": self.files["containers"],
            "FAKE_DB": self.files["fakedb.py"], "FAKE_DB_PID": self.files["pg.pid"],
            "HEAVY_QUEUE_HOME": queue, "HEAVY_QUEUE_PS_FILE": os.path.join(queue, "fake.ps"),
            "HEAVY_QUEUE_PRESSURE": "1", "HEAVY_QUEUE_TOTAL_MB": "16384",
            "HEAVY_QUEUE_VM_STAT_FILE": vm_stat_file(2048, queue),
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

    def write_config(self, **override):
        vm, engine = self.files["vm"], self.files["engine"]
        section = {"start_command": [vm, "start", "--cpu", "{cpu}", "--memory", "{memory_gb}"],
                   "stop_command": [vm, "stop"], "status_command": [vm, "status"],
                   "ready_command": [engine, "info"], "list_command": [engine, "ps"],
                   "env_marker": "TEST_DB_URL", "db_clients": ["dbcli", "dbdump"], "db_mark": "db", **override}
        with open(self.config, "w") as h:
            json.dump({"vm_ondemand": section}, h)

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

    def set_outside_mb(self, mb):
        with open(self.env["HEAVY_QUEUE_PS_FILE"], "w") as h:
            h.write("1 0 %d 0:01.00\n" % (mb * 1024))
        vm_stat_file(mb, os.path.dirname(self.env["HEAVY_QUEUE_VM_STAT_FILE"]))

    def serve(self, mode):
        proc = subprocess.Popen([sys.executable, self.files["fakedb.py"], str(self.port), mode])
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
        with open(os.path.join(self.env["VM_ONDEMAND_STATE"], "vm-ondemand.json")) as h:
            return json.load(h)


class WordsFixture(unittest.TestCase):
    """Port and names for the word tests: a config file with db_clients, and the port from the environment."""

    def setUp(self):
        directory = tempfile.mkdtemp()
        path = os.path.join(directory, "config.json")
        with open(path, "w") as h:
            json.dump({"vm_ondemand": {"db_clients": ["dbcli", "dbdump"]}}, h)
        old = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))
        os.environ.update(CLAUDE_HOOKS_CONFIG=path, VM_ONDEMAND_PORT="50123")


class NeedsTestDb(WordsFixture):
    def test_markers(self):
        cases = {
            "TEST_DB_URL=dbproto://u@127.0.0.1:50123/x runner test/a.py": True,
            "export TEST_DB_URL=x && runner": True,
            "runner -m db": True,
            "runner -m 'db and not slow' test/": True,
            'uv run runner -m "db"': True,
            "dbcli -h 127.0.0.1 -p 50123 --user app": True,
            "runner -m 'not db'": False,
            'runner -m "not db and not slow"': False,
            "runner test/": False,
            "runner -m slow": False,
            "echo 501230": False,
            "ls": False,
        }
        for text, want in cases.items():
            self.assertEqual(co.needs_database(text), want, text)
        self.assertEqual(len(cases), 12)


class Ensure(Fixture):
    def test_running_vm_with_engine_answer_returns_at_once(self):
        out = self.run_script("ensure")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.calls(), ["vm status", "engine info"])
        self.assertIn("last_use", self.state())

    def test_stopped_vm_starts_at_the_set_size_then_waits_for_the_engine(self):
        self.set_status(STOPPED)
        out = self.run_script("ensure")
        self.assertEqual(out.returncode, 0, out.stderr)
        calls = self.calls()
        self.assertIn("vm start --cpu 1 --memory 0.5", calls)
        self.assertEqual(calls[-1], "engine info")
        self.assertLess(calls.index("vm start --cpu 1 --memory 0.5"), len(calls) - 1)
        self.assertEqual([c for c in calls if c.startswith("engine start")], [])

    def test_low_memory_waits_then_fails_without_start(self):
        self.set_status(STOPPED)
        self.set_outside_mb(15 * 1024 + 600)
        began = time.time()
        out = self.run_script("ensure")
        self.assertEqual(out.returncode, 125)
        self.assertIn("vm-ondemand:", out.stderr)
        self.assertIn("needs 1 GB", out.stderr)
        self.assertGreaterEqual(time.time() - began, 2)
        self.assertNotIn("vm start --cpu 1 --memory 0.5", self.calls())

    def test_critical_pressure_blocks_the_start(self):
        self.set_status(STOPPED)
        os.environ["HEAVY_QUEUE_PRESSURE"] = "4"
        out = self.run_script("ensure")
        self.assertEqual(out.returncode, 125)
        self.assertNotIn("vm start --cpu 1 --memory 0.5", self.calls())

    def test_engine_that_never_answers_fails(self):
        os.environ.update(VM_ONDEMAND_READY_WAIT="1", FAKE_INFO_FAIL="1")
        out = self.run_script("ensure")
        self.assertEqual(out.returncode, 125)
        self.assertIn("does not answer", out.stderr)
        self.assertNotIn("vm start --cpu 1 --memory 0.5", self.calls())


class IdleCheck(Fixture):
    def test_idle_for_the_window_stops_vm(self):
        os.environ["VM_ONDEMAND_IDLE"] = "0"
        result = co.idle_check(now=1000.0)
        self.assertEqual(result, "stopped")
        self.assertIn("vm stop", self.calls())

    def test_first_idle_sighting_starts_the_window(self):
        result = co.idle_check(now=1000.0)
        self.assertEqual(result, "idle 0 min")
        self.assertNotIn("vm stop", self.calls())
        self.assertEqual(co.idle_check(now=1000.0 + 600), "idle 10 min")
        self.assertEqual(co.idle_check(now=1000.0 + 1200), "stopped")
        self.assertIn("vm stop", self.calls())

    def test_gap_in_checks_restarts_the_window(self):
        co.idle_check(now=1000.0)
        self.assertEqual(co.idle_check(now=1000.0 + 3600), "idle 0 min")
        self.assertNotIn("vm stop", self.calls())

    def test_other_container_is_use(self):
        os.environ["VM_ONDEMAND_IDLE"] = "0"
        self.set_containers("test-db\nsandbox-db-app\n")
        self.assertTrue(co.idle_check(now=1000.0).startswith("in use"))
        self.assertNotIn("vm stop", self.calls())

    def test_running_container_is_one_reason_that_names_it(self):
        self.set_containers("sandbox-db-app\n")
        reasons = co.use_reasons()
        self.assertEqual(len(reasons), 1, reasons)
        self.assertIn("sandbox-db-app", reasons[0])

    def test_native_db_use_is_not_vm_use(self):
        os.environ["VM_ONDEMAND_IDLE"] = "0"
        self.serve("hold")
        client = socket.create_connection(("127.0.0.1", self.port))
        job = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)",
                                f"TEST_DB_URL=dbproto://app:app@localhost:{self.port}/app_test"])
        try:
            time.sleep(0.2)
            self.assertEqual(co.use_reasons(), [])
            self.assertEqual(co.idle_check(now=1000.0), "stopped")
        finally:
            client.close()
            job.kill()
            job.wait()

    def test_recent_ensure_is_use(self):
        os.environ["VM_ONDEMAND_IDLE"] = "1200"
        co.idle_check(now=1000.0)
        co.mark_use(now=1500.0)
        self.assertEqual(co.idle_check(now=2300.0), "idle 13 min")

    def test_stopped_vm_is_left_alone(self):
        self.set_status(STOPPED)
        os.environ["VM_ONDEMAND_IDLE"] = "0"
        self.assertEqual(co.idle_check(now=1000.0), "not running")
        self.assertEqual([c for c in self.calls() if not c.startswith("vm status")], [])

    def test_dry_run_does_not_stop_or_write(self):
        os.environ["VM_ONDEMAND_IDLE"] = "0"
        self.assertEqual(co.idle_check(now=1000.0, dry_run=True), "would stop")
        self.assertNotIn("vm stop", self.calls())
        self.assertFalse(os.path.exists(os.path.join(self.env["VM_ONDEMAND_STATE"], "vm-ondemand.json")))

    def test_busy_start_lock_skips_the_stop(self):
        os.environ["VM_ONDEMAND_IDLE"] = "0"
        with co.start_lock(blocking=True):
            self.assertEqual(co.idle_check(now=1000.0), "starting")
        self.assertNotIn("vm stop", self.calls())

    def test_unreadable_status_is_left_alone(self):
        self.set_status("unknown")
        os.environ["VM_ONDEMAND_IDLE"] = "0"
        self.assertEqual(co.idle_check(now=1000.0), "status unknown")
        self.assertNotIn("vm stop", self.calls())


class FixRound1(Fixture):
    def test_m1_use_seen_under_the_lock_cancels_the_stop(self):
        os.environ["VM_ONDEMAND_IDLE"] = "0"
        answers = iter([[], ["connection to port"]])
        original = co.use_reasons
        co.use_reasons = lambda: next(answers)
        try:
            self.assertTrue(co.idle_check(now=1000.0).startswith("in use"))
        finally:
            co.use_reasons = original
        self.assertNotIn("vm stop", self.calls())

    def test_m1_ensure_marked_after_the_first_read_cancels_the_stop(self):
        os.environ["VM_ONDEMAND_IDLE"] = "1200"
        co.idle_check(now=1000.0)
        original = co.use_reasons
        co.use_reasons = lambda: (co.mark_use(now=2299.0), [])[1]
        try:
            self.assertEqual(co.idle_check(now=2300.0), "idle 0 min")
        finally:
            co.use_reasons = original
        self.assertNotIn("vm stop", self.calls())

    def test_b2_ensure_during_a_stop_waits_and_starts_again(self):
        self.serve("pg")
        os.environ.update(VM_ONDEMAND_IDLE="0", FAKE_STOP_DELAY="3", VM_ONDEMAND_WAIT="20")
        stopper = subprocess.Popen([sys.executable, SCRIPT, "idle-check"], env=dict(os.environ),
                                   stdout=subprocess.PIPE, text=True)
        time.sleep(1.2)
        out = self.run_script("ensure")
        stopper.communicate(timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("vm start --cpu 1 --memory 0.5", self.calls())

    def test_b6_busy_lock_is_bounded(self):
        os.environ["VM_ONDEMAND_WAIT"] = "1"
        with co.start_lock(blocking=True):
            began = time.time()
            out = self.run_script("ensure")
        self.assertEqual(out.returncode, 125)
        self.assertIn("busy", out.stderr)
        self.assertLess(time.time() - began, 10)

    def test_m2_slow_vm_start_is_not_killed_and_not_doubled(self):
        self.set_status(STOPPED)
        os.environ.update(FAKE_START_DELAY="6", VM_ONDEMAND_START_WAIT="1")
        out = self.run_script("ensure")
        self.assertEqual(out.returncode, 125)
        self.assertIn("still starting", out.stderr)
        again = self.run_script("ensure")
        self.assertEqual(again.returncode, 125)
        self.assertEqual(self.calls().count("vm start --cpu 1 --memory 0.5"), 1)
        end = time.time() + 15
        while time.time() < end and "Running" not in open(self.files["status"]).read():
            time.sleep(0.2)
        self.assertIn("Running", open(self.files["status"]).read())

    def test_b8_unknown_status_does_not_start(self):
        self.set_status("unknown")
        out = self.run_script("ensure")
        self.assertEqual(out.returncode, 125)
        self.assertNotIn("vm start --cpu 1 --memory 0.5", self.calls())

    def test_m3_failed_container_list_is_use(self):
        os.environ.update(VM_ONDEMAND_IDLE="0", FAKE_PS_FAIL="1")
        self.assertTrue(co.idle_check(now=1000.0).startswith("in use"))
        self.assertNotIn("vm stop", self.calls())

    def test_l6_future_last_use_is_clamped(self):
        os.environ["VM_ONDEMAND_IDLE"] = "1200"
        co.idle_check(now=1000.0)
        co.mark_use(now=10 ** 10)
        self.assertEqual(co.idle_check(now=1600.0), "idle 0 min")
        self.assertEqual(co.idle_check(now=2900.0), "stopped")


class MarkersRound1(WordsFixture):
    def test_b4_b7_markers(self):
        cases = {
            "uv run runner -mdb test/unit": True,
            'PYTEST_ADDOPTS="-m db" uv run runner test/unit': True,
            'uv run runner --override-ini="addopts=-m db" test/unit': True,
            "ctl exec test-db dbcli --user app": False,
            "dbcli dbproto://app@127.0.0.1:50123/app": True,
            "dbcli -h 127.0.0.1 -p 50123": True,
            "dbdump --port=50123 app": True,
            "kill 50123": False,
            "gh run view 50123": False,
            'PYTEST_ADDOPTS="-m not db" runner': False,
            "ctl exec other-container ls": False,
        }
        for text, want in cases.items():
            self.assertEqual(co.needs_database(text), want, text)
        self.assertEqual(len(cases), 11)


class Round2(Fixture):
    def test_n2_reused_start_pid_does_not_block_a_start(self):
        self.set_status(STOPPED)
        sleeper = subprocess.Popen(["sleep", "60"])
        self.addCleanup(sleeper.kill)
        os.makedirs(self.env["VM_ONDEMAND_STATE"], exist_ok=True)
        with open(os.path.join(self.env["VM_ONDEMAND_STATE"], "vm-ondemand.json"), "w") as h:
            json.dump({"start_pid": sleeper.pid, "start_time": "Mon Jan  1 00:00:00 2024"}, h)
        out = self.run_script("ensure")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("vm start --cpu 1 --memory 0.5", self.calls())

    def test_n2_start_record_is_cleared_after_the_start(self):
        self.set_status(STOPPED)
        out = self.run_script("ensure")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertNotIn("start_pid", self.state())

    def test_b3_failed_ensure_still_marks_use(self):
        self.set_status("unknown")
        out = self.run_script("ensure")
        self.assertEqual(out.returncode, 125)
        self.assertIn("last_use", self.state())


class SizeEachCall(Fixture):
    def test_cpu_and_memory_are_read_when_vm_starts(self):
        os.environ.update(VM_ONDEMAND_CPU="3", VM_ONDEMAND_MEMORY_GB="2")
        co.spawn_start().wait()
        os.environ.update(VM_ONDEMAND_CPU="1", VM_ONDEMAND_MEMORY_GB="0.5")
        co.spawn_start().wait()
        starts = [c for c in self.calls() if c.startswith("vm start")]
        self.assertEqual(starts, ["vm start --cpu 3 --memory 2", "vm start --cpu 1 --memory 0.5"])


class ConfigDrivesTheHelper(Fixture):
    def test_without_a_start_command_the_feature_is_off(self):
        with open(self.config, "w") as h:
            json.dump({}, h)
        out = self.run_script("ensure")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("feature is off", out.stderr)
        self.assertEqual(self.calls(), [])
        self.assertEqual(co.idle_check(now=1000.0), "not configured")

    def test_configured_names_replace_the_defaults(self):
        self.write_config(env_marker="MY_DB_URL", db_clients=["zdb"], db_mark="slowdb")
        cases = {
            "MY_DB_URL=x runner": True,
            "TEST_DB_URL=x runner": False,
            "runner -m slowdb": True,
            "runner -m db": False,
            f"zdb -p {self.port}": True,
            f"dbcli -p {self.port}": False,
        }
        for text, want in cases.items():
            self.assertEqual(co.needs_database(text), want, text)
        self.assertEqual(len(cases), 6)

    def test_port_zero_matches_no_port(self):
        os.environ["VM_ONDEMAND_PORT"] = "0"
        self.assertFalse(co.needs_database("zdb -h 127.0.0.1 -p 0"))
        self.assertFalse(co.needs_database("x 127.0.0.1:0"))


if __name__ == "__main__":
    unittest.main()
