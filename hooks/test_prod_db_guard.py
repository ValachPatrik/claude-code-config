import json
import os
import subprocess
import sys
import tempfile
import unittest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "prod_db_guard.py")
PROD = "DB_URL=db+driver://u:p@prod-db.example.net:4406/alpha\n"
STAGING = "DB_URL=db+driver://u:p@staging-db.example.net:4406/beta\n"


CONFIG = tempfile.mkdtemp() + "/config.json"
with open(CONFIG, "w") as handle:
    json.dump({"prod_db_guard": {"env_subdirs": ["appdir"]}}, handle)


def run(command, cwd, config=CONFIG):
    payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd}
    env = {**os.environ, "PROD_DB_GUARD_CLI": "app", "PROD_DB_GUARD_HOST": "prod-db", "CLAUDE_HOOKS_CONFIG": config}
    out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True, env=env)
    return out.stdout


class ProdDbGuard(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        appdir = os.path.join(self.root, "appdir")
        os.makedirs(appdir)
        with open(os.path.join(appdir, ".env.alpha"), "w") as f:
            f.write(PROD)
        with open(os.path.join(appdir, ".env.beta"), "w") as f:
            f.write(STAGING)
        self.appdir = appdir

    def tearDown(self):
        self.tmp.cleanup()

    def denied(self, command, cwd=None):
        out = run(command, cwd or self.root)
        return '"deny"' in out, out

    def test_env_subdirs_come_from_the_config(self):
        self.assertTrue(self.denied('app report alpha', self.root)[0])
        self.assertEqual(run('app report alpha', self.root, config=CONFIG + ".missing"), "")

    def test_report_on_a_production_env_file_is_denied(self):
        deny, out = self.denied('app report alpha "move it"', self.appdir)
        self.assertTrue(deny)
        self.assertIn("prod-db", out)
        self.assertNotIn("u:p@", out)

    def test_tool_run_with_profile_flag_after_cd_is_denied(self):
        deny, _ = self.denied(f"cd {self.appdir} && PYTHONPATH=$PWD .venv/bin/app migrate --profile alpha --arg x=1")
        self.assertTrue(deny)

    def test_profile_flag_with_equals_is_denied(self):
        deny, _ = self.denied("app migrate --profile=alpha", self.appdir)
        self.assertTrue(deny)

    def test_env_file_found_from_the_repo_root(self):
        deny, _ = self.denied("app report alpha", self.root)
        self.assertTrue(deny)

    def test_production_flag_is_allowed(self):
        deny, _ = self.denied("app --production import --profile alpha", self.appdir)
        self.assertFalse(deny)

    def test_staging_env_file_is_allowed(self):
        deny, _ = self.denied('app report beta "buffer"', self.appdir)
        self.assertFalse(deny)

    def test_missing_env_file_is_allowed(self):
        deny, _ = self.denied("app report gamma hi", self.appdir)
        self.assertFalse(deny)

    def test_a_command_that_only_names_the_cli_is_allowed(self):
        deny, _ = self.denied("grep -rn 'app report alpha' docs", self.appdir)
        self.assertFalse(deny)

    def test_no_host_set_is_allowed(self):
        payload = {"tool_name": "Bash", "tool_input": {"command": "app report alpha"}, "cwd": self.appdir}
        env = {k: v for k, v in os.environ.items() if not k.startswith("PROD_DB_GUARD_")}
        out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True, env=env)
        self.assertEqual(out.stdout, "")

    def test_production_host_in_another_key_is_denied(self):
        with open(os.path.join(self.appdir, ".env.alpha"), "w") as f:
            f.write("DB_URL=db://u:p@staging-db.x:4406/t\n"
                    "AUTH_API_KEY_DB_URL=db://u:p@prod-db.example.net/auth\n")
        deny, _ = self.denied("app report alpha", self.appdir)
        self.assertTrue(deny)


if __name__ == "__main__":
    unittest.main()
