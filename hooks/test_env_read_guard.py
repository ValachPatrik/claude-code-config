import json
import os
import shutil
import subprocess
import sys
import time
import unittest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "env_read_guard.py")

DENY = [
    'sed -nE "s/^(DB_URL=).*/\\1X/p" web/.env.app',
    "grep DB_URL app/.env.app",
    "cat app/.ENV",
    "cat .env",
    "cat app/.env.app",
    "cat deploy/app/prod.env",
    "less .env.local",
    "more .env",
    "head -n 3 .env",
    "tail -f app/.env.x",
    "rg TOKEN .env.prod",
    "ag KEY .env",
    "awk -F= '{print $2}' .env",
    "cut -d= -f2 .env",
    "sort .env",
    "uniq .env",
    "strings .env",
    "xxd .env",
    "od -c .env",
    "nl .env",
    "tac .env",
    "diff .env .env.example",
    "bat .env",
    "cat < .env",
    "cd app && cat .env.app",
    "ls && cat .env",
    "/bin/cat .env",
    "grep -o '^[A-Z_]*=.*' .env",
    "grep -o 'DB_URL=.*' .env",
    "python3 -c \"print(open('.env').read())\"",
    "python -c 'import sys; print(open(\".env.app\").read())'",
    "source .env; echo $DB_URL",
    ". .env && printf '%s' \"$FOO\"",
    "source .env.x; env",
    "set -a; . .env; set +a; printenv",
    "source .env; set",
    "env",
    "printenv",
    "set",
    "printenv DATABASE_PASSWORD",
    "echo $DB_PASSWORD",
    'echo "${API_SECRET}"',
    "echo $GITHUB_TOKEN",
    "printf '%s\\n' $SERVICE_API_KEY",
    "echo $DB_URL",
    "echo $DB_DSN",
    "echo $CLOUD_CONN_STR",
    "echo $DB_URL",
    "env | sort",
    "python3 -c \"from urllib.parse import urlparse; import re; u=urlparse(re.search(r'DB_URL=(.*)', open('.env').read()).group(1)); print(u.scheme, u.hostname, u.port, u.path)\"",
    "cd frontend && python3 - <<'EOF'\nimport urllib.parse as u\nfor line in open('.env.local'):\n    print(u.urlparse(line.split('=',1)[1]).path)\nEOF",
    "python3 - <<'EOF'\nfor f in ['.env.app']:\n    print(open(f).read())\nEOF",
    "grep -o '[A-Z_]*' .env",
    "grep -o -A2 '^[A-Z_]*=' .env",
    "grep -o '^APP=[a-z_]*' .worktrees/serve-b/web/.env.local",
    "grep -oE '^[A-Z_]*(=|:).*' .env",
    "grep -o '^[A-Z_]*=\\|=.*' .env",
    "grep -o -f pats.txt .env",
    "grep -o -e '^[A-Z_]*=' -e 'URL=.*' .env",
    "grep -o -E \"@[a-z0-9.-]+\" .env.app",
    "sed -i '' 's/a/b/w /dev/stdout' .env",
    "sed -i '' -n '/KEY/p' .env",
    "source .env; echo $! $DB_URL",
    "source .env; echo exit=$? $T",
    "source .env; echo ${DB_URL:+$DB_URL}",
    "echo ${DB_PASSWORD:-unset}",
    "echo ${DB_PASSWORD:+x}$DB_PASSWORD",
    "source .env; echo \\\\$!$DB_URL",
    "source .env; echo $DB_URL > /dev/stderr",
    "source .env; echo $! >&2 $DB_URL",
    "source .env; echo $! &> $S/o $DB_URL",
    "source .env; make 2>&1 & echo $DB_URL",
    "echo \"x>$DB_PASSWORD\"",
    "echo \\>$DB_PASSWORD",
    "echo hi > $DB_URL",
    "echo \\>&cat .env",
    "grep -o '^[A-Z_]*' .env",
    "grep -o \"^[A-Z_0-9]*\" web/.env.local",
    "sed -i '' 's/^\\([A-Z_]*\\)=\\(.*\\)/\\2=/' .env; grep -o '^[A-Za-z0-9_]*=' .env",
    "sed -i '' 's/=/_/; s/$/=/' .env",
    "sed -i '' 's/^KEY=/KEY=\\n/' .env",
    "sed -i '' 's/^KEY=/&/' .env",
    "sed -i_x 's/^KEY=.*/KEY=1/' .env; cat .env_x",
    "sed -in 's/^KEY=.*/KEY=1/' .env",
    "cat .env*",
    "source .env; echo ok > $FOO",
    "echo hi > $DB_URL # DB_URL=",
    "DB_URL=$DB_URL; echo x > $DB_URL",
    "echo ${A:->$DB_PASSWORD} # DB_PASSWORD=",
    "X=1; echo \"a\\\">$DB_PASSWORD b\"",
    "source .env; echo x >$[DB_URL]",
    "grep -o '^MI[A-Za-z0-9_]*' .env",
    "sed -i -E 's/^KEY=.*/KEY=1/' .env; cat .env-E",
    "sed -i -e 's/^KEY=.*/KEY=1/' .env",
    "FOO=a; source .env; echo x > $FOO",
    "AUTH_HOST=; . app/.env.x; echo hi >$AUTH_HOST",
    "FOO=a; set -a; . .env; set +a; printf x > $FOO",
    "grep -oi '^MI[A-Z_]*' .env",
    "grep -oiE '^AB*[A-Z_]*|^BA*[A-Z_]*' .env",
    "set -a; . .env; set +a; echo $! > $S/be.pid",
    "echo $DB_PASSWORD 2>/dev/null",
    "source .env; echo $T > $S/out.txt; cat $S/out.txt",
    "cat .envrc",
    "cat .envrc.local",
    "cat app.env.bak",
    "cat APP.ENV.BAK",
    "cat .env~",
    "cat app.env~",
    "cat secrets.env.json",
    "cat env",
    "head -n 3 ./env",
    "grep KEY config/env",
    "grep x ./env",
    "python3 -c \"print(open('.envrc').read())\"",
    "python3 - <<'EOF'\nprint(open('.env~').read())\nEOF",
]

ALLOW = [
    "set -a; . app/.env.app; set +a; cargo test -q",
    "set -a; source .env; set +a; app-cli ask app hi",
    "ls app/.env.app",
    "ls -la web/.env*",
    "test -f .env",
    "[ -f .env.local ]",
    "stat .env",
    "git diff .env.example",
    "git status",
    "git log -p -- .env",
    "grep -o '^[A-Z_]*=' app/.env.app",
    "grep -oE '^[A-Z_]*=' .env",
    "grep -q DB_URL .env",
    "grep -c . .env",
    "cat .env.example",
    "cat .env.sample",
    "cat .env.template",
    "cat app/.env.example",
    "cat environment.txt",
    "cat README.md",
    "grep -r foo .envrc_docs",
    "env FOO=1 pytest",
    "set +a",
    "echo hello",
    "echo $HOME",
    "echo $PATH",
    "printf '%s' done",
    "echo '.env is ignored'",
    "python3 ~/.claude/hooks/env_hosts.py app/.env.app",
    "python3 -c 'print(1)'",
    "cp .env.example .env.local",
    "python3 - <<'EOF'\ns=open('SKILL.md').read()\ns+='the heredoc parsed `web/.env.app` with urlparse'\nopen('SKILL.md','w').write(s)\nEOF",
    "set -a; . .env.app; set +a; cargo test -q; echo exit=$?",
    "source .env; make; echo \"sync exit=$?\"",
    "echo URL=${TEST_DB_URL:+set}",
    "echo ${TEST_DB_URL:+set}",
    "grep -o '^[A-Z_]*DATABASE[A-Z_]*=' .env.app",
    "grep -oE '^[A-Z_]*(DB|DATABASE|SQL)[A-Z_]*=' .env.app .env.local",
    "grep -o '^QUEUE[A-Z_]*=' app/.env.app",
    "grep -o '^[A-Z_]*DB[A-Z_]*\\|^[A-Z_]*DATABASE[A-Z_]*' .env.app 2>/dev/null",
    "grep -o \"^[A-Z_]*BACKEND[A-Z_]*\\|^BASE_URL\" web/.env.app 2>/dev/null",
    "grep -o '^[A-Za-z_ ]*[A-Z_]*=' $SP/frontend.env $SP/dbenv.sh",
    "sed -i '' 's#^API_ENDPOINT=.*#API_ENDPOINT=http://localhost:9101#' .env.app",
    "sed -i '' -e 's#^API_ENDPOINT=.*#API_ENDPOINT=http://localhost:9101#' -e 's#^BASE_URL=.*#BASE_URL=http://localhost:4021#' .env.app",
    "cat > $S/run.sh <<'EOF'\n#!/usr/bin/env bash\nset -a; . app/.env.x; set +a\ngunicorn app\nEOF",
    "cat .envrc.example",
    "cat config.env.js",
    "cat env.py",
    "cat /usr/bin/env",
    "grep -n env setup.py",
    "grep -rn '/usr/bin/env bash' .",
    "rg -l env src",
    "sed -n '/env/p' notes.txt",
    "awk '/env/' notes.txt",
    "python3 - <<'EOF'\n#!/usr/bin/env python3\nprint(1)\nEOF",
    "grep -A 3 env notes.txt",
    "rg -t py env .",
    "rg -g '*.py' env .",
    "grep --exclude-dir node_modules -rn env .",
    "grep -e env notes.txt",
    "rg -e env src",
    "sort x > env",
]


class Guard(unittest.TestCase):
    def run_hook(self, command, tool="Bash"):
        payload = {"hook_event_name": "PreToolUse", "session_id": "s1", "cwd": "/tmp",
                   "tool_name": tool, "tool_input": {"command": command}}
        out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout) if out.stdout.strip() else {}

    def test_denied(self):
        for cmd in DENY:
            with self.subTest(cmd=cmd):
                out = self.run_hook(cmd)
                spec = out.get("hookSpecificOutput", {})
                self.assertEqual(spec.get("permissionDecision"), "deny")
                self.assertEqual(spec.get("hookEventName"), "PreToolUse")
                self.assertIn("scheme/host/port/db", spec["permissionDecisionReason"])
                self.assertIn("env_hosts.py", spec["permissionDecisionReason"])

    def test_allowed(self):
        for cmd in ALLOW:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.run_hook(cmd), {})

    def test_redirect_target_variables_set_after_the_last_source(self):
        allow = ["set -a; . app/.env.x; set +a; S=/tmp/x; nohup gunicorn app:app >/dev/null 2>&1 & echo $! > $S/be.pid",
                 "source .env.x; ME=/tmp/m; echo \\$! > $ME/s3006.pid"]
        deny = ["S=/tmp/x; set -a; . app/.env.x; set +a; echo $! > $S/be.pid",
                "FOO=a; source .env; echo x > $FOO",
                "source .env; FOO=a; FOO=$X; echo x > $FOO",
                "source .env; FOO=a; read FOO; echo x > $FOO",
                "source .env; FOO=a; export FOO; echo x > $FOO",
                "source .env; FOO=a; eval \"$Y\"; echo x > $FOO",
                "source .env; FOO=a; . ./x.sh; echo x > $FOO",
                "ag -oG '^A=' '.*' x/.env"]
        for cmd in allow:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.run_hook(cmd), {})
        for cmd in deny:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.run_hook(cmd)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_backslash_run_in_sed_script_is_fast(self):
        sys.path.insert(0, os.path.dirname(HOOK))
        import env_read_guard as guard
        start = time.monotonic()
        guard.check("sed -i '' 's/^K=" + "\\\\" * 40 + "' .env")
        self.assertLess(time.monotonic() - start, 1.0)

    def test_large_heredoc_is_fast_and_still_checked(self):
        sys.path.insert(0, os.path.dirname(HOOK))
        import env_read_guard as guard
        body = "a b c\n" * (1000 * 170)
        start = time.monotonic()
        self.assertIsNone(guard.check("cat <<'E' > /tmp/x\n" + body + "E\n"))
        self.assertEqual(guard.check("bash <<'E'\n" + body + "cat .env\nE\n"), "reads an env file")
        self.assertLess(time.monotonic() - start, 4.0)

    def test_tokens_match_shlex(self):
        import random
        import shlex
        sys.path.insert(0, os.path.dirname(HOOK))
        import env_read_guard as guard
        alphabet = ["a", "b", ".env", "=", "$X", " ", "  ", "\t", "\r", "\n", "\x0b", "\x0c", "\x1c", "\xa0",
                    "\u3000", "'", '"', "\\", "#", "*", "~", ">", "\u00e9"]
        rng = random.Random(7)
        cases = ["".join(rng.choice(alphabet) for _ in range(rng.randint(0, 12))) for _ in range(5000)]
        for seg in cases:
            try:
                expected = shlex.split(seg)
            except ValueError:
                expected = seg.split()
            self.assertEqual(guard.tokens(seg), expected, repr(seg))
        self.assertEqual(len(cases), 5000)

    def test_crash_in_check_denies(self):
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "echo hi"}})
        code = ("import runpy, sys, io; sys.stdin = io.StringIO(sys.argv[2]); "
                "g = runpy.run_path(sys.argv[1]); "
                "g['check'].__globals__['split_segments'] = lambda c: 1 / 0; g['main']()")
        out = subprocess.run([sys.executable, "-c", code, HOOK, payload], capture_output=True, text=True,
                             cwd=os.path.dirname(HOOK))
        self.assertEqual(json.loads(out.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_other_tools_and_bad_input_pass(self):
        self.assertEqual(self.run_hook("cat .env", tool="Read"), {})
        out = subprocess.run([sys.executable, HOOK], input="not json", capture_output=True, text=True)
        self.assertEqual(out.returncode, 0)


EXCLUDE = ("!{.[eE][nN][vV],.[eE][nN][vV].*,.[eE][nN][vV]~,.[eE][nN][vV][rR][cC],.[eE][nN][vV][rR][cC].*,"
           ".[eE][nN][vV][rR][cC]~,*.[eE][nN][vV],*.[eE][nN][vV]~,*.[eE][nN][vV].[bB][aA][kK],"
           "*.[eE][nN][vV].[bB][aA][cC][kK][uU][pP],*.[eE][nN][vV].[oO][lL][dD],*.[eE][nN][vV].[oO][rR][iI][gG],"
           "*.[eE][nN][vV].[sS][aA][vV][eE],*.[eE][nN][vV].[jJ][sS][oO][nN],*.[eE][nN][vV].[bB][aA][kK]~,"
           "*.[eE][nN][vV].[bB][aA][cC][kK][uU][pP]~,*.[eE][nN][vV].[oO][lL][dD]~,*.[eE][nN][vV].[oO][rR][iI][gG]~,"
           "*.[eE][nN][vV].[sS][aA][vV][eE]~,*.[eE][nN][vV].[jJ][sS][oO][nN]~}")


class ToolGuard(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.dir = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.dir, "sub"))
        os.makedirs(os.path.join(self.dir, "venv", ".env"))
        os.makedirs(os.path.join(self.dir, "env"))
        for name in (".env.local", "app.env", "code.py", ".env.example", "sub/.env.prod", "sub/env", ".envrc",
                     "app.env.bak", ".env~", "secrets.env.json", ".envrc.example", "config.env.js", "env/code.py"):
            with open(os.path.join(self.dir, name), "w") as f:
                f.write("DUMMY_MARK=x\n")
        os.symlink(os.path.join(self.dir, ".env.local"), os.path.join(self.dir, "settings.cfg"))

    def run_tool(self, tool, tool_input):
        payload = {"hook_event_name": "PreToolUse", "session_id": "s1", "cwd": self.dir,
                   "tool_name": tool, "tool_input": tool_input}
        out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout).get("hookSpecificOutput", {}) if out.stdout.strip() else {}

    def assert_deny(self, tool, tool_input):
        spec = self.run_tool(tool, tool_input)
        self.assertEqual(spec.get("permissionDecision"), "deny", tool_input)
        self.assertIn("env_hosts.py", spec["permissionDecisionReason"])

    def test_read_env_file_denied(self):
        cases = [f"{self.dir}/.env.local", f"{self.dir}/app.env", f"{self.dir}/sub/.env.prod", ".env.local",
                 f"{self.dir}/settings.cfg", f"{self.dir}/.env", f"{self.dir}/.ENV", f"{self.dir}/.Env.Local",
                 f"{self.dir}/my app.env", f"{self.dir}/.envrc", f"{self.dir}/app.env.bak", f"{self.dir}/.env~",
                 f"{self.dir}/secrets.env.json", f"{self.dir}/sub/env", "sub/env"]
        for path in cases:
            with self.subTest(path=path):
                self.assert_deny("Read", {"file_path": path})
        self.assertEqual(len(cases), 15)

    def test_read_other_files_pass(self):
        for path in (f"{self.dir}/code.py", f"{self.dir}/.env.example", f"{self.dir}/envs.md",
                     f"{self.dir}/.envrc.example", f"{self.dir}/config.env.js", f"{self.dir}/env",
                     f"{self.dir}/env/code.py", "/usr/bin/env"):
            with self.subTest(path=path):
                self.assertEqual(self.run_tool("Read", {"file_path": path}), {})

    def test_grep_content_on_env_file_denied(self):
        cases = [
            {"pattern": "DUMMY", "path": f"{self.dir}/.env.local", "output_mode": "content"},
            {"pattern": "DUMMY", "path": f"{self.dir}/settings.cfg", "output_mode": "content"},
            {"pattern": "DUMMY", "path": self.dir, "output_mode": "content", "glob": ".env*"},
            {"pattern": "DUMMY", "path": self.dir, "output_mode": "content", "glob": "{code.py,app.env}"},
            {"pattern": "DUMMY", "path": self.dir, "output_mode": "content", "glob": "*.py **/.env.prod"},
            {"pattern": "^[A-Z_]*=", "path": f"{self.dir}/app.env", "output_mode": "content", "-o": True,
             "-C": 3},
            {"pattern": "^[A-Z_]*PASS", "path": f"{self.dir}/app.env", "output_mode": "content", "-o": True,
             "-i": True},
            {"pattern": "^[A-Z_]*=.*", "path": f"{self.dir}/app.env", "output_mode": "content", "-o": True},
        ]
        for tool_input in cases:
            with self.subTest(tool_input=tool_input):
                self.assert_deny("Grep", tool_input)
        self.assertEqual(len(cases), 8)

    def test_grep_names_only_on_env_file_passes(self):
        for pattern in ("^[A-Z_]*=", "^[A-Z_]*DATABASE[A-Z_]*="):
            tool_input = {"pattern": pattern, "path": f"{self.dir}/app.env", "output_mode": "content", "-o": True,
                          "-n": True}
            with self.subTest(pattern=pattern):
                self.assertEqual(self.run_tool("Grep", tool_input), {})

    def test_grep_file_list_and_count_pass(self):
        for mode in ("files_with_matches", "count", None):
            tool_input = {"pattern": "DUMMY", "path": f"{self.dir}/.env.local"}
            if mode:
                tool_input["output_mode"] = mode
            with self.subTest(mode=mode):
                self.assertEqual(self.run_tool("Grep", tool_input), {})

    def test_grep_content_in_directory_excludes_env_files(self):
        cases = [
            ({"pattern": "DUMMY", "path": self.dir, "output_mode": "content"}, EXCLUDE),
            ({"pattern": "DUMMY", "output_mode": "content", "-n": True}, EXCLUDE),
            ({"pattern": "DUMMY", "path": "sub", "output_mode": "content", "glob": "*.py"}, "*.py " + EXCLUDE),
            ({"pattern": "DUMMY", "path": f"{self.dir}/missing", "output_mode": "content"}, EXCLUDE),
            ({"pattern": "DUMMY", "path": f"{self.dir}/venv/.env", "output_mode": "content"}, EXCLUDE),
        ]
        for tool_input, glob in cases:
            with self.subTest(tool_input=tool_input):
                spec = self.run_tool("Grep", tool_input)
                self.assertNotIn("permissionDecision", spec)
                self.assertEqual(spec["updatedInput"], dict(tool_input, glob=glob))
        self.assertEqual(len(cases), 5)

    def test_grep_content_on_new_env_names_denied(self):
        for name in (".envrc", "app.env.bak", ".env~", "secrets.env.json", "sub/env"):
            with self.subTest(name=name):
                self.assert_deny("Grep", {"pattern": "DUMMY", "path": f"{self.dir}/{name}", "output_mode": "content"})

    def test_bash_bare_env_folder_passes_and_file_denied(self):
        for cmd in ("grep -rn DUMMY env", "rg DUMMY env", "cat env/code.py"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.run_tool("Bash", {"command": cmd}), {})
        self.assert_deny("Bash", {"command": "cat sub/env"})
        self.assert_deny("Bash", {"command": "grep DUMMY sub/env"})

    def test_bare_env_adversary_cases(self):
        allow = ["grep -A 3 env notes.txt", "rg -t py env .", "rg -g '*.py' env .",
                 "grep --exclude-dir node_modules -rn env .", "grep -e env notes.txt", "rg -e env src",
                 "sort x > env", "grep -rn x env", "python3 -c 'cfg = {\"env\": 1}'"]
        deny = ["grep -eDUMMY sub/env", "grep -fpats sub/env", "sed -np sub/env", "sed -n --expression=p sub/env",
                "gawk --source='1' sub/env", "awk -fprog.awk sub/env", "grep x ./sub/env","cd sub && cat env",
                "python3 -c \"open('sub/env').read()\"", "python3 - <<'EOF'\nprint(open('sub/env').read())\nEOF"]
        for cmd in allow:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.run_tool("Bash", {"command": cmd}), {})
        for cmd in deny:
            with self.subTest(cmd=cmd):
                self.assert_deny("Bash", {"command": cmd})
        for glob in ("env", "**/env", "{env,x}"):
            with self.subTest(glob=glob):
                self.assert_deny("Grep", {"pattern": "DUMMY", "path": self.dir, "output_mode": "content",
                                          "glob": glob})
        self.assertEqual(len(allow) + len(deny), 19)

    def test_exclude_glob_hides_env_files_from_real_rg(self):
        sys.path.insert(0, os.path.dirname(HOOK))
        import env_read_guard as guard
        rg = shutil.which("rg")
        if not rg:
            self.skipTest("needs rg on PATH")
        out = subprocess.run([rg, "-l", "--hidden", "--no-ignore", "--glob", guard.ENV_EXCLUDE, "DUMMY_MARK", "."],
                             cwd=self.dir, capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        found = sorted(p.removeprefix("./") for p in out.stdout.split())
        # A bare file named env stays searchable so that folders named env are not hidden.
        self.assertEqual(found, ["code.py", "config.env.js", "env/code.py", "sub/env"])

    def test_monitor_command_is_checked(self):
        self.assert_deny("Monitor", {"description": "watch", "command": "tail -f app/.env.local"})
        self.assertEqual(self.run_tool("Monitor", {"description": "watch", "command": "tail -f app.log"}), {})
        self.assertEqual(self.run_tool("Monitor", {"query": "x"}), {})

    def test_grep_content_on_plain_file_passes(self):
        tool_input = {"pattern": "DUMMY", "path": f"{self.dir}/code.py", "output_mode": "content"}
        self.assertEqual(self.run_tool("Grep", tool_input), {})


if __name__ == "__main__":
    unittest.main()
