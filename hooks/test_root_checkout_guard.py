import json
import os
import subprocess
import sys
import tempfile
import unittest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "root_checkout_guard.py")
ROOT = "/home/user/repo"
TREE = ROOT + "/.worktrees/task"
OTHER = "/home/user/other"
OTHER_TREE = OTHER + "/.worktrees/x"


CONFIG = tempfile.mkdtemp() + "/config.json"
with open(CONFIG, "w") as handle:
    json.dump({"root_checkout_guard": {"server_commands": ["serve.sh", "devserver"], "server_modules": ["devserver"]}},
              handle)


def run(command, cwd, tool="Bash", config=CONFIG):
    payload = {"tool_name": tool, "tool_input": {"command": command}, "cwd": cwd}
    out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True,
                         env={**os.environ, "ROOT_CHECKOUT_GUARD_ROOTS": ROOT + ":" + OTHER,
                              "CLAUDE_HOOKS_CONFIG": config})
    return out.stdout


class ConfigDrivesTheGuard(unittest.TestCase):
    def test_default_list_gates_a_default_server(self):
        none = CONFIG + ".missing"
        for cmd in ("gunicorn app.main:app", "python -m hypercorn app.main:app", "vite --port 4021"):
            self.assertIn('"deny"', run(cmd, ROOT + "/app", config=none), cmd)

    def test_configured_list_replaces_the_default(self):
        self.assertEqual(run("gunicorn app.main:app", ROOT + "/app"), "")
        self.assertIn('"deny"', run("devserver app.main:app", ROOT + "/app"))
        self.assertEqual(run("python -m uvicorn app.main:app", ROOT + "/app"), "")


class RootCheckoutGuard(unittest.TestCase):
    def denied(self, command, cwd):
        out = run(command, cwd)
        return '"deny"' in out, out

    def test_serve_from_root_app_is_denied(self):
        deny, out = self.denied("./scripts/serve.sh app1", ROOT + "/app")
        self.assertTrue(deny)
        self.assertIn("worktree", out)

    def test_serve_from_root_web_is_denied(self):
        self.assertTrue(self.denied("scripts/serve.sh app1", ROOT + "/web")[0])

    def test_bare_serve_is_denied(self):
        self.assertTrue(self.denied("serve.sh app1", ROOT + "/app/scripts")[0])

    def test_devserver_from_root_is_denied(self):
        self.assertTrue(self.denied("devserver app.server:app --port 8000", ROOT + "/app")[0])

    def test_python_dash_m_devserver_from_root_is_denied(self):
        self.assertTrue(self.denied(".venv/bin/python -m devserver app.server:app", ROOT + "/app")[0])

    def test_leading_cd_into_root_is_denied(self):
        self.assertTrue(self.denied(f"cd {ROOT}/app && ./scripts/serve.sh app1", TREE)[0])

    def test_leading_cd_into_worktree_is_allowed(self):
        self.assertFalse(self.denied(f"cd {TREE}/app && ./scripts/serve.sh app1", ROOT)[0])

    def test_relative_cd_into_worktree_is_allowed(self):
        self.assertFalse(self.denied("cd .worktrees/task/app && devserver app.server:app", ROOT)[0])

    def test_worktree_cwd_is_allowed(self):
        self.assertFalse(self.denied("./scripts/serve.sh app1", TREE + "/app")[0])

    def test_env_with_worktree_pythonpath_is_allowed(self):
        cmd = f"PYTHONPATH={TREE}/app python -m devserver app.server:app --port 8000"
        self.assertFalse(self.denied(cmd, ROOT + "/app")[0])

    def test_absolute_script_in_worktree_is_allowed(self):
        self.assertFalse(self.denied(f"{TREE}/app/scripts/serve.sh app1", ROOT)[0])

    def test_grep_for_the_script_is_allowed(self):
        self.assertFalse(self.denied("grep serve.sh docs/README.md", ROOT)[0])

    def test_echo_of_devserver_is_allowed(self):
        self.assertFalse(self.denied("echo devserver", ROOT)[0])

    def test_devserver_help_is_allowed(self):
        self.assertFalse(self.denied("devserver --help", ROOT + "/app")[0])

    def test_other_directory_is_allowed(self):
        self.assertFalse(self.denied("devserver app:app", "/home/user/unrelated")[0])

    def test_sibling_prefix_directory_is_allowed(self):
        self.assertFalse(self.denied("devserver app:app", ROOT + "-copy/app")[0])

    def test_i4_wrappers_from_root_are_denied(self):
        for cmd in ("nohup devserver app.main:app",
                    "nohup ./scripts/serve.sh app1 > log 2>&1 &",
                    "bash scripts/serve.sh app1",
                    "sh ./scripts/serve.sh app1",
                    "uv run devserver app.main:app",
                    "env devserver app.main:app",
                    "env -u X FOO=1 devserver app.main:app",
                    "exec devserver app.main:app",
                    "time devserver app.main:app",
                    "nohup env PORT=1 uv run --no-sync devserver app.main:app",
                    "nohup python -m devserver app.main:app",
                    "uv run python -m devserver app.main:app",
                    "bash -c './scripts/serve.sh app1'",
                    "echo hi & devserver app.main:app"):
            self.assertTrue(self.denied(cmd, ROOT + "/app")[0], cmd)

    def test_more_wrappers_from_root_are_denied(self):
        for cmd in ("setsid devserver app.main:app",
                    "setsid -f ./scripts/serve.sh app1",
                    "timeout 30 devserver app.main:app",
                    "timeout -s KILL 30 devserver app.main:app",
                    "timeout --signal=KILL -k 5 30 devserver app.main:app",
                    "timeout 1h ./scripts/serve.sh app1",
                    "sudo devserver app.main:app",
                    "sudo -E devserver app.main:app",
                    "sudo -u root -E devserver app.main:app",
                    "command devserver app.main:app",
                    "command -p devserver app.main:app",
                    "nohup setsid timeout 30 devserver app.main:app",
                    "sudo -E env PORT=1 nohup uv run devserver app.main:app",
                    "timeout -s KILL 30 nohup python -m devserver app.main:app",
                    "setsid bash -c './scripts/serve.sh app1'"):
            self.assertTrue(self.denied(cmd, ROOT + "/app")[0], cmd)

    def test_more_wrappers_in_worktree_are_allowed(self):
        for cmd in ("setsid devserver app.main:app", "timeout -s KILL 30 devserver app.main:app",
                    "sudo -E devserver app.main:app", "command devserver app.main:app"):
            self.assertFalse(self.denied(cmd, TREE + "/app")[0], cmd)

    def test_wrapper_without_server_is_allowed(self):
        for cmd in ("timeout 30 ls", "sudo -E ls", "command -v devserver", "setsid sleep 1"):
            self.assertFalse(self.denied(cmd, ROOT + "/app")[0], cmd)

    def test_pythonpath_dotdot_out_of_worktree_is_denied(self):
        cmd = f"PYTHONPATH={TREE}/../../app devserver app.server:app"
        self.assertTrue(self.denied(cmd, ROOT + "/app")[0])

    def test_relative_pythonpath_resolves_against_cwd(self):
        self.assertFalse(self.denied("PYTHONPATH=../.worktrees/task/app devserver app.server:app",
                                     ROOT + "/app")[0])
        self.assertTrue(self.denied("PYTHONPATH=../.worktrees/task/../../app devserver app.server:app",
                                    ROOT + "/app")[0])

    def test_pythonpath_dotdot_inside_worktree_is_allowed(self):
        cmd = f"PYTHONPATH={TREE}/web/../app devserver app.server:app"
        self.assertFalse(self.denied(cmd, ROOT + "/app")[0])

    def test_wrappers_in_worktree_are_allowed(self):
        self.assertFalse(self.denied("nohup ./scripts/serve.sh app1 > log 2>&1 &", TREE + "/app")[0])
        self.assertFalse(self.denied("uv run devserver app.main:app", TREE + "/app")[0])

    def test_m3_root_first_in_pythonpath_is_denied(self):
        cmd = f"PYTHONPATH={ROOT}/app:{TREE}/app devserver app.server:app"
        self.assertTrue(self.denied(cmd, ROOT + "/app")[0])

    def test_m4_dash_m_elsewhere_is_allowed(self):
        self.assertFalse(self.denied("pip show devserver -m", ROOT + "/app")[0])
        self.assertFalse(self.denied("uv pip install -m devserver", ROOT + "/app")[0])

    def test_m4_python_dash_c_devserver_run_is_denied(self):
        cmd = "python -c 'import devserver; devserver.run(\"app.server:app\")'"
        self.assertTrue(self.denied(cmd, ROOT + "/app")[0])

    def test_other_root_is_denied_with_its_own_names(self):
        deny, out = self.denied("./scripts/serve.sh app1", OTHER)
        self.assertTrue(deny)
        self.assertIn(OTHER + "/.worktrees/", out)
        self.assertNotIn(ROOT + "/", out)

    def test_other_app_is_denied(self):
        self.assertTrue(self.denied("devserver app.server:app", OTHER + "/app")[0])

    def test_other_worktree_is_allowed(self):
        self.assertFalse(self.denied("devserver app.server:app", OTHER_TREE + "/app")[0])

    def test_other_worktree_pythonpath_is_allowed(self):
        cmd = f"PYTHONPATH={OTHER_TREE}/app devserver app.server:app"
        self.assertFalse(self.denied(cmd, OTHER + "/app")[0])

    def test_other_prefix_directory_is_allowed(self):
        self.assertFalse(self.denied("devserver app:app", OTHER + "-other/app")[0])

    def test_non_bash_tool_is_ignored(self):
        self.assertEqual(run("devserver app:app", ROOT, tool="Edit"), "")

    def test_bad_stdin_is_ignored(self):
        out = subprocess.run([sys.executable, HOOK], input="nope", capture_output=True, text=True)
        self.assertEqual((out.returncode, out.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main()
