import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "heavy_job_gate.py")
QUEUE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "heavy_queue.py")
JEST_FLAGS = "--maxWorkers=4 --workerIdleMemoryLimit=512MB --coverage=false"

# Format copied from a real `ps -axo pid=,etime=,rss=,args=` run; no jest or pytest ran on the
# machine at write time, so these lines follow that format with realistic args.
NODE_IDLE = "  730    00:18 343072 node real.js orig /Users/example/.claude/projects/x.jsonl"
NEXT_START = "25028    02:46  32864 npm exec next start -p 3001"
JEST_PARENT = " 5100    03:10 210000 node /home/user/repo/frontend/node_modules/.bin/jest --maxWorkers=4"
JEST_WORKERS = [
    f" {5200 + i}    03:09 {400000 + i} /Users/example/.nvm/versions/node/v24.19.0/bin/node "
    "/home/user/repo/frontend/node_modules/jest-worker/build/workers/processChild.js"
    for i in range(8)
]
PYTEST = " 6100    10:02 900000 /home/user/repo/backend/.venv/bin/python -m pytest test/ -x"
UV_PYTEST = " 6099    10:02  30000 uv run pytest test/ -x"
NEXT_BUILD = " 7100    01:30 800000 node /home/user/repo/frontend/node_modules/.bin/next build"
TSC = " 7200    00:40 700000 node /home/user/repo/frontend/node_modules/typescript/bin/tsc --noEmit"
PNPM_BUILD_PARENT = " 7099    01:31  60000 node /opt/homebrew/bin/pnpm build"
OTHER_BUILD = " 7300    20:00 500000 /usr/local/bin/data_build -c /srv/data/config/other-config.json /srv/data/input/other-latest.csv"
BUILD = " 7301    19:59 600000 /usr/local/bin/data_build -c config.json x.csv"


def queue_env(home, outside_mb=2048, pressure=1):
    """Seams that keep the queue off the real machine: own state dir, fake process list, fixed pressure."""
    queue_ps = os.path.join(home, "fake.ps")
    with open(queue_ps, "w") as handle:
        handle.write(f"1 0 {outside_mb * 1024} 0:01.00\n")
    return {"HEAVY_QUEUE_HOME": home, "HEAVY_QUEUE_PS_FILE": queue_ps, "HEAVY_QUEUE_PRESSURE": str(pressure),
            "HEAVY_QUEUE_TOTAL_MB": "16384"}


def run(command, free=None, ps=None, path=None, cwd=None, session_id=None, agent_id=None, extra_env=None, legacy=False,
        pressure=1, outside_mb=2048, home=None, tool_input=None):
    env = dict(os.environ)
    env.pop("HEAVY_GATE_FREE_PCT", None)
    env.pop("CLAUDE_CODE_SESSION_ATTENDED", None)
    home = home or tempfile.mkdtemp()
    env.update(queue_env(home, outside_mb, pressure))
    if legacy:
        with open(os.path.join(home, "state.json"), "w") as handle:
            handle.write("{broken")
    env.update(extra_env or {})
    env.pop("HEAVY_GATE_PS_FILE", None)
    if free is not None:
        env["HEAVY_GATE_FREE_PCT"] = str(free)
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
           "pid": os.getpid(), "started": time.time(), "excl": None, "kind": "pytest", "label": "pytest"}
    with open(os.path.join(home, "state.json"), "w") as handle:
        json.dump({"next": 1, "jobs": [job], "urgent": {}}, handle)
    return home


class HeavyJobGate(unittest.TestCase):
    def outcome(self, command, free=64, ps=(NODE_IDLE,), **kw):
        """("pass", ""), ("deny", reason) or ("queue", hookSpecificOutput)."""
        out = run(command, free=free, ps=list(ps), **kw)
        self.assertEqual((out.returncode, out.stderr), (0, ""))
        if not out.stdout:
            return "pass", ""
        data = json.loads(out.stdout)["hookSpecificOutput"]
        if "updatedInput" in data:
            self.assertNotIn("permissionDecision", data)
            return "queue", data
        self.assertEqual(data["permissionDecision"], "deny")
        return "deny", data["permissionDecisionReason"]

    def denied(self, command, free=64, ps=(NODE_IDLE,), **kw):
        kind, detail = self.outcome(command, free=free, ps=ps, **kw)
        return kind == "deny", detail if kind == "deny" else ""

    def legacy_denied(self, command, free=64, ps=(NODE_IDLE,), **kw):
        return self.denied(command, free=free, ps=ps, legacy=True, **kw)

    def queued(self, command, **kw):
        kind, data = self.outcome(command, **kw)
        self.assertEqual(kind, "queue", (command, data))
        return data

    def test_output_shape(self):
        out = run("pytest", free=10, ps=[NODE_IDLE], legacy=True)
        data = json.loads(out.stdout)["hookSpecificOutput"]
        self.assertEqual(data["hookEventName"], "PreToolUse")
        self.assertEqual(data["permissionDecision"], "deny")

    def test_heavy_commands_pass_when_there_is_room(self):
        for cmd in [
            "pytest", "python -m pytest -x", "uv run pytest test/", "cd backend && uv run python -m pytest",
            f"pnpm jest --maxWorkers=4", f"pnpm test {JEST_FLAGS}", f"npm test -- --maxWorkers=2",
            f"pnpm run test {JEST_FLAGS}", f"npx jest {JEST_FLAGS}",
            "pnpm build", "next build", "npm run build", "next dev", "pnpm typecheck", "tsc --noEmit",
            "npx tsc", "docker run alpine", "docker compose up -d", "docker-compose up", "docker compose start",
            "colima start", "data_build -c c.json x.csv", "FOO=1 pytest",
        ]:
            with self.subTest(cmd=cmd):
                kind, data = self.outcome(cmd)
                self.assertNotEqual(kind, "deny", data)
                if kind == "queue":
                    self.assertNotIn("run_in_background", data["updatedInput"])
                    self.assertRegex(data["additionalContext"], "admitted this command|gave this server the lease")

    def test_heavy_commands_are_denied_when_memory_is_low(self):
        for cmd in [
            "pytest", "python3 -m pytest", "uv run pytest", f"pnpm test {JEST_FLAGS}", f"jest {JEST_FLAGS}",
            "pnpm build", "next build", "npm run build", "next dev", "pnpm typecheck", "npx tsc",
            "docker run alpine", "docker compose up", "docker compose start", "colima start", "cd frontend && pnpm build",
        ]:
            with self.subTest(cmd=cmd):
                deny, out = self.legacy_denied(cmd, free=12)
                self.assertTrue(deny)
                self.assertIn("12%", out)

    def test_command_that_only_mentions_a_heavy_word_passes(self):
        for cmd in [
            'git commit -m "fix pytest flake"', "grep pytest file", "cat jest.config.ts",
            'git commit -m "a; pytest && pnpm build"', "echo 'pnpm test'", "ls", "pnpm install", "pnpm lint",
            "git log --grep=tsc", "docker ps", "docker compose logs", "todo list acme hi",
            "grep -rn 'jest' frontend | head", "pnpm add jest-extended",
        ]:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.outcome(cmd, free=1, ps=[PYTEST, NEXT_BUILD], pressure=4), ("pass", ""))

    def test_heavy_command_after_operator_is_found(self):
        for cmd in ["echo hi && pytest", "echo hi; next build", "false || tsc", "echo\npytest", "cat x | pytest"]:
            with self.subTest(cmd=cmd):
                self.queued(cmd)

    def test_jest_without_worker_cap_is_denied_with_the_right_form(self):
        for cmd in ["pnpm test", "jest", "npx jest src", "pnpm jest", "npm test", "pnpm run test", "cd frontend && pnpm test"]:
            with self.subTest(cmd=cmd):
                deny, out = self.denied(cmd, free=90, ps=[NODE_IDLE])
                self.assertTrue(deny)
                self.assertIn(JEST_FLAGS, out)

    def pkg_dir(self, test_script):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with open(os.path.join(tmp.name, "package.json"), "w") as handle:
            json.dump({"scripts": {"test": test_script}}, handle)
        return tmp.name

    def test_npm_test_with_node_test_script_is_not_jest(self):
        cwd = self.pkg_dir('node --test "src/**/*.test.ts"')
        for cmd in ["npm test", "npm run test", "pnpm test", f"cd {cwd} && npm test"]:
            with self.subTest(cmd=cmd):
                run_cwd = None if cmd.startswith("cd ") else cwd
                self.assertEqual(self.outcome(cmd, free=90, ps=[NODE_IDLE], cwd=run_cwd, pressure=4), ("pass", ""))

    def test_npm_test_with_jest_script_in_package_json_is_still_jest(self):
        cwd = self.pkg_dir("jest --coverage")
        for cmd in ["npm test", "npm run test", f"cd {cwd} && npm test"]:
            with self.subTest(cmd=cmd):
                run_cwd = None if cmd.startswith("cd ") else cwd
                deny, out = self.denied(cmd, free=90, ps=[NODE_IDLE], cwd=run_cwd)
                self.assertTrue(deny)
                self.assertIn(JEST_FLAGS, out)

    def test_jest_with_worker_cap_passes_when_there_is_room(self):
        self.assertFalse(self.denied("pnpm test --maxWorkers=4 --workerIdleMemoryLimit=512MB --coverage=false")[0])
        self.assertFalse(self.denied("pnpm jest --maxWorkers 2")[0])

    def test_memory_exactly_at_threshold_passes_and_below_denies(self):
        self.assertFalse(self.legacy_denied("pytest", free=30)[0])
        self.assertTrue(self.legacy_denied("pytest", free=29)[0])

    def test_one_running_job_passes_two_deny(self):
        self.assertFalse(self.legacy_denied("pytest", ps=[PYTEST, NODE_IDLE])[0])
        deny, out = self.legacy_denied("pytest", ps=[PYTEST, NEXT_BUILD])
        self.assertTrue(deny)

    def test_typecheck_skips_the_two_jobs_rule_with_40_percent_free(self):
        two = [PYTEST, NEXT_BUILD]
        for command in ["tsc --noEmit", "npx tsc --noEmit -p ."]:
            with self.subTest(command=command):
                self.assertFalse(self.legacy_denied(command, free=40, ps=two)[0])
                self.assertTrue(self.legacy_denied(command, free=39, ps=two)[0])
        self.assertTrue(self.legacy_denied("pytest", free=64, ps=two)[0])

    def test_eight_jest_workers_count_as_one_job(self):
        ps = [JEST_PARENT] + JEST_WORKERS
        self.assertFalse(self.legacy_denied("pytest", ps=ps)[0])
        self.assertFalse(self.legacy_denied("pytest", ps=JEST_WORKERS)[0])
        deny, _ = self.legacy_denied("pytest", ps=ps + [PYTEST])
        self.assertTrue(deny)

    def test_pnpm_test_parent_counts_as_a_jest_job(self):
        parent = " 5000    03:11  60000 node /opt/homebrew/bin/pnpm test --maxWorkers=4"
        deny, _ = self.legacy_denied("pytest", ps=[parent, PYTEST])
        self.assertTrue(deny)

    def test_each_kind_of_running_job_counts(self):
        for job in [PYTEST, NEXT_BUILD, TSC, OTHER_BUILD, BUILD, JEST_PARENT]:
            with self.subTest(job=job):
                others = [j for j in [PYTEST, NEXT_BUILD, TSC] if j != job]
                self.assertTrue(self.legacy_denied("pytest", ps=[job, others[0]])[0])

    def test_wrapper_parents_do_not_double_count(self):
        self.assertFalse(self.legacy_denied("pytest", ps=[UV_PYTEST, PYTEST])[0])
        self.assertFalse(self.legacy_denied("pytest", ps=[PNPM_BUILD_PARENT, NEXT_BUILD])[0])

    def test_idle_next_start_and_shell_wrappers_do_not_count(self):
        shell = " 800    00:05   5000 /bin/zsh -c eval 'pytest test/ && next build'"
        self.assertFalse(self.legacy_denied("pytest", ps=[NEXT_START, shell, PYTEST])[0])

    def test_message_lists_jobs_and_the_rule(self):
        deny, out = self.legacy_denied("pytest", free=41, ps=[PYTEST, NEXT_BUILD, NODE_IDLE])
        self.assertTrue(deny)
        self.assertIn("6100", out)
        self.assertIn("10:02", out)
        self.assertIn("878 MB", out)
        self.assertIn("-m pytest test/ -x", out)
        self.assertIn("7100", out)
        self.assertIn("41%", out)
        self.assertIn("never kill", out.lower())
        self.assertIn("wait", out.lower())
        self.assertIn("ask the user", out.lower())

    def test_args_are_cut_to_80_characters(self):
        deny, out = self.legacy_denied("pytest", ps=[OTHER_BUILD, PYTEST])
        self.assertIn(OTHER_BUILD.split(None, 3)[3][:80], out)
        self.assertNotIn(OTHER_BUILD.split(None, 3)[3][:81], out)

    def test_jest_group_rss_is_summed(self):
        deny, out = self.legacy_denied("pytest", ps=[JEST_PARENT] + JEST_WORKERS + [PYTEST])
        self.assertIn("3330 MB", out)

    def test_fail_open_when_memory_pressure_fails(self):
        empty = tempfile.mkdtemp()
        out = run("pytest", ps=[PYTEST, NEXT_BUILD], path=empty, legacy=True)
        self.assertEqual((out.returncode, out.stdout), (0, ""))

    def test_fail_open_when_free_pct_does_not_parse(self):
        out = run("pytest", free="lots", ps=[PYTEST, NEXT_BUILD], legacy=True)
        self.assertEqual((out.returncode, out.stdout), (0, ""))

    def test_fail_open_when_ps_file_is_missing(self):
        home = tempfile.mkdtemp()
        with open(os.path.join(home, "state.json"), "w") as handle:
            handle.write("{broken")
        env = dict(os.environ, HEAVY_GATE_FREE_PCT="5", HEAVY_GATE_PS_FILE="/nonexistent/ps.txt", **queue_env(home))
        payload = {"tool_name": "Bash", "tool_input": {"command": "pytest"}}
        out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True, env=env)
        self.assertEqual((out.returncode, out.stdout), (0, ""))

    def test_fail_open_when_ps_output_does_not_parse(self):
        for text in ["", "garbage without numbers\nmore garbage\n"]:
            with self.subTest(text=text):
                out = run("pytest", free=5, ps=text, legacy=True)
                self.assertEqual((out.returncode, out.stdout), (0, ""))

    def test_non_heavy_command_never_reads_memory_or_ps(self):
        out = run("ls -la", free=1, ps=[PYTEST, NEXT_BUILD])
        self.assertEqual(out.stdout, "")

    def test_bad_input_and_other_tools_pass(self):
        out = subprocess.run([sys.executable, HOOK], input="not json", capture_output=True, text=True)
        self.assertEqual((out.returncode, out.stdout), (0, ""))
        payload = {"tool_name": "Read", "tool_input": {"command": "pytest"}}
        env = dict(os.environ, HEAVY_GATE_FREE_PCT="1")
        out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True, env=env)
        self.assertEqual(out.stdout, "")

    def test_unbalanced_quote_does_not_crash(self):
        out = run("echo 'unterminated pytest", free=1, ps=[NODE_IDLE])
        self.assertEqual((out.returncode, out.stdout), (0, ""))

    def test_heredoc_bodies_are_not_commands(self):
        for cmd in [
            "cat > a.md <<EOF\npytest is fast\nEOF", "git commit -F - <<EOF\nnext build now passes\nEOF",
            "python3 - <<'EOF'\nprint(1)\npytest\nEOF", 'cat <<"X"\npnpm build\nX\necho done',
            "cat <<-EOF\n\tpytest\n\tEOF", "cat <<EOF\npytest without a closing line",
            "git commit -m \"$(cat <<'EOF'\nfix pytest\nEOF\n)\"", "cat <<A <<B\npytest\nA\nnext build\nB",
        ]:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.outcome(cmd, free=10, pressure=4), ("pass", ""))

    def test_command_after_a_heredoc_is_still_checked(self):
        for cmd in ["cat <<EOF\nx\nEOF\npytest", "cat <<-EOF\n\tx\n\tEOF\npnpm build", "cat <<<pytest; pytest"]:
            with self.subTest(cmd=cmd):
                self.queued(cmd)

    def test_next_internal_jest_worker_is_not_a_jest_job(self):
        worker = (" 7110    01:29 300000 /usr/local/bin/node /home/user/repo/frontend/node_modules/"
                  "next/dist/compiled/jest-worker/processChild.js")
        self.assertFalse(self.legacy_denied("pytest", ps=[NEXT_BUILD, worker, worker])[0])

    def test_jest_binary_and_pnpm_store_worker_paths_count(self):
        jest_js = " 5101    03:10 210000 node /x/node_modules/jest/bin/jest.js --maxWorkers=4"
        store = " 5201    03:10 210000 node /x/node_modules/.pnpm/jest-worker@29/node_modules/jest-worker/build/workers/processChild.js"
        for job in [jest_js, store]:
            with self.subTest(job=job):
                self.assertTrue(self.legacy_denied("pytest", ps=[job, PYTEST])[0])

    def test_shell_rows_are_not_jobs(self):
        for shell in [
            " 801    00:05   5000 /bin/zsh -c grep -rn jest-worker node_modules",
            " 802    00:05   5000 bash -c pnpm build",
            " 803    00:05   5000 /bin/sh -c pytest",
        ]:
            with self.subTest(shell=shell):
                self.assertFalse(self.legacy_denied("pytest", ps=[shell, PYTEST])[0])

    def test_data_service_is_not_a_job(self):
        service = " 7400    99:00 400000 /usr/local/bin/data_service data.json 1"
        self.assertFalse(self.legacy_denied("pytest", ps=[service, PYTEST])[0])
        self.assertEqual(self.outcome("data_service data.json", pressure=4)[0], "pass")
        self.queued("data_build -c c.json x.csv")

    def test_light_invocations_pass(self):
        for cmd in [
            "pytest --version", "pytest --help", "pytest -h", "pytest --collect-only -q", "python -m pytest --co",
            "jest --listTests", "pnpm test --showConfig", "npx jest --version", "tsc --version", "tsc -h",
            "uv run pytest --co", "next build --help",
        ]:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.outcome(cmd, free=10, pressure=4), ("pass", ""))

    CLAUDE_DIR = os.path.expanduser("~/.claude")

    def test_pytest_of_hook_tests_only_is_light(self):
        for cmd, cwd in [
            ("cd ~/.claude; python3 -m pytest -q hooks/test_skill_gate.py 2>&1 | tail -3", self.CLAUDE_DIR),
            ("python3 -m pytest -q ~/.claude/hooks/test_skill_gate.py", "/tmp"),
            ("pytest -q test_skill_gate.py test_heavy_job_gate.py -k light", self.CLAUDE_DIR + "/hooks"),
            ("pytest hooks/test_skill_gate.py::Gate::test_near_misses_pass", self.CLAUDE_DIR),
            ("uvx --with pytest pytest -q test_skill_gate.py", self.CLAUDE_DIR + "/hooks"),
            ("uvx --with pyyaml --with pytest pytest -q hooks/test_skill_gate.py", self.CLAUDE_DIR),
        ]:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.outcome(cmd, free=10, cwd=cwd, pressure=4), ("pass", ""))

    def test_pytest_beyond_hook_tests_is_still_heavy(self):
        for cmd, cwd in [
            ("pytest -q", self.CLAUDE_DIR),
            ("pytest hooks/", self.CLAUDE_DIR),
            ("pytest hooks/test_skill_gate.py", "/home/user/repo"),
            ("pytest hooks/test_skill_gate.py", None),
            ("python3 -m pytest hooks/test_skill_gate.py backend/test", self.CLAUDE_DIR),
            ("pytest ~/.claude/hooks/test_skill_gate.py ~/repo/backend/test/test_x.py", "/tmp"),
            ("pytest ~/.claude/hooks/../../repo/backend/test/test_x.py", "/tmp"),
            ("pytest ~/.claude/hooks/skill-gate.py", "/tmp"),
        ]:
            with self.subTest(cmd=cmd):
                self.queued(cmd, cwd=cwd, pressure=4)

    def test_run_of_named_test_files_needs_free_memory(self):
        self.assertEqual(self.queued("pytest test/test_a.py", home=full_home(), outside_mb=15000)["updatedInput"]["run_in_background"], True)
        self.assertEqual(self.queued("npx jest a.test.ts --maxWorkers=2", home=full_home(), outside_mb=15000,
                                     cwd=tempfile.mkdtemp())["updatedInput"]["run_in_background"], True)

    def test_run_of_named_test_files_passes_a_full_job_slot(self):
        for cmd in [
            "pytest -q test/tools/test_sort_rows.py",
            "cd backend && .venv/bin/python -m pytest test/tools/test_sort_rows.py::test_one -x 2>&1 | tail -5",
            "uv run pytest test/a/test_a.py test/b/test_b.py test/c/test_c.py --tb=short",
            "pytest -k rows -p no:cacheprovider test/tools/test_sort_rows.py",
            "pnpm jest components/tools/SortRows.test.tsx --maxWorkers=2",
            "pnpm test components/tools/SortRows.test.tsx -- --maxWorkers=2",
            "npx jest src/a.test.ts src/b.spec.jsx -t 'draws a row' --maxWorkers=2",
            "pytest test/test_a.py && pnpm jest src/a.test.ts --maxWorkers=2",
            "pnpm test src/a.test.tsx src/b.test.tsx --maxWorkers=2 > /tmp/s/jest.log 2>&1; grep Tests: /tmp/s/jest.log",
            "pytest test/test_a.py >/tmp/s/py.log 2> /tmp/s/err.log",
            "uvx --with pytest pytest -q test/test_a.py",
            "uvx --with pytest --python 3.12 pytest test/a/test_a.py test/b/test_b.py",
        ]:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.outcome(cmd, home=full_home(6000)), ("pass", ""))

    def test_wide_runs_still_wait_for_a_job_slot(self):
        for cmd in [
            "pytest",
            "pytest -q",
            "pytest test/",
            "pytest test/tools",
            "pytest -k rows",
            "pytest test/test_a.py test/",
            "pytest test/test_a.py test/test_b.py test/test_c.py test/test_d.py",
            "pytest -n 4 test/test_a.py",
            "pytest -nauto test/test_a.py",
            "pytest --numprocesses=4 test/test_a.py",
            "pytest --pyargs app.tests",
            "pnpm test --maxWorkers=2",
            "pnpm jest SortRows --maxWorkers=2",
            "pnpm jest --maxWorkers=2 --findRelatedTests src/a.test.ts",
            "pnpm jest --maxWorkers=2 --watch src/a.test.ts",
            "pnpm jest --maxWorkers=2 --changedSince=main src/a.test.ts",
            "pytest test/test_a.py; next build",
            "uvx --index-url https://pypi.example/simple pytest test/",
            "uvx -i https://pypi.example/simple --extra-index-url https://x.example pytest test/",
            "uvx --exclude-newer 2026-01-01 --cache-dir /tmp/c pytest test/",
            "uvx pytest@8 test/",
            "pytest test/*.py",
            "pytest test/test_?.py",
            "pnpm jest src/[ab].test.ts --maxWorkers=2",
            "pnpm jest 'src/**/*.test.ts' --maxWorkers=2",
        ]:
            with self.subTest(cmd=cmd):
                data = self.queued(cmd, home=full_home())
                self.assertIs(data["updatedInput"]["run_in_background"], True)
                self.assertIn("Queued as job q-1, position 1", data["additionalContext"])

    def test_run_of_named_test_files_keeps_the_memory_and_worker_rules(self):
        self.queued("pytest test/test_a.py", pressure=4)
        deny, out = self.denied("pnpm jest src/a.test.ts", ps=[NODE_IDLE])
        self.assertTrue(deny)
        self.assertIn(JEST_FLAGS, out)

    def test_every_segment_is_checked(self):
        deny, out = self.denied(f"pnpm test {JEST_FLAGS} && pnpm test", free=90)
        self.assertTrue(deny)
        self.assertIn(JEST_FLAGS, out)
        self.queued("pytest --version && pytest")
        self.queued("jest --listTests; next build")

    def test_wrapped_heavy_commands_are_found(self):
        for cmd in [
            "timeout 60 pytest", "timeout -s KILL 10m pnpm build", "gtimeout 5 tsc", "nice pytest",
            "nice -n 10 pytest", "caffeinate -dims pytest", "caffeinate -t 600 pnpm build", "sudo pytest",
            "sudo -u me pnpm build", "env -i pytest", "env FOO=1 BAR=2 pytest", "bash -c \"pnpm build\"",
            "sh -c 'cd x && pytest'", "zsh -lc 'pnpm build'", "uvx pytest", "uvx --with x pytest",
            "poetry run pytest", "for d in a b; do pytest; done", "if true; then pnpm build; fi",
            "while true; do tsc; done", "if pytest; then echo ok; fi", "for d in a b\ndo\n  pnpm build\ndone",
            "{ pytest; }", "! pytest", "pnpm dev", "npm run dev", "pnpm run dev", "pnpm test:e2e",
            "pnpm run test:e2e", "docker build .", "docker compose build", "docker compose -f x.yml up",
            "docker compose --file x.yml -p p up -d", "docker --context c compose up", "docker buildx build .",
            "data_build -c c.json x.csv",
            f"pnpm -w test {JEST_FLAGS}", f"pnpm test:unit {JEST_FLAGS}", f"npm -w frontend test {JEST_FLAGS}",
        ]:
            with self.subTest(cmd=cmd):
                self.assertNotEqual(self.outcome(cmd, pressure=4)[0], "pass", cmd)

    def test_jest_like_scripts_need_the_cap_and_e2e_does_not(self):
        for cmd in ["pnpm test:unit", "pnpm run test:watch", "pnpm -w test", "npm -w frontend test", "timeout 60 pnpm test",
                    "bash -c 'pnpm test'"]:
            with self.subTest(cmd=cmd):
                deny, out = self.denied(cmd, free=90)
                self.assertTrue(deny, cmd)
                self.assertIn(JEST_FLAGS, out)
        self.assertFalse(self.denied("pnpm test:e2e", free=90)[0])

    def test_jest_in_other_forms_needs_the_cap(self):
        cwd = tempfile.mkdtemp()
        with open(os.path.join(cwd, "package.json"), "w") as handle:
            json.dump({"scripts": {"test": "jest", "t2": "jest --ci", "lint": "eslint ."}}, handle)
        for cmd in ["npm run-script test", "npm tst", "npm rum test", "npm urn test", "npx -y jest", "npx --yes jest",
                    "npx -p jest jest", "node node_modules/jest/bin/jest.js", "pnpm run t2", "pnpm t2", "npm run t2",
                    "npx jest --maxWorkers=99", "npx jest --maxWorkers=100%", "npx jest --maxWorkers 8", "npx jest -w 9"]:
            with self.subTest(cmd=cmd):
                deny, out = self.denied(cmd, free=90, cwd=cwd)
                self.assertTrue(deny, cmd)
                self.assertIn(JEST_FLAGS, out)
        for cmd in ["npx jest --maxWorkers=4", "npx jest --maxWorkers=40%", "npx jest -w 2", "npx jest --maxWorkers 3"]:
            with self.subTest(cmd=cmd):
                self.assertFalse(self.denied(cmd, free=90, cwd=cwd)[0], cmd)
        self.assertEqual(self.outcome("pnpm run lint", free=90, cwd=cwd), ("pass", ""))

    def test_wrapped_harmless_commands_pass(self):
        for cmd in [
            "bash -c 'echo pytest'", "for f in pytest jest; do echo $f; done", "timeout 5 ls", "nice ls",
            "uvx ruff check .", "poetry run ruff", "sudo ls", "env", "case x in pytest) echo;; esac",
            "docker compose -f up.yml logs", "pnpm testing-library", "pnpm run dev-docs",
            "if [ -f x ]; then echo pytest; fi", "docker -H host ps", "gh pr checks 1 --watch", "python3 -m unittest x",
        ]:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.outcome(cmd, free=10, pressure=4), ("pass", ""))

    def test_forking_wrapper_rows_do_not_double_count(self):
        for row in [" 6098    10:02  3000 timeout 600 pytest test/", " 6097    10:02  3000 caffeinate -i pytest",
                    " 6096    10:02  3000 uvx pytest", " 6095    10:02  3000 node /opt/homebrew/bin/pnpm dev"]:
            with self.subTest(row=row):
                self.assertFalse(self.legacy_denied("pytest", ps=[row, PYTEST])[0])

    def test_odd_stdin_fails_open(self):
        env = dict(os.environ, HEAVY_GATE_FREE_PCT="1")
        for text in ["null", "[]", "3", '"x"', '{"tool_name": "Bash", "tool_input": "pytest"}',
                     '{"tool_name": "Bash", "tool_input": {"command": ["pytest"]}}',
                     '{"tool_name": "Bash", "tool_input": {"command": 5}}', '{"tool_name": "Bash"}']:
            with self.subTest(text=text):
                out = subprocess.run([sys.executable, HOOK], input=text, capture_output=True, text=True, env=env)
                self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", ""))

    def test_huge_command_is_allowed_fast(self):
        import time
        start = time.monotonic()
        self.assertEqual(self.outcome("echo " + "a; " * 60000 + "pytest", pressure=4), ("pass", ""))
        self.assertLess(time.monotonic() - start, 2)

WAIT_LINE = re.compile(r"^(/\S+/heavy_queue\.py) wait (q-\d+) \|\| exit 125$")


class QueueGate(unittest.TestCase):
    def gate(self, command, home=None, **kw):
        kw.setdefault("cwd", tempfile.mkdtemp())
        kw.setdefault("free", 64)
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
        data = self.gate("pytest -q", home=home, tool_input={"description": "Run tests", "timeout": 1000})
        self.assertEqual(set(data), {"hookEventName", "updatedInput", "additionalContext"})
        job, rest = self.split(data)
        self.assertEqual(rest, "pytest -q")
        self.assertEqual(data["updatedInput"], {"command": f"{QUEUE} wait {job} || exit 125\npytest -q",
                                                "description": "Run tests", "timeout": 1000})
        self.assertEqual([(e["id"], e["state"]) for e in self.state(home)["jobs"]], [(job, "reserved")])
        self.assertFalse(os.path.exists(os.path.join(home, "jobs")))

    def test_every_part_of_a_mixed_command_stays_visible_to_permission_rules(self):
        for cmd in ["git push origin production && pytest", "app --production migrate && pytest",
                    "rm -rf /tmp/x ; pnpm build", "gh pr create --base production && pnpm build",
                    "cat <<'EOF' > f\n$(git push origin production)\nEOF\npytest"]:
            with self.subTest(cmd=cmd):
                data = self.gate(cmd)
                self.assertNotIn("permissionDecision", data)
                self.assertEqual(self.split(data)[1], cmd)

    def test_main_session_job_that_does_not_fit_goes_to_the_background_with_the_note(self):
        home = full_home()
        data = self.gate("pytest", home=home, session_id="s1")
        self.assertIs(data["updatedInput"]["run_in_background"], True)
        job, rest = self.split(data)
        self.assertEqual(rest, "pytest")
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
        self.assertIn("about 1 minute (estimate)", self.gate("pytest", home=home)["additionalContext"])

    def test_subagent_call_stays_in_the_foreground_with_a_10_minute_timeout(self):
        home = full_home()
        data = self.gate("pytest", home=home, session_id="s1", agent_id="a1")
        self.assertNotIn("run_in_background", data["updatedInput"])
        self.assertEqual(data["updatedInput"]["timeout"], 600000)
        self.assertIn("send the same command again", data["additionalContext"])
        self.assertIn("keeps its place for 5 minutes", data["additionalContext"])
        self.assertEqual(self.state(home)["jobs"][-1]["limit"], 600)

    def test_subagent_retry_of_the_same_command_keeps_its_id_and_place(self):
        home = full_home()
        job, _ = self.split(self.gate("pytest -x", home=home, session_id="s1", agent_id="a1"))
        state = self.state(home)
        entry = next(e for e in state["jobs"] if e["id"] == job)
        created = entry["created"]
        entry.update(state="parked", pid=None, until=time.time() + 300)
        with open(os.path.join(home, "state.json"), "w") as handle:
            json.dump(state, handle)
        again, _ = self.split(self.gate("pytest -x", home=home, session_id="s1", agent_id="a1"))
        self.assertEqual(again, job)
        entry = next(e for e in self.state(home)["jobs"] if e["id"] == job)
        self.assertEqual((entry["state"], entry["created"]), ("waiting", created))
        state = self.state(home)
        next(e for e in state["jobs"] if e["id"] == job).update(state="parked", pid=None, until=time.time() + 300)
        with open(os.path.join(home, "state.json"), "w") as handle:
            json.dump(state, handle)
        self.assertNotEqual(self.split(self.gate("pytest -q", home=home, session_id="s1", agent_id="a1"))[0], job)
        self.assertNotEqual(self.split(self.gate("pytest -x", home=home, session_id="s2", agent_id="a1"))[0], job)

    def test_subagent_note_warns_when_the_job_is_longer_than_the_call_limit(self):
        home = full_home()
        with open(os.path.join(home, "history.jsonl"), "w") as handle:
            handle.write(json.dumps({"sig": "pytest||suite||", "peak": 500, "dur": 700, "cpu": 1, "rc": 0}) + "\n")
        data = self.gate("pytest", home=home, cwd="/", session_id="s1", agent_id="a1")
        self.assertIn("over the 10-minute limit of this call", data["additionalContext"])

    def test_subagent_background_call_keeps_its_choice(self):
        data = self.gate("pytest", home=full_home(), agent_id="a1", tool_input={"run_in_background": True})
        self.assertIs(data["updatedInput"]["run_in_background"], True)
        self.assertNotIn("timeout", data["updatedInput"])

    def test_two_gates_at_the_same_time_never_admit_two_jobs_that_do_not_fit_together(self):
        home = tempfile.mkdtemp()
        env = dict(os.environ, **queue_env(home, outside_mb=12 * 1024))
        env.pop("CLAUDE_CODE_SESSION_ATTENDED", None)
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "pytest"}, "session_id": "s1", "cwd": home})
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
        self.gate("pytest", home=home, session_id="waiting-session")
        state = self.state(home)
        state["jobs"][-1]["pid"] = os.getpid()
        state["urgent"] = {"urgent-session-1": time.time()}
        with open(os.path.join(home, "state.json"), "w") as handle:
            json.dump(state, handle)
        data = self.gate("pytest", home=home, session_id="urgent-session-1")
        self.assertIn("position 1,", data["additionalContext"])
        data = self.gate("pytest", home=home, session_id="third")
        self.assertIn("position 3,", data["additionalContext"])
        self.assertIn("urgent-s", data["additionalContext"])

    def test_resent_wrapped_call_of_its_own_session_is_not_wrapped_again(self):
        home = tempfile.mkdtemp()
        wrapped = self.gate("pytest", home=home, session_id="s1")["updatedInput"]["command"]
        self.assertIsNone(self.gate(wrapped, home=home, session_id="s1"))
        home = full_home()
        data = self.gate("pytest", home=home, session_id="s1")
        wrapped = data["updatedInput"]["command"]
        resent = self.gate(wrapped, home=home, session_id="s1")
        self.assertEqual(resent["updatedInput"], {"command": wrapped, "run_in_background": True})
        sub = self.gate("pytest -x", home=home, session_id="s1", agent_id="a1")["updatedInput"]["command"]
        resent = self.gate(sub, home=home, session_id="s1", agent_id="a1")
        self.assertEqual(resent["updatedInput"], {"command": sub, "timeout": 600000})
        again = self.gate(wrapped, home=home, session_id="s2")
        self.assertEqual(self.split(again)[1], wrapped)
        forged = wrapped.replace(self.split(data)[0], "q-999999999")
        self.assertEqual(self.split(self.gate(forged, home=home, session_id="s1"))[1], wrapped.split("\n", 1)[1])

    def test_own_wait_line_with_another_command_behind_it_is_wrapped_again(self):
        home = tempfile.mkdtemp()
        data = self.gate("pytest -k small", home=home, session_id="s1")
        job, _ = self.split(data)
        swapped = data["updatedInput"]["command"].split("\n", 1)[0] + "\nAPP=app1 pnpm build && data_build -c c.json x.csv"
        again = self.gate(swapped, home=home, session_id="s1")
        new_job, rest = self.split(again)
        self.assertNotEqual(new_job, job)
        self.assertEqual(rest, swapped)
        self.assertEqual(self.state(home)["jobs"][-1]["excl"], "all")

    def test_static_checks_run_on_the_whole_text_also_behind_a_wait_line(self):
        home = full_home()
        job, _ = self.split(self.gate("pytest", home=home, session_id="s1"))
        for cmd in [f"{QUEUE} wait {job} || exit 125\nnpx jest", "~/.claude/hooks/heavy_queue.py status; npx jest",
                    "./heavy_queue.py && pnpm build && npx jest", f"{QUEUE} status; pnpm jest"]:
            with self.subTest(cmd=cmd):
                data = self.gate(cmd, home=home, session_id="s1")
                self.assertEqual(data["permissionDecision"], "deny")
                self.assertIn(JEST_FLAGS, data["permissionDecisionReason"])

    def test_queue_commands_alone_pass(self):
        for cmd in [f"{QUEUE} status", "heavy_queue.py urgent", f"python3 {QUEUE} normal"]:
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.gate(cmd, pressure=4))

    def test_command_too_deeply_nested_to_parse_is_denied(self):
        data = self.gate("npx " * 3000 + "jest")
        self.assertEqual(data["permissionDecision"], "deny")
        self.assertIn("cannot parse", data["permissionDecisionReason"])

    def test_mixed_command_is_queued_whole_and_the_note_says_so(self):
        data = self.gate("git commit -m x && pytest")
        self.assertIn("The whole command waits in the queue, also its light parts.", data["additionalContext"])
        self.assertNotIn("light parts", self.gate("cd backend && pytest")["additionalContext"])

    def test_named_test_files_run_at_once_and_reserve_their_estimate(self):
        home = tempfile.mkdtemp()
        self.assertIsNone(self.gate("pytest test/test_a.py", home=home))
        self.assertEqual([(e["id"][:2], e["state"]) for e in self.state(home)["jobs"]], [("l-", "reserved")])

    def test_servers_follow_the_server_rule(self):
        for cmd in ["next dev", "pnpm dev", "docker run alpine", "docker compose up -d", "colima start", "next start",
                    "uvicorn app.server:app", "uv run uvicorn app.server:app --port 8128", "nohup uvicorn x:app > log 2>&1 &"]:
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
        data = self.gate("next dev -p 3010", home=home, session_id="s1", tool_input={"run_in_background": True})
        job, rest = self.split(data)
        self.assertEqual(rest, "next dev -p 3010")
        self.assertTrue(data["updatedInput"]["run_in_background"])
        [entry] = self.state(home)["jobs"]
        self.assertEqual((entry["id"], entry["state"], entry["server"], entry["kind"], entry["peak"], entry["session"]),
                         (job, "reserved", True, "next", 2900, "s1"))
        self.assertIn("lease", data["additionalContext"])

    def test_a_denied_server_takes_no_lease(self):
        home = tempfile.mkdtemp()
        self.assertEqual(self.gate("next dev", home=home, pressure=4)["permissionDecision"], "deny")
        self.assertEqual(self.state(home)["jobs"], [])

    def test_a_resent_server_command_keeps_one_wait_line(self):
        home = tempfile.mkdtemp()
        job, _ = self.split(self.gate("next dev", home=home, session_id="s1"))
        data = self.gate(f"{QUEUE} wait {job} || exit 125\nnext dev", home=home, session_id="s1")
        _, rest = self.split(data)
        self.assertEqual(rest, "next dev")
        self.assertEqual(len(self.state(home)["jobs"]), 1)

    def test_serve_take_the_lease_of_what_they_start(self):
        base = tempfile.mkdtemp()
        for folder in ("frontend", "backend", "scripts"):
            os.makedirs(os.path.join(base, folder))
        for cmd, cwd, kind in [("./scripts/serve.sh app1", "frontend", "next"),
                               ("scripts/serve.sh app1", "backend", "uvicorn"),
                               ("cd frontend && ./scripts/serve.sh app1", "", "next"),
                               ("./scripts/serve.sh app1", "", "serve")]:
            with self.subTest(cmd=cmd):
                home = tempfile.mkdtemp()
                self.gate(cmd, home=home, cwd=os.path.join(base, cwd))
                self.assertEqual([e["kind"] for e in self.state(home)["jobs"]], [kind])
        for cmd in ["uvicorn --help", "bash scripts/other.sh start"]:
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.gate(cmd))

    def test_background_and_unparsable_commands_keep_the_old_deny_rules(self):
        for cmd in ["pytest &", "pytest > log 2>&1 &", "pytest & wait", "pnpm build & wait", "pnpm build & sleep 1",
                    "pytest 'unclosed", "pytest &|", "pytest &!", "pytest & >/dev/null", "pytest >log & >/dev/null; echo x",
                    "pytest &\necho x", "pytest & 2>/dev/null", "pytest&", "(pytest &)", "pytest & # bg",
                    "bash -c 'pytest &'", 'sh -c "pytest >/dev/null 2>&1 &"', "zsh -c 'pytest &|'",
                    'bash -lc "cd x && pytest &"', "nohup sh -c 'pytest & wait'",
                    "timeout 60 bash -c \"sh -c 'pytest &'\"", "bash -c \"pytest 'unclosed\""]:
            with self.subTest(cmd=cmd):
                home = tempfile.mkdtemp()
                self.assertIsNone(self.gate(cmd, home=home, pressure=4))
                data = self.gate(cmd, home=home, free=10)
                self.assertIn("only 10% of memory is free", data["permissionDecisionReason"])
                data = self.gate(cmd, home=home, ps=[PYTEST, NEXT_BUILD])
                self.assertIn("2 heavy jobs already run", data["permissionDecisionReason"])
                self.assertFalse(os.path.exists(os.path.join(home, "state.json")))

    def test_redirects_are_not_background(self):
        for cmd in ["pytest > log 2>&1", "pytest &> log", "pytest >&2", "pytest &>> log", "pytest |& tee log",
                    "true && pytest", "echo 'a & b'; pytest", 'echo "x & y" && pytest', "pytest # a & b", "pytest 2<&0",
                    "echo a\\& && pytest", "bash -c 'pytest && echo ok'", "sh -c 'pytest 2>&1 | tail -3'"]:
            with self.subTest(cmd=cmd):
                self.assertIn("updatedInput", self.gate(cmd))

    def test_docker_build_and_databuild_are_queued_with_their_rules(self):
        home = tempfile.mkdtemp()
        self.gate("docker build .", home=home)
        self.gate("data_build -c c.json x.csv", home=home)
        jobs = self.state(home)["jobs"]
        self.assertEqual([(e["excl"], e["peak"]) for e in jobs][0], ("docker", 500))
        self.assertEqual(jobs[1]["excl"], "all")

    def test_too_large_job_is_wrapped_and_the_note_says_it_fails(self):
        home = tempfile.mkdtemp()
        with open(os.path.join(home, "history.jsonl"), "w") as handle:
            handle.write(json.dumps({"sig": "pytest||suite||", "peak": 12400, "dur": 5, "cpu": 1}) + "\n")
        data = self.gate("pytest", home=home, cwd="/")
        job, _ = self.split(data)
        self.assertIn("Too large", data["additionalContext"])
        self.assertEqual(self.state(home)["jobs"][0]["state"], "parked")

    def test_job_that_ran_once_near_the_limit_is_not_too_large(self):
        home = tempfile.mkdtemp()
        with open(os.path.join(home, "history.jsonl"), "w") as handle:
            handle.write(json.dumps({"sig": "pytest||suite||", "peak": 11200, "dur": 5, "cpu": 1, "rc": 0}) + "\n")
        self.assertNotIn("Too large", self.gate("pytest", home=home, cwd="/")["additionalContext"])

    def test_unexpected_input_falls_back_to_the_old_rules(self):
        for cmd in ["pytest a\u0000b", "pytest \ud800"]:
            with self.subTest(cmd=repr(cmd)):
                payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}, "session_id": "s\ud800"})
                for free, want in ((10, "only 10% of memory is free"), (64, None)):
                    env = dict(os.environ, HEAVY_GATE_FREE_PCT=str(free), **queue_env(tempfile.mkdtemp()))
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
        self.gate("pytest test/tools", home=home)
        self.gate("pytest", home=home)
        self.gate("pytest -q test/b test/a", home=home)
        sigs = [e["sig"] for e in self.state(home)["jobs"]]
        self.assertEqual([s.rsplit("|", 1)[1] for s in sigs], ["test/tools", "", "test/a test/b"])

    def test_admitted_main_session_call_is_marked_foreground(self):
        home = tempfile.mkdtemp()
        self.gate("pytest", home=home)
        self.gate("pytest -q", home=home, tool_input={"run_in_background": True})
        self.assertEqual([e["fg"] for e in self.state(home)["jobs"]], [True, False])

    def test_state_keeps_no_secret_argument(self):
        home = tempfile.mkdtemp()
        self.gate("pytest --password hunter2x tests/", home=home)
        self.gate("pytest --db-url=postgres://u:pw@h/db", home=home)
        self.gate("pytest postgres://u:pw@h/db", home=home)
        with open(os.path.join(home, "state.json")) as handle:
            text = handle.read()
        for secret in ("hunter2x", "pw@"):
            self.assertNotIn(secret, text)
        sigs = [e["sig"] for e in self.state(home)["jobs"]]
        self.assertIn("tests/", sigs[0])

    def test_state_keeps_no_env_value(self):
        home = tempfile.mkdtemp()
        self.gate("PGPASSWORD=FAKE-SECRET-123 DATABASE_URL=postgres://u:FAKE-PW@h/db pytest", home=home)
        with open(os.path.join(home, "state.json")) as handle:
            self.assertNotIn("FAKE-", handle.read())

    def test_queue_error_falls_back_to_the_old_rules(self):
        home = tempfile.mkdtemp()
        out = run("pytest", free=10, ps=[NODE_IDLE], home=home, extra_env={"HEAVY_QUEUE_PS_FILE": "/nonexistent"})
        data = json.loads(out.stdout)["hookSpecificOutput"]
        self.assertIn("only 10% of memory is free", data["permissionDecisionReason"])

    def test_broken_or_wrong_typed_state_file_is_moved_aside_and_the_old_deny_applies(self):
        for text in ["{broken", json.dumps({"next": 1, "jobs": [], "urgent": {"x": "oops"}}),
                     json.dumps({"next": 1, "jobs": [{"id": "q-1"}], "urgent": {}})]:
            with self.subTest(text=text):
                home = tempfile.mkdtemp()
                with open(os.path.join(home, "state.json"), "w") as handle:
                    handle.write(text)
                out = run("pytest", free=10, ps=[NODE_IDLE], home=home)
                self.assertEqual((out.returncode, out.stderr), (0, ""))
                self.assertIn("only 10% of memory is free",
                              json.loads(out.stdout)["hookSpecificOutput"]["permissionDecisionReason"])
                self.assertTrue(any(n.startswith("state.json.broken") for n in os.listdir(home)))
                self.assertIsNone(self.gate("pytest", home=home, ps=[NODE_IDLE], legacy=True))

    def test_comment_heredoc_cd_chain_and_exit_code_run_unchanged_in_the_calling_shell(self):
        tmp = os.path.realpath(tempfile.mkdtemp())
        bin_dir = os.path.join(tmp, "bin")
        os.makedirs(bin_dir)
        os.makedirs(os.path.join(tmp, "sub dir"))
        fake = os.path.join(bin_dir, "pytest")
        with open(fake, "w") as handle:
            handle.write('#!/bin/sh\necho "pytest in $(basename "$PWD"): $*"\nexit 7\n')
        os.chmod(fake, 0o755)
        env = dict(os.environ, PATH=bin_dir + ":" + os.environ["PATH"], HEAVY_QUEUE_POLL="0.1", CLAUDE_CODE_SESSION_ID="s1",
                   **queue_env(tmp))
        cases = [
            ("cd 'sub dir' && pytest -q # a comment with } and 'quote", "pytest in sub dir: -q\n", "sub dir", 7),
            ("cat <<'EOF' > note.txt\nhello $HOME `x` }\nEOF\npytest 'a b' \"c\"",
             "pytest in " + os.path.basename(tmp) + ": a b c\n", "", 7),
            ("pytest *.zzq-none; cd 'sub dir'", "pytest in " + os.path.basename(tmp) + ": *.zzq-none\n", "sub dir", 0),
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


ENSURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "colima_ondemand.py")
ENSURE_LINE = f"{ENSURE} ensure || exit 125"


class ColimaOnDemand(unittest.TestCase):
    gate, state = QueueGate.gate, QueueGate.state

    def command_of(self, data):
        self.assertIsNotNone(data)
        self.assertNotIn("permissionDecision", data)
        return data["updatedInput"]["command"]

    def test_ensure_script_is_beside_the_gate_and_runs(self):
        self.assertTrue(os.access(ENSURE, os.X_OK))

    def test_light_command_that_names_postgres_gets_the_ensure_line(self):
        for cmd in ["psql -h 127.0.0.1 -p 55432 -U app", "TEST_POSTGRES_URL=postgresql://u@127.0.0.1:55432/t python3 x.py",
                    "cd backend && export TEST_POSTGRES_URL=x && uv run python -c 1"]:
            with self.subTest(cmd=cmd):
                data = self.gate(cmd, home=tempfile.mkdtemp(), session_id="s1")
                self.assertEqual(self.command_of(data), f"{ENSURE_LINE}\n{cmd}")
                self.assertIn("colima_ondemand.py ensure", data["additionalContext"])

    def test_named_test_file_with_postgres_gets_the_ensure_line(self):
        cmd = "TEST_POSTGRES_URL=x pytest test/test_a.py"
        data = self.gate(cmd, home=tempfile.mkdtemp(), session_id="s1")
        self.assertEqual(self.command_of(data), f"{ENSURE_LINE}\n{cmd}")

    def test_queued_postgres_suite_gets_the_ensure_line_after_the_wait_line(self):
        home = tempfile.mkdtemp()
        cmd = "cd backend && uv run pytest -m postgres"
        lines = self.command_of(self.gate(cmd, home=home, session_id="s1")).split("\n")
        self.assertTrue(WAIT_LINE.match(lines[0]), lines[0])
        self.assertEqual(lines[1:], [ENSURE_LINE, cmd])

    def test_resent_call_keeps_one_ensure_line_and_its_queue_place(self):
        home = full_home()
        cmd = "pytest -m 'postgres and not slow'"
        wrapped = self.command_of(self.gate(cmd, home=home, session_id="s1"))
        jobs = len(self.state(home)["jobs"])
        resent = self.gate(wrapped, home=home, session_id="s1")
        self.assertEqual(resent["updatedInput"], {"command": wrapped, "run_in_background": True})
        self.assertEqual(len(self.state(home)["jobs"]), jobs)
        self.assertEqual(wrapped.count("colima_ondemand.py"), 1)

    def test_resent_light_call_passes_unchanged(self):
        cmd = f"{ENSURE_LINE}\npsql -p 55432"
        self.assertIsNone(self.gate(cmd, home=tempfile.mkdtemp(), session_id="s1", tool_input={"timeout": 600000}))

    def test_commands_without_postgres_use_stay_unchanged(self):
        for cmd in ["lsof -nP -iTCP:55432 -sTCP:LISTEN", "grep 55432 notes.md", "ls", "echo TEST_POSTGRES_URL",
                    "pytest -m 'not postgres' test/test_a.py", "sh -c 'lsof -nP -iTCP:55432'"]:
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.gate(cmd, home=tempfile.mkdtemp(), session_id="s1"))

    def test_not_postgres_suite_gets_no_ensure_line(self):
        data = self.gate('pytest -m "not postgres"', home=tempfile.mkdtemp(), session_id="s1")
        self.assertNotIn("colima_ondemand", self.command_of(data))

    def test_deny_stays_a_deny(self):
        data = self.gate("TEST_POSTGRES_URL=x npx jest", home=tempfile.mkdtemp(), session_id="s1")
        self.assertEqual(data["permissionDecision"], "deny")
        self.assertNotIn("updatedInput", data)

    def test_forged_ensure_path_is_not_trusted(self):
        forged = "/tmp/colima_ondemand.py ensure || exit 125\npsql -p 55432"
        data = self.gate(forged, home=tempfile.mkdtemp(), session_id="s1")
        self.assertEqual(self.command_of(data), f"{ENSURE_LINE}\n{forged}")


class GateRound1(unittest.TestCase):
    gate, state = QueueGate.gate, QueueGate.state
    command_of = ColimaOnDemand.command_of

    def test_b4_other_postgres_forms_get_the_ensure_line(self):
        for cmd in ["uv run pytest -mpostgres test/drawings", 'PYTEST_ADDOPTS="-m postgres" uv run pytest test/drawings',
                    'uv run pytest --override-ini="addopts=-m postgres" test/drawings',
                    "docker exec test-pg psql -U app -c 'select 1'"]:
            with self.subTest(cmd=cmd):
                data = self.gate(cmd, home=tempfile.mkdtemp(), session_id="s1")
                self.assertIn(ENSURE_LINE, self.command_of(data).split("\n"))

    def test_b7_bare_numbers_get_no_ensure_line(self):
        for cmd in ["kill 55432", "gh run view 55432"]:
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.gate(cmd, home=tempfile.mkdtemp(), session_id="s1"))

    def test_m2_foreground_call_gets_room_for_a_start(self):
        data = self.gate("psql -h 127.0.0.1 -p 55432", home=tempfile.mkdtemp(), session_id="s1",
                         tool_input={"timeout": 120000})
        self.assertEqual(data["updatedInput"]["timeout"], 600000)
        data = self.gate("psql -h 127.0.0.1 -p 55432", home=tempfile.mkdtemp(), session_id="s1",
                         tool_input={"run_in_background": True})
        self.assertNotIn("timeout", data["updatedInput"])

    def test_b9_wait_line_of_a_pruned_job_is_dropped(self):
        home = tempfile.mkdtemp()
        stale = f"{QUEUE} wait q-999 || exit 125\n{ENSURE_LINE}\npytest -m postgres"
        lines = self.command_of(self.gate(stale, home=home, session_id="s1")).split("\n")
        self.assertEqual(len([l for l in lines if WAIT_LINE.match(l)]), 1)
        self.assertNotIn("q-999", lines[0])
        self.assertEqual(lines[1:], [ENSURE_LINE, "pytest -m postgres"])


if __name__ == "__main__":
    unittest.main()
