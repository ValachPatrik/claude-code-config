import json
import os
import subprocess
import sys
import unittest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "root_checkout_guard.py")
ROOT = "/home/user/repo"
TREE = ROOT + "/.worktrees/task"
OTHER = "/home/user/other"
OTHER_TREE = OTHER + "/.worktrees/x"


def run(command, cwd, tool="Bash"):
    payload = {"tool_name": tool, "tool_input": {"command": command}, "cwd": cwd}
    out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True,
                         env={**os.environ, "ROOT_CHECKOUT_GUARD_ROOTS": ROOT + ":" + OTHER})
    return out.stdout


class RootCheckoutGuard(unittest.TestCase):
    def denied(self, command, cwd):
        out = run(command, cwd)
        return '"deny"' in out, out

    def test_serve_from_root_backend_is_denied(self):
        deny, out = self.denied("./scripts/serve.sh app1", ROOT + "/backend")
        self.assertTrue(deny)
        self.assertIn("worktree", out)

    def test_serve_from_root_frontend_is_denied(self):
        self.assertTrue(self.denied("scripts/serve.sh app1", ROOT + "/frontend")[0])

    def test_bare_serve_is_denied(self):
        self.assertTrue(self.denied("serve.sh app1", ROOT + "/backend/scripts")[0])

    def test_uvicorn_from_root_is_denied(self):
        self.assertTrue(self.denied("uvicorn app.server:app --port 8000", ROOT + "/backend")[0])

    def test_python_dash_m_uvicorn_from_root_is_denied(self):
        self.assertTrue(self.denied(".venv/bin/python -m uvicorn app.server:app", ROOT + "/backend")[0])

    def test_leading_cd_into_root_is_denied(self):
        self.assertTrue(self.denied(f"cd {ROOT}/backend && ./scripts/serve.sh app1", TREE)[0])

    def test_leading_cd_into_worktree_is_allowed(self):
        self.assertFalse(self.denied(f"cd {TREE}/backend && ./scripts/serve.sh app1", ROOT)[0])

    def test_relative_cd_into_worktree_is_allowed(self):
        self.assertFalse(self.denied("cd .worktrees/task/backend && uvicorn app.server:app", ROOT)[0])

    def test_worktree_cwd_is_allowed(self):
        self.assertFalse(self.denied("./scripts/serve.sh app1", TREE + "/backend")[0])

    def test_env_with_worktree_pythonpath_is_allowed(self):
        cmd = f"PYTHONPATH={TREE}/backend python -m uvicorn app.server:app --port 8000"
        self.assertFalse(self.denied(cmd, ROOT + "/backend")[0])

    def test_absolute_script_in_worktree_is_allowed(self):
        self.assertFalse(self.denied(f"{TREE}/backend/scripts/serve.sh app1", ROOT)[0])

    def test_grep_for_the_script_is_allowed(self):
        self.assertFalse(self.denied("grep serve.sh docs/README.md", ROOT)[0])

    def test_echo_of_uvicorn_is_allowed(self):
        self.assertFalse(self.denied("echo uvicorn", ROOT)[0])

    def test_uvicorn_help_is_allowed(self):
        self.assertFalse(self.denied("uvicorn --help", ROOT + "/backend")[0])

    def test_other_directory_is_allowed(self):
        self.assertFalse(self.denied("uvicorn app:app", "/home/user/unrelated")[0])

    def test_sibling_prefix_directory_is_allowed(self):
        self.assertFalse(self.denied("uvicorn app:app", ROOT + "-copy/backend")[0])

    def test_i4_wrappers_from_root_are_denied(self):
        for cmd in ("nohup uvicorn app.main:app",
                    "nohup ./scripts/serve.sh app1 > log 2>&1 &",
                    "bash scripts/serve.sh app1",
                    "sh ./scripts/serve.sh app1",
                    "uv run uvicorn app.main:app",
                    "env uvicorn app.main:app",
                    "env -u X FOO=1 uvicorn app.main:app",
                    "exec uvicorn app.main:app",
                    "time uvicorn app.main:app",
                    "nohup env PORT=1 uv run --no-sync uvicorn app.main:app",
                    "nohup python -m uvicorn app.main:app",
                    "uv run python -m uvicorn app.main:app",
                    "bash -c './scripts/serve.sh app1'",
                    "echo hi & uvicorn app.main:app"):
            self.assertTrue(self.denied(cmd, ROOT + "/backend")[0], cmd)

    def test_more_wrappers_from_root_are_denied(self):
        for cmd in ("setsid uvicorn app.main:app",
                    "setsid -f ./scripts/serve.sh app1",
                    "timeout 30 uvicorn app.main:app",
                    "timeout -s KILL 30 uvicorn app.main:app",
                    "timeout --signal=KILL -k 5 30 uvicorn app.main:app",
                    "timeout 1h ./scripts/serve.sh app1",
                    "sudo uvicorn app.main:app",
                    "sudo -E uvicorn app.main:app",
                    "sudo -u root -E uvicorn app.main:app",
                    "command uvicorn app.main:app",
                    "command -p uvicorn app.main:app",
                    "nohup setsid timeout 30 uvicorn app.main:app",
                    "sudo -E env PORT=1 nohup uv run uvicorn app.main:app",
                    "timeout -s KILL 30 nohup python -m uvicorn app.main:app",
                    "setsid bash -c './scripts/serve.sh app1'"):
            self.assertTrue(self.denied(cmd, ROOT + "/backend")[0], cmd)

    def test_more_wrappers_in_worktree_are_allowed(self):
        for cmd in ("setsid uvicorn app.main:app", "timeout -s KILL 30 uvicorn app.main:app",
                    "sudo -E uvicorn app.main:app", "command uvicorn app.main:app"):
            self.assertFalse(self.denied(cmd, TREE + "/backend")[0], cmd)

    def test_wrapper_without_server_is_allowed(self):
        for cmd in ("timeout 30 ls", "sudo -E ls", "command -v uvicorn", "setsid sleep 1"):
            self.assertFalse(self.denied(cmd, ROOT + "/backend")[0], cmd)

    def test_pythonpath_dotdot_out_of_worktree_is_denied(self):
        cmd = f"PYTHONPATH={TREE}/../../backend uvicorn app.server:app"
        self.assertTrue(self.denied(cmd, ROOT + "/backend")[0])

    def test_relative_pythonpath_resolves_against_cwd(self):
        self.assertFalse(self.denied("PYTHONPATH=../.worktrees/task/backend uvicorn app.server:app",
                                     ROOT + "/backend")[0])
        self.assertTrue(self.denied("PYTHONPATH=../.worktrees/task/../../backend uvicorn app.server:app",
                                    ROOT + "/backend")[0])

    def test_pythonpath_dotdot_inside_worktree_is_allowed(self):
        cmd = f"PYTHONPATH={TREE}/frontend/../backend uvicorn app.server:app"
        self.assertFalse(self.denied(cmd, ROOT + "/backend")[0])

    def test_wrappers_in_worktree_are_allowed(self):
        self.assertFalse(self.denied("nohup ./scripts/serve.sh app1 > log 2>&1 &", TREE + "/backend")[0])
        self.assertFalse(self.denied("uv run uvicorn app.main:app", TREE + "/backend")[0])

    def test_m3_root_first_in_pythonpath_is_denied(self):
        cmd = f"PYTHONPATH={ROOT}/backend:{TREE}/backend uvicorn app.server:app"
        self.assertTrue(self.denied(cmd, ROOT + "/backend")[0])

    def test_m4_dash_m_elsewhere_is_allowed(self):
        self.assertFalse(self.denied("pip show uvicorn -m", ROOT + "/backend")[0])
        self.assertFalse(self.denied("uv pip install -m uvicorn", ROOT + "/backend")[0])

    def test_m4_python_dash_c_uvicorn_run_is_denied(self):
        cmd = "python -c 'import uvicorn; uvicorn.run(\"app.server:app\")'"
        self.assertTrue(self.denied(cmd, ROOT + "/backend")[0])

    def test_other_root_is_denied_with_its_own_names(self):
        deny, out = self.denied("./scripts/serve.sh app1", OTHER)
        self.assertTrue(deny)
        self.assertIn(OTHER + "/.worktrees/", out)
        self.assertNotIn("repo root", out)

    def test_other_backend_is_denied(self):
        self.assertTrue(self.denied("uvicorn app.server:app", OTHER + "/backend")[0])

    def test_other_worktree_is_allowed(self):
        self.assertFalse(self.denied("uvicorn app.server:app", OTHER_TREE + "/backend")[0])

    def test_other_worktree_pythonpath_is_allowed(self):
        cmd = f"PYTHONPATH={OTHER_TREE}/backend uvicorn app.server:app"
        self.assertFalse(self.denied(cmd, OTHER + "/backend")[0])

    def test_other_prefix_directory_is_allowed(self):
        self.assertFalse(self.denied("uvicorn app:app", OTHER + "-other/backend")[0])

    def test_non_bash_tool_is_ignored(self):
        self.assertEqual(run("uvicorn app:app", ROOT, tool="Edit"), "")

    def test_bad_stdin_is_ignored(self):
        out = subprocess.run([sys.executable, HOOK], input="nope", capture_output=True, text=True)
        self.assertEqual((out.returncode, out.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main()
