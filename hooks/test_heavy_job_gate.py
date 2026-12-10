import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "heavy_job_gate.py")
QUEUE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "heavy_queue.py")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_heavy_queue import vm_stat_file  # noqa: E402

# The gate reads its tools from the hooks config. This test config names invented tools, so the tests do not
# depend on one real ecosystem: `unitrun` and `specrun` are test runners, `bulkbuild` is an exclusive job and
# `vmctl` starts a container VM.
os.environ["CLAUDE_HOOKS_CONFIG"] = "/nonexistent/config.json"
import heavy_job_gate as _defaults  # noqa: E402

UNITRUN_OPTIONS = ["-k", "-m", "-p", "-c", "-o", "--tb", "--rootdir", "--ignore", "--ignore-glob", "--deselect", "--basetemp",
                   "--junitxml", "--junit-xml", "--confcutdir", "-W", "--cov", "--cov-report", "--log-file"]
SPECRUN_OPTIONS = ["-t", "--testNamePattern", "-c", "--config", "--selectProjects", "--rootDir", "-w", "--roots",
                   "--testPathIgnorePatterns", "--testTimeout", "--outputFile", "--idle-limit", "--shard"]
SPECRUN_WIDE = ["--findRelatedTests", "--onlyChanged", "-o", "--changedSince", "--testPathPattern", "--testPathPatterns",
                "--all", "--watch", "--watchAll", "--projects"]
TEST_CONFIG = {
    "heavy_job_gate": {
        "tools": [{"kind": "test", "program": "unitrun"}, {"kind": "test", "program": "specrun"},
                  {"kind": "exclusive", "program": "bulkbuild"}, {"kind": "vm", "program": "vmctl", "sub": ["start"]}]
                 + _defaults.DEFAULT_TOOLS,
        "light_flags": ["--version", "--help", "-h", "--collect-only", "--co", "--listTests", "--showConfig"],
        "server_kinds": ["server", "vm", "devserver", "apiserver"],
        "serve_script": "serve.sh", "serve_dirs": {"app1": "devserver", "app2": "apiserver"},
        "container_scripts": ["run_local.sh", "sandbox.sh"],
        "named_files": [
            {"tool": "unitrun", "pattern": r"\.py(::.*)?$", "value_options": UNITRUN_OPTIONS, "wide_flags": ["--pyargs"],
             "wide_prefixes": ["-n", "--numprocesses"], "hook_tests": r"test_\w+\.py$"},
            {"tool": "specrun", "scripts": True, "pattern": r"\.(test|spec)\.[cm]?[jt]sx?$",
             "value_options": SPECRUN_OPTIONS, "wide_flags": SPECRUN_WIDE},
        ],
        "worker_caps": [{"tool": "specrun", "scripts": True, "flag": "--workers|--max-workers|-w", "max": 4,
                         "max_percent": 40, "label": "specrun", "hint": "--workers=4 --idle-limit=512MB --no-coverage"}],
        "merged_job": {"tool": "specrun", "scripts": True, "process": r"/node_modules/specrun-worker/|(?:\.bin/specrun|/specrun/bin/specrun\.js)(?:\s|$)"},
        "db_probe": {"command": 'nc -z 127.0.0.1 {port} || { echo "The test database on port {port} is down" >&2; exit 125; }',
                     "note": "The gate added a check that the test database answers on 127.0.0.1:{port}; exit 125 means "
                             "it is down. Keep the line when you send the call again."},
    },
    "vm_ondemand": {"port": 47322, "env_marker": "TEST_DB_URL", "db_clients": ["dbcli"], "db_mark": "db"},
}
_config_file = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
json.dump(TEST_CONFIG, _config_file)
_config_file.close()
os.environ["CLAUDE_HOOKS_CONFIG"] = _config_file.name
sys.modules.pop("heavy_job_gate", None)

SPEC_FLAGS = "--workers=4 --idle-limit=512MB --no-coverage"

# Format copied from a real `ps -axo pid=,etime=,rss=,args=` run; no specrun or unitrun ran on the
# machine at write time, so these lines follow that format with realistic args.
NODE_IDLE = "  730    00:18 343072 node real.js orig /Users/example/.claude/projects/x.jsonl"
WEB_START = "25028    02:46  32864 npm exec next start -p 4021"
SPEC_PARENT = " 5100    03:10 210000 node /home/user/repo/app1/node_modules/.bin/specrun --workers=4"
SPEC_WORKERS = [
    f" {5200 + i}    03:09 {400000 + i} /Users/example/.nvm/versions/node/v24.19.0/bin/node "
    "/home/user/repo/app1/node_modules/specrun-worker/build/workers/processChild.js"
    for i in range(8)
]
UNIT_RUN = " 6100    10:02 900000 /home/user/repo/app2/.venv/bin/python -m unitrun test/ -x"
UV_UNIT_RUN = " 6099    10:02  30000 uv run unitrun test/ -x"
WEB_BUILD = " 7100    01:30 800000 node /home/user/repo/app1/node_modules/.bin/vite build"
TSC = " 7200    00:40 700000 node /home/user/repo/app1/node_modules/typescript/bin/tsc --noEmit"
PM_BUILD_PARENT = " 7099    01:31  60000 node /opt/homebrew/bin/pnpm build"
OTHER_BUILD = " 7300    20:00 500000 /usr/local/bin/bulkbuild -c /srv/data/config/other-config.json /srv/data/input/other-latest.csv"
BUILD = " 7301    19:59 600000 /usr/local/bin/bulkbuild -c config.json x.csv"


def queue_env(home, outside_mb=2048, pressure=1):
    """Seams that keep the queue off the real machine: own state dir, fake process list and vm_stat, fixed pressure."""
    queue_ps = os.path.join(home, "fake.ps")
    with open(queue_ps, "w") as handle:
        handle.write(f"1 0 {outside_mb * 1024} 0:01.00\n")
    return {"HEAVY_QUEUE_HOME": home, "HEAVY_QUEUE_PS_FILE": queue_ps, "HEAVY_QUEUE_PRESSURE": str(pressure),
            "HEAVY_QUEUE_TOTAL_MB": "16384", "HEAVY_QUEUE_VM_STAT_FILE": vm_stat_file(outside_mb, home)}


def run(command, available=None, ps=None, path=None, cwd=None, session_id=None, agent_id=None, extra_env=None, legacy=False,
        pressure=1, outside_mb=2048, home=None, tool_input=None):
    env = dict(os.environ)
    env.pop("HEAVY_GATE_AVAILABLE_MB", None)
    env.pop("CLAUDE_CODE_SESSION_ATTENDED", None)
    home = home or tempfile.mkdtemp()
    env.update(queue_env(home, outside_mb, pressure))
    if legacy:
        with open(os.path.join(home, "state.json"), "w") as handle:
            handle.write("{broken")
    env.update(extra_env or {})
    env.pop("HEAVY_GATE_PS_FILE", None)
    if available is not None:
        env["HEAVY_GATE_AVAILABLE_MB"] = str(available)
    tmp = None
    if ps is not None:
        tmp = tempfile.NamedTemporaryFile("w", suffix=".ps", delete=False)
        tmp.write(ps if isinstance(ps, str) else "\n".join(ps) + "\n")
        tmp.close()
        env["HEAVY_GATE_PS_FILE"] = tmp.name
    if path is not None:
        env["PATH"] = path
    payload = {"tool_name": "Bash", "tool_input": {"command": command, **(tool_input or {})}, **({"cwd": cwd} if cwd else {}),
               **({"session_id": session_id} if session_id else {}), **({"agent_id": agent_id} if agent_id else {})}
    try:
        out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True, env=env)
    finally:
        if tmp:
            os.unlink(tmp.name)
    return out


def full_home(peak_mb=12000):
    """A queue state dir with one running job of this (live) test process that fills the budget."""
    home = tempfile.mkdtemp()
    job = {"id": "q-0", "session": "other", "state": "running", "peak": peak_mb, "dur": 600, "cores": 1, "created": 0,
           "pid": os.getpid(), "started": time.time(), "excl": None, "kind": "unitrun", "label": "unitrun"}
    with open(os.path.join(home, "state.json"), "w") as handle:
        json.dump({"next": 1, "jobs": [job], "urgent": {}}, handle)
    return home


class HeavyJobGate(unittest.TestCase):
    def outcome(self, command, available=8192, ps=(NODE_IDLE,), **kw):
        """("pass", ""), ("deny", reason) or ("queue", hookSpecificOutput)."""
        out = run(command, available=available, ps=list(ps), **kw)
        self.assertEqual((out.returncode, out.stderr), (0, ""))
        if not out.stdout:
            return "pass", ""
        data = json.loads(out.stdout)["hookSpecificOutput"]
        if "updatedInput" in data:
            self.assertNotIn("permissionDecision", data)
            return "queue", data
        self.assertEqual(data["permissionDecision"], "deny")
        return "deny", data["permissionDecisionReason"]

    def denied(self, command, available=8192, ps=(NODE_IDLE,), **kw):
        kind, detail = self.outcome(command, available=available, ps=ps, **kw)
        return kind == "deny", detail if kind == "deny" else ""

    def legacy_denied(self, command, available=8192, ps=(NODE_IDLE,), **kw):
        return self.denied(command, available=available, ps=ps, legacy=True, **kw)

    def queued(self, command, **kw):
        kind, data = self.outcome(command, **kw)
        self.assertEqual(kind, "queue", (command, data))
        return data

    def test_output_shape(self):
        out = run("unitrun", available=1024, ps=[NODE_IDLE], legacy=True)
        data = json.loads(out.stdout)["hookSpecificOutput"]
        self.assertEqual(data["hookEventName"], "PreToolUse")
        self.assertEqual(data["permissionDecision"], "deny")

    def test_heavy_commands_pass_when_there_is_room(self):
        for cmd in [
            "unitrun", "python -m unitrun -x", "uv run unitrun test/", "cd app2 && uv run python -m unitrun",
            f"pnpm specrun --workers=4", f"npm test {SPEC_FLAGS}", f"npm test -- --workers=2",
            f"yarn run test {SPEC_FLAGS}", f"npx specrun {SPEC_FLAGS}",
            "bun build", "cargo build", "npm run build", "vite", "pnpm typecheck", "tsc --noEmit",
            "npx tsc", "docker run alpine", "podman compose up -d", "podman-compose up", "podman compose start",
            "vmctl start", "bulkbuild -c c.json x.csv", "FOO=1 unitrun",
        ]:
            with self.subTest(cmd=cmd):
                kind, data = self.outcome(cmd)
                self.assertNotEqual(kind, "deny", data)
                if kind == "queue":
                    self.assertNotIn("run_in_background", data["updatedInput"])
                    self.assertRegex(data["additionalContext"], "admitted this command|gave this server the lease")

    def test_heavy_commands_are_denied_when_memory_is_low(self):
        for cmd in [
            "unitrun", "python3 -m unitrun", "uv run unitrun", f"npm test {SPEC_FLAGS}", f"specrun {SPEC_FLAGS}",
            "yarn build", "go build", "npm run build", "flask run", "bun typecheck", "npx tsc",
            "docker run alpine", "podman compose up", "docker compose start", "vmctl start", "cd app1 && pnpm build",
        ]:
            with self.subTest(cmd=cmd):
                deny, out = self.legacy_denied(cmd, available=1024)
                self.assertTrue(deny)
                self.assertIn("only 1.0 GB of memory is available (the minimum is 2 GB)", out)

    def test_command_that_only_mentions_a_heavy_word_passes(self):
        for cmd in [
            'git commit -m "fix unitrun flake"', "grep unitrun file", "cat specrun.config.ts",
            'git commit -m "a; unitrun && npm build"', "echo 'yarn test'", "ls", "bun install", "pnpm lint",
            "git log --grep=tsc", "podman ps", "docker compose logs", "notes list acme hi",
            "grep -rn 'specrun' app1 | head", "npm add specrun-extended",
        ]:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.outcome(cmd, available=512, ps=[UNIT_RUN, WEB_BUILD], pressure=4), ("pass", ""))

    def test_heavy_command_after_operator_is_found(self):
        for cmd in ["echo hi && unitrun", "echo hi; next build", "false || tsc", "echo\nunitrun", "cat x | unitrun"]:
            with self.subTest(cmd=cmd):
                self.queued(cmd)

    def test_specrun_without_worker_cap_is_denied_with_the_right_form(self):
        for cmd in ["yarn test", "specrun", "npx specrun src", "bun specrun", "npm test", "pnpm run test", "cd app1 && npm test"]:
            with self.subTest(cmd=cmd):
                deny, out = self.denied(cmd, available=8192, ps=[NODE_IDLE])
                self.assertTrue(deny)
                self.assertIn(SPEC_FLAGS, out)

    def pkg_dir(self, test_script):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with open(os.path.join(tmp.name, "package.json"), "w") as handle:
            json.dump({"scripts": {"test": test_script}}, handle)
        return tmp.name

    def test_npm_test_with_node_test_script_is_not_specrun(self):
        cwd = self.pkg_dir('node --test "src/**/*.test.js"')
        for cmd in ["npm test", "npm run test", "yarn test", f"cd {cwd} && npm test"]:
            with self.subTest(cmd=cmd):
                run_cwd = None if cmd.startswith("cd ") else cwd
                self.assertEqual(self.outcome(cmd, available=8192, ps=[NODE_IDLE], cwd=run_cwd, pressure=4), ("pass", ""))

    def test_npm_test_with_specrun_script_in_package_json_is_still_specrun(self):
        cwd = self.pkg_dir("specrun --coverage")
        for cmd in ["npm test", "npm run test", f"cd {cwd} && npm test"]:
            with self.subTest(cmd=cmd):
                run_cwd = None if cmd.startswith("cd ") else cwd
                deny, out = self.denied(cmd, available=8192, ps=[NODE_IDLE], cwd=run_cwd)
                self.assertTrue(deny)
                self.assertIn(SPEC_FLAGS, out)

    def test_specrun_with_worker_cap_passes_when_there_is_room(self):
        self.assertFalse(self.denied("bun test --workers=4 --idle-limit=512MB --no-coverage")[0])
        self.assertFalse(self.denied("pnpm specrun --workers 2")[0])

    def test_memory_exactly_at_threshold_passes_and_below_denies(self):
        self.assertFalse(self.legacy_denied("unitrun", available=2048)[0])
        self.assertTrue(self.legacy_denied("unitrun", available=2047)[0])

    def test_one_running_job_passes_two_deny(self):
        self.assertFalse(self.legacy_denied("unitrun", ps=[UNIT_RUN, NODE_IDLE])[0])
        deny, out = self.legacy_denied("unitrun", ps=[UNIT_RUN, WEB_BUILD])
        self.assertTrue(deny)

    def test_typecheck_skips_the_two_jobs_rule_with_3_gb_available(self):
        two = [UNIT_RUN, WEB_BUILD]
        for command in ["tsc --noEmit", "npx tsc --noEmit -p ."]:
            with self.subTest(command=command):
                self.assertFalse(self.legacy_denied(command, available=3072, ps=two)[0])
                self.assertTrue(self.legacy_denied(command, available=3071, ps=two)[0])
        self.assertTrue(self.legacy_denied("unitrun", available=8192, ps=two)[0])

    def test_eight_specrun_workers_count_as_one_job(self):
        ps = [SPEC_PARENT] + SPEC_WORKERS
        self.assertFalse(self.legacy_denied("unitrun", ps=ps)[0])
        self.assertFalse(self.legacy_denied("unitrun", ps=SPEC_WORKERS)[0])
        deny, _ = self.legacy_denied("unitrun", ps=ps + [UNIT_RUN])
        self.assertTrue(deny)

    def test_pnpm_test_parent_counts_as_a_specrun_job(self):
        parent = " 5000    03:11  60000 node /opt/homebrew/bin/npm test --workers=4"
        deny, _ = self.legacy_denied("unitrun", ps=[parent, UNIT_RUN])
        self.assertTrue(deny)

    def test_each_kind_of_running_job_counts(self):
        for job in [UNIT_RUN, WEB_BUILD, TSC, OTHER_BUILD, BUILD, SPEC_PARENT]:
            with self.subTest(job=job):
                others = [j for j in [UNIT_RUN, WEB_BUILD, TSC] if j != job]
                self.assertTrue(self.legacy_denied("unitrun", ps=[job, others[0]])[0])

    def test_wrapper_parents_do_not_double_count(self):
        self.assertFalse(self.legacy_denied("unitrun", ps=[UV_UNIT_RUN, UNIT_RUN])[0])
        self.assertFalse(self.legacy_denied("unitrun", ps=[PM_BUILD_PARENT, WEB_BUILD])[0])

    def test_idle_next_start_and_shell_wrappers_do_not_count(self):
        shell = " 800    00:05   5000 /bin/zsh -c eval 'unitrun test/ && webpack'"
        self.assertFalse(self.legacy_denied("unitrun", ps=[WEB_START, shell, UNIT_RUN])[0])

    def test_idle_next_dev_servers_are_not_jobs_but_next_build_is(self):
        # Process line copied from a real deny listing of 2026-11-26.
        dev = " 6982    33:06   5120 node ./node_modules/.bin/../next/dist/bin/next dev -p 4015"
        start = " 6983    33:06   5120 node /Users/example/other/app1/node_modules/.bin/next start -p 4021"
        self.assertFalse(self.legacy_denied("unitrun", ps=[dev, start])[0])
        self.assertFalse(self.legacy_denied("unitrun", ps=[dev, start, UNIT_RUN])[0])
        self.assertTrue(self.legacy_denied("unitrun", ps=[dev, WEB_BUILD, UNIT_RUN])[0])
        self.assertTrue(self.legacy_denied("unitrun", available=1024, ps=[dev])[0])

    def test_message_lists_jobs_and_the_rule(self):
        deny, out = self.legacy_denied("unitrun", available=3200, ps=[UNIT_RUN, WEB_BUILD, NODE_IDLE])
        self.assertTrue(deny)
        self.assertIn("6100", out)
        self.assertIn("10:02", out)
        self.assertIn("878 MB", out)
        self.assertIn("-m unitrun test/ -x", out)
        self.assertIn("7100", out)
        self.assertIn("Available memory: 3.1 GB.", out)
        self.assertIn("never kill", out.lower())
        self.assertIn("wait", out.lower())
        self.assertIn("ask the user", out.lower())

    def test_args_are_cut_to_80_characters(self):
        deny, out = self.legacy_denied("unitrun", ps=[OTHER_BUILD, UNIT_RUN])
        self.assertIn(OTHER_BUILD.split(None, 3)[3][:80], out)
        self.assertNotIn(OTHER_BUILD.split(None, 3)[3][:81], out)

    def test_specrun_group_rss_is_summed(self):
        deny, out = self.legacy_denied("unitrun", ps=[SPEC_PARENT] + SPEC_WORKERS + [UNIT_RUN])
        self.assertIn("3330 MB", out)

    def test_available_memory_is_total_minus_activity_monitor_used_from_vm_stat(self):
        out = run("unitrun", ps=[NODE_IDLE], legacy=True, outside_mb=15000)
        reason = json.loads(out.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("only 1.4 GB of memory is available (the minimum is 2 GB)", reason)
        self.assertEqual(run("unitrun", ps=[NODE_IDLE], legacy=True, outside_mb=14336).stdout, "")

    def test_fail_open_when_vm_stat_fails(self):
        out = run("unitrun", ps=[UNIT_RUN, WEB_BUILD], legacy=True,
                  extra_env={"HEAVY_QUEUE_VM_STAT_FILE": "/nonexistent/vm_stat.txt"})
        self.assertEqual((out.returncode, out.stdout), (0, ""))

    def test_fail_open_when_available_mb_does_not_parse(self):
        out = run("unitrun", available="lots", ps=[UNIT_RUN, WEB_BUILD], legacy=True)
        self.assertEqual((out.returncode, out.stdout), (0, ""))

    def test_fail_open_when_ps_file_is_missing(self):
        home = tempfile.mkdtemp()
        with open(os.path.join(home, "state.json"), "w") as handle:
            handle.write("{broken")
        env = dict(os.environ, HEAVY_GATE_AVAILABLE_MB="512", HEAVY_GATE_PS_FILE="/nonexistent/ps.txt", **queue_env(home))
        payload = {"tool_name": "Bash", "tool_input": {"command": "unitrun"}}
        out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True, env=env)
        self.assertEqual((out.returncode, out.stdout), (0, ""))

    def test_fail_open_when_ps_output_does_not_parse(self):
        for text in ["", "garbage without numbers\nmore garbage\n"]:
            with self.subTest(text=text):
                out = run("unitrun", available=512, ps=text, legacy=True)
                self.assertEqual((out.returncode, out.stdout), (0, ""))

    def test_non_heavy_command_never_reads_memory_or_ps(self):
        out = run("ls -la", available=512, ps=[UNIT_RUN, WEB_BUILD])
        self.assertEqual(out.stdout, "")

    def test_bad_input_and_other_tools_pass(self):
        out = subprocess.run([sys.executable, HOOK], input="not json", capture_output=True, text=True)
        self.assertEqual((out.returncode, out.stdout), (0, ""))
        payload = {"tool_name": "Read", "tool_input": {"command": "unitrun"}}
        env = dict(os.environ, HEAVY_GATE_AVAILABLE_MB="512")
        out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True, env=env)
        self.assertEqual(out.stdout, "")

    def test_unbalanced_quote_does_not_crash(self):
        out = run("echo 'unterminated unitrun", available=512, ps=[NODE_IDLE])
        self.assertEqual((out.returncode, out.stdout), (0, ""))

    def test_heredoc_bodies_are_not_commands(self):
        for cmd in [
            "cat > a.md <<EOF\nunitrun is fast\nEOF", "git commit -F - <<EOF\nnext build now passes\nEOF",
            "python3 - <<'EOF'\nprint(1)\nunitrun\nEOF", 'cat <<"X"\npnpm build\nX\necho done',
            "cat <<-EOF\n\tunitrun\n\tEOF", "cat <<EOF\nunitrun without a closing line",
            "git commit -m \"$(cat <<'EOF'\nfix unitrun\nEOF\n)\"", "cat <<A <<B\nunitrun\nA\nnext build\nB",
        ]:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.outcome(cmd, available=1024, pressure=4), ("pass", ""))

    def test_command_after_a_heredoc_is_still_checked(self):
        for cmd in ["cat <<EOF\nx\nEOF\nunitrun", "cat <<-EOF\n\tx\n\tEOF\npnpm build", "cat <<<unitrun; unitrun"]:
            with self.subTest(cmd=cmd):
                self.queued(cmd)

    def test_next_internal_specrun_worker_is_not_a_specrun_job(self):
        worker = (" 7110    01:29 300000 /usr/local/bin/node /home/user/repo/app1/node_modules/"
                  "next/dist/compiled/specrun-worker/processChild.js")
        self.assertFalse(self.legacy_denied("unitrun", ps=[WEB_BUILD, worker, worker])[0])

    def test_specrun_binary_and_pnpm_store_worker_paths_count(self):
        specrun_js = " 5101    03:10 210000 node /x/node_modules/specrun/bin/specrun.js --workers=4"
        store = " 5201    03:10 210000 node /x/node_modules/.yarn/specrun-worker@29/node_modules/specrun-worker/build/workers/processChild.js"
        for job in [specrun_js, store]:
            with self.subTest(job=job):
                self.assertTrue(self.legacy_denied("unitrun", ps=[job, UNIT_RUN])[0])

    def test_shell_rows_are_not_jobs(self):
        for shell in [
            " 801    00:05   5000 /bin/zsh -c grep -rn specrun-worker node_modules",
            " 802    00:05   5000 bash -c bun build",
            " 803    00:05   5000 /bin/sh -c unitrun",
        ]:
            with self.subTest(shell=shell):
                self.assertFalse(self.legacy_denied("unitrun", ps=[shell, UNIT_RUN])[0])

    def test_bulksvc_is_not_a_job(self):
        service = " 7400    99:00 400000 /usr/local/bin/bulksvc data.json 1"
        self.assertFalse(self.legacy_denied("unitrun", ps=[service, UNIT_RUN])[0])
        self.assertEqual(self.outcome("bulksvc data.json", pressure=4)[0], "pass")
        self.queued("bulkbuild -c c.json x.csv")

    def test_light_invocations_pass(self):
        for cmd in [
            "unitrun --version", "unitrun --help", "unitrun -h", "unitrun --collect-only -q", "python -m unitrun --co",
            "specrun --listTests", "pnpm test --showConfig", "npx specrun --version", "tsc --version", "tsc -h",
            "uv run unitrun --co", "vite build --help",
        ]:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.outcome(cmd, available=1024, pressure=4), ("pass", ""))

    CLAUDE_DIR = os.path.expanduser("~/.claude")

    def test_unitrun_of_hook_tests_only_is_light(self):
        for cmd, cwd in [
            ("cd ~/.claude; python3 -m unitrun -q hooks/test_skill_gate.py 2>&1 | tail -3", self.CLAUDE_DIR),
            ("python3 -m unitrun -q ~/.claude/hooks/test_skill_gate.py", "/tmp"),
            ("unitrun -q test_skill_gate.py test_heavy_job_gate.py -k light", self.CLAUDE_DIR + "/hooks"),
            ("unitrun hooks/test_skill_gate.py::Gate::test_near_misses_pass", self.CLAUDE_DIR),
            ("uvx --with unitrun unitrun -q test_skill_gate.py", self.CLAUDE_DIR + "/hooks"),
            ("uvx --with pyyaml --with unitrun unitrun -q hooks/test_skill_gate.py", self.CLAUDE_DIR),
        ]:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.outcome(cmd, available=1024, cwd=cwd, pressure=4), ("pass", ""))

    def test_unitrun_beyond_hook_tests_is_still_heavy(self):
        for cmd, cwd in [
            ("unitrun -q", self.CLAUDE_DIR),
            ("unitrun hooks/", self.CLAUDE_DIR),
            ("unitrun hooks/test_skill_gate.py", "/home/user/repo"),
            ("unitrun hooks/test_skill_gate.py", None),
            ("python3 -m unitrun hooks/test_skill_gate.py app2/test", self.CLAUDE_DIR),
            ("unitrun ~/.claude/hooks/test_skill_gate.py ~/repo/app2/test/test_x.py", "/tmp"),
            ("unitrun ~/.claude/hooks/../../repo/app2/test/test_x.py", "/tmp"),
            ("unitrun ~/.claude/hooks/skill-gate.py", "/tmp"),
        ]:
            with self.subTest(cmd=cmd):
                self.queued(cmd, cwd=cwd, pressure=4)

    def test_run_of_named_test_files_needs_free_memory(self):
        self.assertEqual(self.queued("unitrun test/test_a.py", home=full_home(), outside_mb=15000)["updatedInput"]["run_in_background"], True)
        self.assertEqual(self.queued("npx specrun a.test.js --workers=2", home=full_home(), outside_mb=15000,
                                     cwd=tempfile.mkdtemp())["updatedInput"]["run_in_background"], True)

    def test_run_of_named_test_files_passes_a_full_job_slot(self):
        for cmd in [
            "unitrun -q test/tools/test_sort_rows.py",
            "cd app2 && .venv/bin/python -m unitrun test/tools/test_sort_rows.py::test_one -x 2>&1 | tail -5",
            "uv run unitrun test/a/test_a.py test/b/test_b.py test/c/test_c.py --tb=short",
            "unitrun -k rows -p no:cacheprovider test/tools/test_sort_rows.py",
            "npm specrun components/tools/SortRows.test.mjs --workers=2",
            "yarn test components/tools/SortRows.test.mjs -- --workers=2",
            "npx specrun src/a.test.js src/b.spec.jsx -t 'draws a row' --workers=2",
            "unitrun test/test_a.py && bun specrun src/a.test.js --workers=2",
            "pnpm test src/a.test.mjs src/b.test.mjs --workers=2 > /tmp/s/specrun.log 2>&1; grep Tests: /tmp/s/specrun.log",
            "unitrun test/test_a.py >/tmp/s/py.log 2> /tmp/s/err.log",
            "uvx --with unitrun unitrun -q test/test_a.py",
            "uvx --with unitrun --python 3.12 unitrun test/a/test_a.py test/b/test_b.py",
            '.venv/bin/unitrun "test/scripts/test_serve.py::test_alerts_report_even_when_the_env_file_suppresses[]" -q',
            "unitrun 'test/test_a.py::test_one[case-1]' 'test/test_a.py::TestX::test_two[a?b]'",
        ]:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.outcome(cmd, home=full_home(6000)), ("pass", ""))

    def test_wide_runs_still_wait_for_a_job_slot(self):
        for cmd in [
            "unitrun",
            "unitrun -q",
            "unitrun test/",
            "unitrun test/tools",
            "unitrun -k rows",
            "unitrun test/test_a.py test/",
            "unitrun test/test_a.py test/test_b.py test/test_c.py test/test_d.py",
            "unitrun -n 4 test/test_a.py",
            "unitrun -nauto test/test_a.py",
            "unitrun --numprocesses=4 test/test_a.py",
            "unitrun --pyargs app.tests",
            "npm test --workers=2",
            "yarn specrun SortRows --workers=2",
            "bun specrun --workers=2 --findRelatedTests src/a.test.js",
            "pnpm specrun --workers=2 --watch src/a.test.js",
            "npm specrun --workers=2 --changedSince=main src/a.test.js",
            "unitrun test/test_a.py; cargo build",
            "uvx --index-url https://pypi.example/simple unitrun test/",
            "uvx -i https://pypi.example/simple --extra-index-url https://x.example unitrun test/",
            "uvx --exclude-newer 2026-01-01 --cache-dir /tmp/c unitrun test/",
            "uvx unitrun@8 test/",
            "unitrun test/*.py",
            "unitrun test/test_?.py",
            "yarn specrun src/[ab].test.js --workers=2",
            "bun specrun 'src/**/*.test.js' --workers=2",
        ]:
            with self.subTest(cmd=cmd):
                data = self.queued(cmd, home=full_home())
                self.assertIs(data["updatedInput"]["run_in_background"], True)
                self.assertIn("Queued as job q-1, position 1", data["additionalContext"])

    def test_run_of_named_test_files_keeps_the_memory_and_worker_rules(self):
        self.queued("unitrun test/test_a.py", pressure=4)
        deny, out = self.denied("pnpm specrun src/a.test.js", ps=[NODE_IDLE])
        self.assertTrue(deny)
        self.assertIn(SPEC_FLAGS, out)

    def test_every_segment_is_checked(self):
        deny, out = self.denied(f"npm test {SPEC_FLAGS} && yarn test", available=8192)
        self.assertTrue(deny)
        self.assertIn(SPEC_FLAGS, out)
        self.queued("unitrun --version && unitrun")
        self.queued("specrun --listTests; go build")

    def test_wrapped_heavy_commands_are_found(self):
        for cmd in [
            "timeout 60 unitrun", "timeout -s KILL 10m bun build", "gtimeout 5 tsc", "nice unitrun",
            "nice -n 10 unitrun", "caffeinate -dims unitrun", "caffeinate -t 600 pnpm build", "sudo unitrun",
            "sudo -u me npm build", "env -i unitrun", "env FOO=1 BAR=2 unitrun", "bash -c \"yarn build\"",
            "sh -c 'cd x && unitrun'", "zsh -lc 'bun build'", "uvx unitrun", "uvx --with x unitrun",
            "poetry run unitrun", "for d in a b; do unitrun; done", "if true; then pnpm build; fi",
            "while true; do tsc; done", "if unitrun; then echo ok; fi", "for d in a b\ndo\n  npm build\ndone",
            "{ unitrun; }", "! unitrun", "yarn dev", "npm run dev", "bun run dev", "pnpm test:e2e",
            "npm run test:e2e", "podman build .", "docker compose build", "podman compose -f x.yml up",
            "docker compose --file x.yml -p p up -d", "podman --context c compose up", "docker buildx build .",
            "bulkbuild -c c.json x.csv",
            f"pnpm -w test {SPEC_FLAGS}", f"pnpm test:unit {SPEC_FLAGS}", f"npm -w app1 test {SPEC_FLAGS}",
        ]:
            with self.subTest(cmd=cmd):
                self.assertNotEqual(self.outcome(cmd, pressure=4)[0], "pass", cmd)

    def test_specrun_like_scripts_need_the_cap_and_e2e_does_not(self):
        for cmd in ["pnpm test:unit", "pnpm run test:watch", "pnpm -w test", "npm -w app1 test", "timeout 60 pnpm test",
                    "bash -c 'yarn test'"]:
            with self.subTest(cmd=cmd):
                deny, out = self.denied(cmd, available=8192)
                self.assertTrue(deny, cmd)
                self.assertIn(SPEC_FLAGS, out)
        self.assertFalse(self.denied("bun test:e2e", available=8192)[0])

    def test_specrun_in_other_forms_needs_the_cap(self):
        cwd = tempfile.mkdtemp()
        with open(os.path.join(cwd, "package.json"), "w") as handle:
            json.dump({"scripts": {"test": "specrun", "t2": "specrun --ci", "lint": "eslint ."}}, handle)
        for cmd in ["npm run-script test", "npm tst", "npm rum test", "npm urn test", "npx -y specrun", "npx --yes specrun",
                    "npx -p specrun specrun", "node node_modules/specrun/bin/specrun.js", "pnpm run t2", "npm t2", "npm run t2",
                    "npx specrun --workers=99", "npx specrun --workers=100%", "npx specrun --workers 8", "npx specrun -w 9"]:
            with self.subTest(cmd=cmd):
                deny, out = self.denied(cmd, available=8192, cwd=cwd)
                self.assertTrue(deny, cmd)
                self.assertIn(SPEC_FLAGS, out)
        for cmd in ["npx specrun --workers=4", "npx specrun --workers=40%", "npx specrun -w 2", "npx specrun --workers 3"]:
            with self.subTest(cmd=cmd):
                self.assertFalse(self.denied(cmd, available=8192, cwd=cwd)[0], cmd)
        self.assertEqual(self.outcome("yarn run lint", available=8192, cwd=cwd), ("pass", ""))

    def test_wrapped_harmless_commands_pass(self):
        for cmd in [
            "bash -c 'echo unitrun'", "for f in unitrun specrun; do echo $f; done", "timeout 5 ls", "nice ls",
            "uvx ruff check .", "poetry run ruff", "sudo ls", "env", "case x in unitrun) echo;; esac",
            "podman compose -f up.yml logs", "bun testing-library", "pnpm run dev-docs",
            "if [ -f x ]; then echo unitrun; fi", "docker -H host ps", "gh pr checks 1 --watch", "python3 -m unittest x",
        ]:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.outcome(cmd, available=1024, pressure=4), ("pass", ""))

    def test_forking_wrapper_rows_do_not_double_count(self):
        for row in [" 6098    10:02  3000 timeout 600 unitrun test/", " 6097    10:02  3000 caffeinate -i unitrun",
                    " 6096    10:02  3000 uvx unitrun", " 6095    10:02  3000 node /opt/homebrew/bin/npm dev"]:
            with self.subTest(row=row):
                self.assertFalse(self.legacy_denied("unitrun", ps=[row, UNIT_RUN])[0])

    def test_odd_stdin_fails_open(self):
        env = dict(os.environ, HEAVY_GATE_AVAILABLE_MB="512")
        for text in ["null", "[]", "3", '"x"', '{"tool_name": "Bash", "tool_input": "unitrun"}',
                     '{"tool_name": "Bash", "tool_input": {"command": ["unitrun"]}}',
                     '{"tool_name": "Bash", "tool_input": {"command": 5}}', '{"tool_name": "Bash"}']:
            with self.subTest(text=text):
                out = subprocess.run([sys.executable, HOOK], input=text, capture_output=True, text=True, env=env)
                self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", ""))

    def test_huge_command_is_allowed_fast(self):
        import time
        start = time.monotonic()
        self.assertEqual(self.outcome("echo " + "a; " * 60000 + "unitrun", pressure=4), ("pass", ""))
        self.assertLess(time.monotonic() - start, 2)

WAIT_LINE = re.compile(r"^(/\S+/heavy_queue\.py) wait (q-\d+) \|\| exit 125$")


class QueueGate(unittest.TestCase):
    def gate(self, command, home=None, **kw):
        kw.setdefault("cwd", tempfile.mkdtemp())
        kw.setdefault("available", 8192)
        kw.setdefault("ps", [NODE_IDLE])
        out = run(command, home=home, **kw)
        self.assertEqual((out.returncode, out.stderr), (0, ""))
        return json.loads(out.stdout)["hookSpecificOutput"] if out.stdout else None

    def state(self, home):
        with open(os.path.join(home, "state.json")) as handle:
            return json.load(handle)

    def split(self, data):
        first, rest = data["updatedInput"]["command"].split("\n", 1)
        match = WAIT_LINE.match(first)
        self.assertTrue(match, first)
        self.assertEqual(match.group(1), QUEUE)
        return match.group(2), rest

    def test_queue_output_keeps_the_command_byte_for_byte_after_one_wait_line(self):
        home = tempfile.mkdtemp()
        data = self.gate("unitrun -q", home=home, tool_input={"description": "Run tests", "timeout": 1000})
        self.assertEqual(set(data), {"hookEventName", "updatedInput", "additionalContext"})
        job, rest = self.split(data)
        self.assertEqual(rest, "unitrun -q")
        self.assertEqual(data["updatedInput"], {"command": f"{QUEUE} wait {job} || exit 125\nunitrun -q",
                                                "description": "Run tests", "timeout": 1000})
        self.assertEqual([(e["id"], e["state"]) for e in self.state(home)["jobs"]], [(job, "reserved")])
        self.assertFalse(os.path.exists(os.path.join(home, "jobs")))

    def test_every_part_of_a_mixed_command_stays_visible_to_permission_rules(self):
        for cmd in ["git push origin production && unitrun", "app --production migrate && unitrun",
                    "rm -rf /tmp/x ; yarn build", "gh pr create --base production && bun build",
                    "cat <<'EOF' > f\n$(git push origin production)\nEOF\nunitrun"]:
            with self.subTest(cmd=cmd):
                data = self.gate(cmd)
                self.assertNotIn("permissionDecision", data)
                self.assertEqual(self.split(data)[1], cmd)

    def test_main_session_job_that_does_not_fit_goes_to_the_background_with_the_note(self):
        home = full_home()
        data = self.gate("unitrun", home=home, session_id="s1")
        self.assertIs(data["updatedInput"]["run_in_background"], True)
        job, rest = self.split(data)
        self.assertEqual(rest, "unitrun")
        note = data["additionalContext"]
        for text in [f"Queued as job {job}, position 1, about", "(estimate)", "You get a notification when it ends.",
                     "Keep working.", "Do not poll: a waiting job is not a running job."]:
            self.assertIn(text, note)

    def test_note_says_about_1_minute(self):
        home = full_home()
        state = self.state(home)
        state["jobs"][0]["started"] = time.time() - 570
        with open(os.path.join(home, "state.json"), "w") as handle:
            json.dump(state, handle)
        self.assertIn("about 1 minute (estimate)", self.gate("unitrun", home=home)["additionalContext"])

    def test_subagent_call_stays_in_the_foreground_with_a_10_minute_timeout(self):
        home = full_home()
        data = self.gate("unitrun", home=home, session_id="s1", agent_id="a1")
        self.assertNotIn("run_in_background", data["updatedInput"])
        self.assertEqual(data["updatedInput"]["timeout"], 600000)
        self.assertIn("send the same command again", data["additionalContext"])
        self.assertIn("keeps its place for 5 minutes", data["additionalContext"])
        self.assertEqual(self.state(home)["jobs"][-1]["limit"], 600)

    def test_subagent_retry_of_the_same_command_keeps_its_id_and_place(self):
        home = full_home()
        job, _ = self.split(self.gate("unitrun -x", home=home, session_id="s1", agent_id="a1"))
        state = self.state(home)
        entry = next(e for e in state["jobs"] if e["id"] == job)
        created = entry["created"]
        entry.update(state="parked", pid=None, until=time.time() + 300)
        with open(os.path.join(home, "state.json"), "w") as handle:
            json.dump(state, handle)
        again, _ = self.split(self.gate("unitrun -x", home=home, session_id="s1", agent_id="a1"))
        self.assertEqual(again, job)
        entry = next(e for e in self.state(home)["jobs"] if e["id"] == job)
        self.assertEqual((entry["state"], entry["created"]), ("waiting", created))
        state = self.state(home)
        next(e for e in state["jobs"] if e["id"] == job).update(state="parked", pid=None, until=time.time() + 300)
        with open(os.path.join(home, "state.json"), "w") as handle:
            json.dump(state, handle)
        self.assertNotEqual(self.split(self.gate("unitrun -q", home=home, session_id="s1", agent_id="a1"))[0], job)
        self.assertNotEqual(self.split(self.gate("unitrun -x", home=home, session_id="s2", agent_id="a1"))[0], job)

    def test_subagent_note_warns_when_the_job_is_longer_than_the_call_limit(self):
        home = full_home()
        with open(os.path.join(home, "history.jsonl"), "w") as handle:
            handle.write(json.dumps({"sig": "test||suite||", "peak": 500, "dur": 700, "cpu": 1, "rc": 0}) + "\n")
        data = self.gate("unitrun", home=home, cwd="/", session_id="s1", agent_id="a1")
        self.assertIn("over the 10-minute limit of this call", data["additionalContext"])

    def test_subagent_background_call_keeps_its_choice(self):
        data = self.gate("unitrun", home=full_home(), agent_id="a1", tool_input={"run_in_background": True})
        self.assertIs(data["updatedInput"]["run_in_background"], True)
        self.assertNotIn("timeout", data["updatedInput"])

    def test_two_gates_at_the_same_time_never_admit_two_jobs_that_do_not_fit_together(self):
        home = tempfile.mkdtemp()
        env = dict(os.environ, **queue_env(home, outside_mb=12 * 1024))
        env.pop("CLAUDE_CODE_SESSION_ATTENDED", None)
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "unitrun"}, "session_id": "s1", "cwd": home})
        procs = [subprocess.Popen([sys.executable, HOOK], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env)
                 for _ in range(6)]
        outs = [p.communicate(payload)[0] for p in procs]
        datas = [json.loads(o)["hookSpecificOutput"] for o in outs]
        self.assertEqual(len(datas), 6)
        admitted = [d for d in datas if "run_in_background" not in d["updatedInput"]]
        self.assertEqual(len(admitted), 1)
        self.assertEqual(sorted(e["state"] for e in self.state(home)["jobs"]), ["reserved"] + ["waiting"] * 5)

    def test_urgent_session_goes_before_a_waiting_job_and_others_see_its_name(self):
        home = full_home()
        self.gate("unitrun", home=home, session_id="waiting-session")
        state = self.state(home)
        state["jobs"][-1]["pid"] = os.getpid()
        state["urgent"] = {"urgent-session-1": time.time()}
        with open(os.path.join(home, "state.json"), "w") as handle:
            json.dump(state, handle)
        data = self.gate("unitrun", home=home, session_id="urgent-session-1")
        self.assertIn("position 1,", data["additionalContext"])
        data = self.gate("unitrun", home=home, session_id="third")
        self.assertIn("position 3,", data["additionalContext"])
        self.assertIn("urgent-s", data["additionalContext"])

    def test_resent_wrapped_call_of_its_own_session_is_not_wrapped_again(self):
        home = tempfile.mkdtemp()
        wrapped = self.gate("unitrun", home=home, session_id="s1")["updatedInput"]["command"]
        self.assertIsNone(self.gate(wrapped, home=home, session_id="s1"))
        home = full_home()
        data = self.gate("unitrun", home=home, session_id="s1")
        wrapped = data["updatedInput"]["command"]
        resent = self.gate(wrapped, home=home, session_id="s1")
        self.assertEqual(resent["updatedInput"], {"command": wrapped, "run_in_background": True})
        sub = self.gate("unitrun -x", home=home, session_id="s1", agent_id="a1")["updatedInput"]["command"]
        resent = self.gate(sub, home=home, session_id="s1", agent_id="a1")
        self.assertEqual(resent["updatedInput"], {"command": sub, "timeout": 600000})
        again = self.gate(wrapped, home=home, session_id="s2")
        self.assertEqual(self.split(again)[1], wrapped)
        forged = wrapped.replace(self.split(data)[0], "q-999999999")
        self.assertEqual(self.split(self.gate(forged, home=home, session_id="s1"))[1], wrapped.split("\n", 1)[1])

    def test_own_wait_line_with_another_command_behind_it_is_wrapped_again(self):
        home = tempfile.mkdtemp()
        data = self.gate("unitrun -k small", home=home, session_id="s1")
        job, _ = self.split(data)
        swapped = data["updatedInput"]["command"].split("\n", 1)[0] + "\nAPP=app1 pnpm build && bulkbuild -c c.json x.csv"
        again = self.gate(swapped, home=home, session_id="s1")
        new_job, rest = self.split(again)
        self.assertNotEqual(new_job, job)
        self.assertEqual(rest, swapped)
        self.assertEqual(self.state(home)["jobs"][-1]["excl"], "all")

    def test_static_checks_run_on_the_whole_text_also_behind_a_wait_line(self):
        home = full_home()
        job, _ = self.split(self.gate("unitrun", home=home, session_id="s1"))
        for cmd in [f"{QUEUE} wait {job} || exit 125\nnpx specrun", "~/.claude/hooks/heavy_queue.py status; npx specrun",
                    "./heavy_queue.py && npm build && npx specrun", f"{QUEUE} status; yarn specrun"]:
            with self.subTest(cmd=cmd):
                data = self.gate(cmd, home=home, session_id="s1")
                self.assertEqual(data["permissionDecision"], "deny")
                self.assertIn(SPEC_FLAGS, data["permissionDecisionReason"])

    def test_queue_commands_alone_pass(self):
        for cmd in [f"{QUEUE} status", "heavy_queue.py urgent", f"python3 {QUEUE} normal"]:
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.gate(cmd, pressure=4))

    def test_command_too_deeply_nested_to_parse_is_denied(self):
        data = self.gate("npx " * 3000 + "specrun")
        self.assertEqual(data["permissionDecision"], "deny")
        self.assertIn("cannot parse", data["permissionDecisionReason"])

    def test_mixed_command_is_queued_whole_and_the_note_says_so(self):
        data = self.gate("git commit -m x && unitrun")
        self.assertIn("The whole command waits in the queue, also its light parts.", data["additionalContext"])
        self.assertNotIn("light parts", self.gate("cd app2 && unitrun")["additionalContext"])

    def test_named_test_files_run_at_once_and_reserve_their_estimate(self):
        home = tempfile.mkdtemp()
        self.assertIsNone(self.gate("unitrun test/test_a.py", home=home))
        self.assertEqual([(e["id"][:2], e["state"]) for e in self.state(home)["jobs"]], [("l-", "reserved")])

    def test_servers_follow_the_server_rule(self):
        for cmd in ["rails server", "bun dev", "podman run alpine", "docker compose up -d", "vmctl start", "vite preview",
                    "gunicorn app.server:app", "uv run gunicorn app.server:app --port 9128", "nohup gunicorn x:app > log 2>&1 &"]:
            with self.subTest(cmd=cmd):
                self.assertIn("updatedInput", self.gate(cmd))
                self.assertIn("updatedInput", self.gate(cmd, pressure=2))
                data = self.gate(cmd, pressure=2, home=full_home(100))
                self.assertIn("pressure level is 2", data["permissionDecisionReason"])
                data = self.gate(cmd, pressure=4)
                self.assertEqual(data["permissionDecision"], "deny")
                self.assertIn("pressure level is 4", data["permissionDecisionReason"])
                data = self.gate(cmd, outside_mb=14 * 1024 + 100)
                self.assertEqual(data["permissionDecision"], "deny")
                self.assertIn("less than 2 GB", data["permissionDecisionReason"])

    def test_an_allowed_server_holds_a_lease_behind_one_wait_line(self):
        home = tempfile.mkdtemp()
        data = self.gate("vite -p 3010", home=home, session_id="s1", tool_input={"run_in_background": True})
        job, rest = self.split(data)
        self.assertEqual(rest, "vite -p 3010")
        self.assertTrue(data["updatedInput"]["run_in_background"])
        [entry] = self.state(home)["jobs"]
        self.assertEqual((entry["id"], entry["state"], entry["server"], entry["kind"], entry["peak"], entry["session"]),
                         (job, "reserved", True, "server", 1000, "s1"))
        self.assertIn("lease", data["additionalContext"])

    def test_a_denied_server_takes_no_lease(self):
        home = tempfile.mkdtemp()
        self.assertEqual(self.gate("flask run", home=home, pressure=4)["permissionDecision"], "deny")
        self.assertEqual(self.state(home)["jobs"], [])

    def test_a_resent_server_command_keeps_its_lease_and_runs_unchanged(self):
        home = tempfile.mkdtemp()
        job, _ = self.split(self.gate("rails server", home=home, session_id="s1"))
        self.assertIsNone(self.gate(f"{QUEUE} wait {job} || exit 125\nrails server", home=home, session_id="s1"))
        self.assertEqual([e["id"] for e in self.state(home)["jobs"]], [job])

    def test_a_server_resent_with_an_ended_lease_gets_a_new_one(self):
        home = tempfile.mkdtemp()
        data = self.gate(f"{QUEUE} wait q-999 || exit 125\nnext dev", home=home, session_id="s1")
        job, rest = self.split(data)
        self.assertNotEqual(job, "q-999")
        self.assertEqual(rest, "next dev")
        self.assertEqual([e["id"] for e in self.state(home)["jobs"]], [job])

    def test_serve_take_the_lease_of_what_they_start(self):
        base = tempfile.mkdtemp()
        for folder in ("app1", "app2", "scripts"):
            os.makedirs(os.path.join(base, folder))
        for cmd, cwd, kind in [("./scripts/serve.sh app1", "app1", "devserver"),
                               ("scripts/serve.sh app1", "app2", "apiserver"),
                               ("cd app1 && ./scripts/serve.sh app1", "", "devserver"),
                               ("./scripts/serve.sh app1", "", "server")]:
            with self.subTest(cmd=cmd):
                home = tempfile.mkdtemp()
                self.gate(cmd, home=home, cwd=os.path.join(base, cwd))
                self.assertEqual([e["kind"] for e in self.state(home)["jobs"]], [kind])
        for cmd in ["uvicorn --help", "bash scripts/other.sh start"]:
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.gate(cmd))

    def test_background_and_unparsable_commands_keep_the_old_deny_rules(self):
        for cmd in ["unitrun &", "unitrun > log 2>&1 &", "unitrun & wait", "pnpm build & wait", "npm build & sleep 1",
                    "unitrun 'unclosed", "unitrun &|", "unitrun &!", "unitrun & >/dev/null", "unitrun >log & >/dev/null; echo x",
                    "unitrun &\necho x", "unitrun & 2>/dev/null", "unitrun&", "(unitrun &)", "unitrun & # bg",
                    "bash -c 'unitrun &'", 'sh -c "unitrun >/dev/null 2>&1 &"', "zsh -c 'unitrun &|'",
                    'bash -lc "cd x && unitrun &"', "nohup sh -c 'unitrun & wait'",
                    "timeout 60 bash -c \"sh -c 'unitrun &'\"", "bash -c \"unitrun 'unclosed\""]:
            with self.subTest(cmd=cmd):
                home = tempfile.mkdtemp()
                self.assertIsNone(self.gate(cmd, home=home, pressure=4))
                data = self.gate(cmd, home=home, available=1024)
                self.assertIn("only 1.0 GB of memory is available (the minimum is 2 GB)", data["permissionDecisionReason"])
                data = self.gate(cmd, home=home, ps=[UNIT_RUN, WEB_BUILD])
                self.assertIn("2 heavy jobs already run", data["permissionDecisionReason"])
                self.assertFalse(os.path.exists(os.path.join(home, "state.json")))

    def test_redirects_are_not_background(self):
        for cmd in ["unitrun > log 2>&1", "unitrun &> log", "unitrun >&2", "unitrun &>> log", "unitrun |& tee log",
                    "true && unitrun", "echo 'a & b'; unitrun", 'echo "x & y" && unitrun', "unitrun # a & b", "unitrun 2<&0",
                    "echo a\\& && unitrun", "bash -c 'unitrun && echo ok'", "sh -c 'unitrun 2>&1 | tail -3'"]:
            with self.subTest(cmd=cmd):
                self.assertIn("updatedInput", self.gate(cmd))

    def test_docker_build_and_databuild_are_queued_with_their_rules(self):
        home = tempfile.mkdtemp()
        self.gate("podman build .", home=home)
        self.gate("bulkbuild -c c.json x.csv", home=home)
        jobs = self.state(home)["jobs"]
        self.assertEqual([(e["excl"], e["peak"]) for e in jobs][0], ("container", 500))
        self.assertEqual(jobs[1]["excl"], "all")

    def test_too_large_job_is_wrapped_and_the_note_says_it_fails(self):
        home = tempfile.mkdtemp()
        with open(os.path.join(home, "history.jsonl"), "w") as handle:
            handle.write(json.dumps({"sig": "test||suite||", "peak": 12400, "dur": 5, "cpu": 1}) + "\n")
        data = self.gate("unitrun", home=home, cwd="/")
        job, _ = self.split(data)
        self.assertIn("Too large", data["additionalContext"])
        self.assertEqual(self.state(home)["jobs"][0]["state"], "parked")

    def test_job_that_ran_once_near_the_limit_is_not_too_large(self):
        home = tempfile.mkdtemp()
        with open(os.path.join(home, "history.jsonl"), "w") as handle:
            handle.write(json.dumps({"sig": "test||suite||", "peak": 11200, "dur": 5, "cpu": 1, "rc": 0}) + "\n")
        self.assertNotIn("Too large", self.gate("unitrun", home=home, cwd="/")["additionalContext"])

    def test_unexpected_input_falls_back_to_the_old_rules(self):
        for cmd in ["unitrun a\u0000b", "unitrun \ud800"]:
            with self.subTest(cmd=repr(cmd)):
                payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}, "session_id": "s\ud800"})
                for available, want in ((1024, "only 1.0 GB of memory is available (the minimum is 2 GB)"), (8192, None)):
                    env = dict(os.environ, HEAVY_GATE_AVAILABLE_MB=str(available), **queue_env(tempfile.mkdtemp()))
                    ps = tempfile.NamedTemporaryFile("w", suffix=".ps", delete=False)
                    ps.write(NODE_IDLE + "\n")
                    ps.close()
                    env["HEAVY_GATE_PS_FILE"] = ps.name
                    out = subprocess.run([sys.executable, HOOK], input=payload, capture_output=True, text=True, env=env)
                    os.unlink(ps.name)
                    self.assertEqual((out.returncode, out.stderr), (0, ""))
                    if want:
                        self.assertIn(want, json.loads(out.stdout)["hookSpecificOutput"]["permissionDecisionReason"])
                    else:
                        self.assertEqual(out.stdout, "")

    def test_signature_keeps_the_targets_apart(self):
        home = tempfile.mkdtemp()
        self.gate("unitrun test/tools", home=home)
        self.gate("unitrun", home=home)
        self.gate("unitrun -q test/b test/a", home=home)
        sigs = [e["sig"] for e in self.state(home)["jobs"]]
        self.assertEqual([s.rsplit("|", 1)[1] for s in sigs], ["test/tools", "", "test/a test/b"])

    def test_admitted_main_session_call_is_marked_foreground(self):
        home = tempfile.mkdtemp()
        self.gate("unitrun", home=home)
        self.gate("unitrun -q", home=home, tool_input={"run_in_background": True})
        self.assertEqual([e["fg"] for e in self.state(home)["jobs"]], [True, False])

    def test_state_keeps_no_secret_argument(self):
        home = tempfile.mkdtemp()
        self.gate("unitrun --password hunter2x tests/", home=home)
        self.gate("unitrun --db-url=dbhost://u:pw@h/db", home=home)
        self.gate("unitrun dbhost://u:pw@h/db", home=home)
        with open(os.path.join(home, "state.json")) as handle:
            text = handle.read()
        for secret in ("hunter2x", "pw@"):
            self.assertNotIn(secret, text)
        sigs = [e["sig"] for e in self.state(home)["jobs"]]
        self.assertIn("tests/", sigs[0])

    def test_state_keeps_no_env_value(self):
        home = tempfile.mkdtemp()
        self.gate("DB_PASSWORD=FAKE-SECRET-123 DATABASE_URL=dbhost://u:FAKE-PW@h/db unitrun", home=home)
        with open(os.path.join(home, "state.json")) as handle:
            self.assertNotIn("FAKE-", handle.read())

    def test_queue_error_falls_back_to_the_old_rules(self):
        home = tempfile.mkdtemp()
        out = run("unitrun", available=1024, ps=[NODE_IDLE], home=home, extra_env={"HEAVY_QUEUE_PS_FILE": "/nonexistent"})
        data = json.loads(out.stdout)["hookSpecificOutput"]
        self.assertIn("only 1.0 GB of memory is available (the minimum is 2 GB)", data["permissionDecisionReason"])

    def test_broken_or_wrong_typed_state_file_is_moved_aside_and_the_old_deny_applies(self):
        for text in ["{broken", json.dumps({"next": 1, "jobs": [], "urgent": {"x": "oops"}}),
                     json.dumps({"next": 1, "jobs": [{"id": "q-1"}], "urgent": {}})]:
            with self.subTest(text=text):
                home = tempfile.mkdtemp()
                with open(os.path.join(home, "state.json"), "w") as handle:
                    handle.write(text)
                out = run("unitrun", available=1024, ps=[NODE_IDLE], home=home)
                self.assertEqual((out.returncode, out.stderr), (0, ""))
                self.assertIn("only 1.0 GB of memory is available (the minimum is 2 GB)",
                              json.loads(out.stdout)["hookSpecificOutput"]["permissionDecisionReason"])
                self.assertTrue(any(n.startswith("state.json.broken") for n in os.listdir(home)))
                self.assertIsNone(self.gate("unitrun", home=home, ps=[NODE_IDLE], legacy=True))

    def test_comment_heredoc_cd_chain_and_exit_code_run_unchanged_in_the_calling_shell(self):
        tmp = os.path.realpath(tempfile.mkdtemp())
        bin_dir = os.path.join(tmp, "bin")
        os.makedirs(bin_dir)
        os.makedirs(os.path.join(tmp, "sub dir"))
        fake = os.path.join(bin_dir, "unitrun")
        with open(fake, "w") as handle:
            handle.write('#!/bin/sh\necho "unitrun in $(basename "$PWD"): $*"\nexit 7\n')
        os.chmod(fake, 0o755)
        env = dict(os.environ, PATH=bin_dir + ":" + os.environ["PATH"], HEAVY_QUEUE_POLL="0.1", CLAUDE_CODE_SESSION_ID="s1",
                   **queue_env(tmp))
        cases = [
            ("cd 'sub dir' && unitrun -q # a comment with } and 'quote", "unitrun in sub dir: -q\n", "sub dir", 7),
            ("cat <<'EOF' > note.txt\nhello $HOME `x` }\nEOF\nunitrun 'a b' \"c\"",
             "unitrun in " + os.path.basename(tmp) + ": a b c\n", "", 7),
            ("unitrun *.zzq-none; cd 'sub dir'", "unitrun in " + os.path.basename(tmp) + ": *.zzq-none\n", "sub dir", 0),
        ]
        for command, expected_out, end_dir, rc in cases:
            with self.subTest(command=command):
                data = self.gate(command, home=tmp, cwd=tmp, session_id="s1")
                shell = 'setopt nonomatch; eval "$CMD" < /dev/null; rc=$?; echo "@$PWD"; exit $rc'
                out = subprocess.run(["/bin/zsh", "-c", shell], cwd=tmp, capture_output=True, text=True, timeout=30,
                                     env=dict(env, CMD=data["updatedInput"]["command"]))
                body, _, where = out.stdout.rpartition("@")
                self.assertEqual((out.returncode, body, out.stderr), (rc, expected_out, ""))
                self.assertEqual(where.strip(), os.path.join(tmp, end_dir).rstrip("/"))
        with open(os.path.join(tmp, "note.txt")) as handle:
            self.assertEqual(handle.read(), "hello $HOME `x` }\n")
        end = time.time() + 10
        while time.time() < end and self.state(tmp)["jobs"]:
            time.sleep(0.1)
        self.assertEqual(self.state(tmp)["jobs"], [])


ENSURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vm_ondemand.py")
ENSURE_LINE = f"{ENSURE} ensure || exit 125"


def probe_re(port=47322):
    return re.compile(r'^nc -z 127\.0\.0\.1 ' + str(port) + r' \|\| \{ echo "The test database on port ' + str(port)
                      + r' is down" >&2; exit 125; \}$')


PROBE_RE = probe_re()


class TestDatabaseProbe(unittest.TestCase):
    gate, state = QueueGate.gate, QueueGate.state

    def command_of(self, data):
        self.assertIsNotNone(data)
        self.assertNotIn("permissionDecision", data)
        return data["updatedInput"]["command"]

    def probe_and_rest(self, data):
        lines = self.command_of(data).split("\n")
        self.assertTrue(PROBE_RE.match(lines[0]), lines[0])
        return lines[0], lines[1:]

    def test_ensure_script_is_beside_the_gate_and_runs(self):
        self.assertTrue(os.access(ENSURE, os.X_OK))

    def test_probe_fails_with_125_and_names_the_port_when_the_database_is_down(self):
        probe, _ = self.probe_and_rest(self.gate("dbcli -h 127.0.0.1 -p 47322 --user app", home=tempfile.mkdtemp(), session_id="s1"))
        free = socket.socket()
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
        free.close()
        out = subprocess.run(["/bin/zsh", "-c", probe.replace("47322", str(port)) + "\necho ran"], capture_output=True, text=True)
        self.assertEqual(out.returncode, 125, out.stderr)
        self.assertNotIn("ran", out.stdout)
        self.assertIn(f"The test database on port {port} is down", out.stderr)

    def test_light_command_that_names_the_database_gets_the_probe(self):
        for cmd in ["dbcli -h 127.0.0.1 -p 47322 --user app", "TEST_DB_URL=db://u@127.0.0.1:47322/t python3 x.py",
                    "cd app2 && export TEST_DB_URL=x && uv run python -c 1", "bash -c 'TEST_DB_URL=x python3 x.py'"]:
            with self.subTest(cmd=cmd):
                data = self.gate(cmd, home=tempfile.mkdtemp(), session_id="s1")
                self.assertEqual(self.probe_and_rest(data)[1], [cmd])
                self.assertIn("test database answers on 127.0.0.1:47322", data["additionalContext"])
                self.assertNotIn("timeout", data["updatedInput"])

    def test_named_test_file_with_the_database_gets_the_probe(self):
        cmd = "TEST_DB_URL=db://app:app@localhost:47322/app_test unitrun test/test_a.py"
        data = self.gate(cmd, home=tempfile.mkdtemp(), session_id="s1")
        self.assertEqual(self.probe_and_rest(data)[1], [cmd])
        self.assertNotIn("vm_ondemand", self.command_of(data))

    def test_queued_database_suite_gets_the_probe_after_the_wait_line(self):
        cmd = "cd app2 && uv run unitrun -m db"
        lines = self.command_of(self.gate(cmd, home=tempfile.mkdtemp(), session_id="s1")).split("\n")
        self.assertTrue(WAIT_LINE.match(lines[0]), lines[0])
        self.assertTrue(PROBE_RE.match(lines[1]), lines[1])
        self.assertEqual(lines[2:], [cmd])

    def test_resent_call_keeps_one_probe_and_its_queue_place(self):
        home = full_home()
        cmd = "unitrun -m 'db and not slow'"
        wrapped = self.command_of(self.gate(cmd, home=home, session_id="s1"))
        jobs = len(self.state(home)["jobs"])
        resent = self.gate(wrapped, home=home, session_id="s1")
        self.assertEqual(resent["updatedInput"], {"command": wrapped, "run_in_background": True})
        self.assertEqual(len(self.state(home)["jobs"]), jobs)
        self.assertEqual(len([l for l in wrapped.split("\n") if PROBE_RE.match(l)]), 1)

    def test_resent_light_call_passes_unchanged(self):
        cmd = "dbcli -p 47322"
        wrapped = self.command_of(self.gate(cmd, home=tempfile.mkdtemp(), session_id="s1"))
        self.assertIsNone(self.gate(wrapped, home=tempfile.mkdtemp(), session_id="s1"))

    def test_old_ensure_line_with_database_words_becomes_one_probe(self):
        cmd = "dbcli -p 47322"
        data = self.gate(f"{ENSURE_LINE}\n{cmd}", home=tempfile.mkdtemp(), session_id="s1")
        self.assertEqual(self.probe_and_rest(data)[1], [cmd])
        self.assertNotIn("vm_ondemand", self.command_of(data))

    def test_old_ensure_line_without_database_words_goes_without_a_probe(self):
        for cmd in ["ls", "unitrun test/test_a.py"]:
            with self.subTest(cmd=cmd):
                data = self.gate(f"{ENSURE_LINE}\n{cmd}", home=tempfile.mkdtemp(), session_id="s1")
                self.assertEqual(self.command_of(data), cmd)

    def test_old_ensure_line_before_container_work_stays(self):
        cmd = "podman build -t x ."
        lines = self.command_of(self.gate(f"{ENSURE_LINE}\n{cmd}", home=tempfile.mkdtemp(), session_id="s1")).split("\n")
        self.assertTrue(WAIT_LINE.match(lines[0]), lines[0])
        self.assertEqual(lines[1:], [ENSURE_LINE, cmd])
        for cmd in ["docker ps", "podman-compose ps", "vmctl status", "cd x && ./run_local.sh", "bash scripts/sandbox.sh"]:
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.gate(f"{ENSURE_LINE}\n{cmd}", home=tempfile.mkdtemp(), session_id="s1"))

    def test_resent_probe_with_another_port_is_replaced(self):
        sys.modules.pop("heavy_job_gate", None)
        import heavy_job_gate
        for port in (55491, 55555):
            with self.subTest(port=port):
                stale = heavy_job_gate.probe_line(port)
                lines = self.command_of(self.gate(f"{stale}\ndbcli -p 47322", home=tempfile.mkdtemp(),
                                                  session_id="s1")).split("\n")
                self.assertNotIn(stale, lines)
                self.assertEqual(len([l for l in lines if "nc -z" in l]), 1, lines)
                self.assertEqual(lines[1:], ["dbcli -p 47322"])

    def test_probe_uses_the_port_setting(self):
        data = self.gate("dbcli -p 55491", home=tempfile.mkdtemp(), session_id="s1",
                         extra_env={"VM_ONDEMAND_PORT": "55491"})
        self.assertTrue(probe_re(55491).match(self.command_of(data).split("\n")[0]), self.command_of(data))
        self.assertIn("127.0.0.1:55491", data["additionalContext"])

    def test_old_ensure_line_behind_a_wait_line_without_database_words_goes(self):
        stale = f"{QUEUE} wait q-999 || exit 125\n{ENSURE_LINE}\nunitrun test/"
        lines = self.command_of(self.gate(stale, home=tempfile.mkdtemp(), session_id="s1")).split("\n")
        self.assertTrue(WAIT_LINE.match(lines[0]), lines[0])
        self.assertEqual(lines[1:], ["unitrun test/"])

    def test_commands_without_database_use_stay_unchanged(self):
        for cmd in ["lsof -nP -iTCP:47322 -sTCP:LISTEN", "grep 47322 notes.md", "ls", "echo TEST_DB_URL",
                    "unitrun -m 'not db' test/test_a.py", "sh -c 'lsof -nP -iTCP:47322'"]:
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.gate(cmd, home=tempfile.mkdtemp(), session_id="s1"))

    def test_not_database_suite_gets_no_probe(self):
        data = self.gate('unitrun -m "not db"', home=tempfile.mkdtemp(), session_id="s1")
        self.assertNotIn("nc -z", self.command_of(data))

    def test_deny_stays_a_deny(self):
        data = self.gate("TEST_DB_URL=x npx specrun", home=tempfile.mkdtemp(), session_id="s1")
        self.assertEqual(data["permissionDecision"], "deny")
        self.assertNotIn("updatedInput", data)

    def test_forged_ensure_path_is_not_trusted(self):
        forged = "/tmp/vm_ondemand.py ensure || exit 125\ndbcli -p 47322"
        data = self.gate(forged, home=tempfile.mkdtemp(), session_id="s1")
        self.assertEqual(self.probe_and_rest(data)[1], forged.split("\n"))


class GateRound1(unittest.TestCase):
    gate, state = QueueGate.gate, QueueGate.state
    command_of = TestDatabaseProbe.command_of
    probe_and_rest = TestDatabaseProbe.probe_and_rest

    def test_b4_other_database_forms_get_the_probe(self):
        for cmd in ["uv run unitrun -mdb test/sketches", 'UNITRUN_ADDOPTS="-m db" uv run unitrun test/sketches',
                    'uv run unitrun --override-ini="addopts=-m db" test/sketches']:
            with self.subTest(cmd=cmd):
                data = self.gate(cmd, home=tempfile.mkdtemp(), session_id="s1")
                self.assertEqual(len([l for l in self.command_of(data).split("\n") if PROBE_RE.match(l)]), 1)

    def test_exec_into_a_container_gets_no_probe(self):
        data = self.gate("podman exec test-db dbcli --user app -c 'ping'", home=tempfile.mkdtemp(), session_id="s1")
        self.assertNotIn("nc -z", json.dumps(data))

    def test_b7_bare_numbers_get_no_probe(self):
        for cmd in ["kill 47322", "gh run view 47322"]:
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.gate(cmd, home=tempfile.mkdtemp(), session_id="s1"))

    def test_m2_no_timeout_is_forced(self):
        data = self.gate("dbcli -h 127.0.0.1 -p 47322", home=tempfile.mkdtemp(), session_id="s1",
                         tool_input={"timeout": 120000})
        self.assertEqual(data["updatedInput"]["timeout"], 120000)
        data = self.gate("dbcli -h 127.0.0.1 -p 47322", home=tempfile.mkdtemp(), session_id="s1")
        self.assertNotIn("timeout", data["updatedInput"])

    def test_b9_wait_line_of_a_pruned_job_is_dropped(self):
        home = tempfile.mkdtemp()
        stale = f"{QUEUE} wait q-999 || exit 125\n{ENSURE_LINE}\nunitrun -m db"
        lines = self.command_of(self.gate(stale, home=home, session_id="s1")).split("\n")
        self.assertEqual(len([l for l in lines if WAIT_LINE.match(l)]), 1)
        self.assertNotIn("q-999", lines[0])
        self.assertTrue(PROBE_RE.match(lines[1]), lines[1])
        self.assertEqual(lines[2:], ["unitrun -m db"])


class ConfigReplacesDefaults(unittest.TestCase):
    """The tools, the worker cap and the probe come from the config file; a default name that the file drops is not gated."""

    def config(self, section):
        handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        json.dump({"heavy_job_gate": section}, handle)
        handle.close()
        self.addCleanup(os.unlink, handle.name)
        return {"CLAUDE_HOOKS_CONFIG": handle.name}

    def outcome(self, command, extra_env):
        out = run(command, available=8192, ps=[NODE_IDLE], extra_env=extra_env)
        self.assertEqual((out.returncode, out.stderr), (0, ""))
        return json.loads(out.stdout)["hookSpecificOutput"] if out.stdout else None

    def test_a_custom_tool_is_gated_and_a_dropped_default_is_not(self):
        env = self.config({"tools": [{"kind": "build", "program": "zzbuild"}]})
        data = self.outcome("zzbuild --all", env)
        self.assertIn("updatedInput", data)
        self.assertRegex(data["additionalContext"], "admitted this command")
        for cmd in ["cargo build", "go test ./...", "uvicorn app:app", "unitrun"]:
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.outcome(cmd, env))

    def test_the_default_tools_cover_several_ecosystems(self):
        env = {"CLAUDE_HOOKS_CONFIG": "/nonexistent/config.json"}
        for cmd in ["go test ./...", "cargo build", "mvn test", "rspec", "gunicorn app:app", "mypy src"]:
            with self.subTest(cmd=cmd):
                self.assertIn("updatedInput", self.outcome(cmd, env))

    def test_with_no_worker_cap_in_the_config_nothing_is_denied_for_workers(self):
        data = self.outcome("vitest run", {"CLAUDE_HOOKS_CONFIG": "/nonexistent/config.json"})
        self.assertNotIn("permissionDecision", data)

    def test_a_worker_cap_from_the_config_denies_an_uncapped_run_and_passes_a_capped_one(self):
        env = self.config({"worker_caps": [{"tool": "mocha", "flag": "--parallel-jobs", "max": 3,
                                           "label": "mocha", "hint": "--parallel-jobs=3"}]})
        data = self.outcome("mocha test/", env)
        self.assertEqual(data["permissionDecision"], "deny")
        self.assertIn("--parallel-jobs=3", data["permissionDecisionReason"])
        self.assertNotIn("permissionDecision", self.outcome("mocha --parallel-jobs=2 test/", env))
        self.assertEqual(self.outcome("mocha --parallel-jobs=9 test/", env)["permissionDecision"], "deny")

    def test_the_database_probe_is_off_without_a_config_command(self):
        env = self.config({})
        env["CLAUDE_HOOKS_CONFIG"] = env["CLAUDE_HOOKS_CONFIG"]
        self.assertIsNone(self.outcome("TEST_DB_URL=x python3 x.py", env))


if __name__ == "__main__":
    unittest.main()
