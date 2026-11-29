import json
import os
import subprocess
import sys
import time
import unittest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "env_read_guard.py")

DENY = [
    'sed -nE "s/^(USER_DB_URL=).*/\\1X/p" frontend/.env.app',
    "grep USER_DB_URL backend/.env.app",
    "cat .env",
    "cat backend/.env.app",
    "cat deploy/podman/app.env",
    "less .env.local",
    "more .env",
    "head -n 3 .env",
    "tail -f backend/.env.x",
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
    "cd backend && cat .env.app",
    "ls && cat .env",
    "/bin/cat .env",
    "grep -o '^[A-Z_]*=.*' .env",
    "grep -o 'USER_DB_URL=.*' .env",
    "python3 -c \"print(open('.env').read())\"",
    "python -c 'import sys; print(open(\".env.app\").read())'",
    "source .env; echo $USER_DB_URL",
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
    "printf '%s\\n' $OPENAI_API_KEY",
    "echo $USER_DB_URL",
    "echo $PG_DSN",
    "echo $DB_CONN_STR",
    "echo $DB_URL",
    "env | sort",
    "python3 -c \"from urllib.parse import urlparse; import re; u=urlparse(re.search(r'USER_DB_URL=(.*)', open('.env').read()).group(1)); print(u.scheme, u.hostname, u.port, u.path)\"",
    "cd frontend && python3 - <<'EOF'\nimport urllib.parse as u\nfor line in open('.env.local'):\n    print(u.urlparse(line.split('=',1)[1]).path)\nEOF",
    "python3 - <<'EOF'\nfor f in ['.env.app']:\n    print(open(f).read())\nEOF",
    "grep -o '[A-Z_]*' .env",
    "grep -o -A2 '^[A-Z_]*=' .env",
    "grep -o '^APP=[a-z_]*' .worktrees/serve-b/frontend/.env.local",
    "grep -oE '^[A-Z_]*(=|:).*' .env",
    "grep -o '^[A-Z_]*=\\|=.*' .env",
    "grep -o -f pats.txt .env",
    "grep -o -e '^[A-Z_]*=' -e 'URL=.*' .env",
    "grep -o -E \"@[a-z0-9.-]+\" .env.app",
    "sed -i '' 's/a/b/w /dev/stdout' .env",
    "sed -i '' -n '/KEY/p' .env",
    "source .env; echo $! $USER_DB_URL",
    "source .env; echo exit=$? $T",
    "source .env; echo ${USER_DB_URL:+$USER_DB_URL}",
    "echo ${DB_PASSWORD:-unset}",
    "echo ${DB_PASSWORD:+x}$DB_PASSWORD",
    "source .env; echo \\\\$!$USER_DB_URL",
    "source .env; echo $USER_DB_URL > /dev/stderr",
    "source .env; echo $! >&2 $USER_DB_URL",
    "source .env; echo $! &> $S/o $USER_DB_URL",
    "source .env; make 2>&1 & echo $USER_DB_URL",
    "echo \"x>$DB_PASSWORD\"",
    "echo \\>$DB_PASSWORD",
    "echo hi > $USER_DB_URL",
    "echo \\>&cat .env",
    "grep -o '^[A-Z_]*' .env",
    "grep -o \"^[A-Z_0-9]*\" frontend/.env.local",
    "sed -i '' 's/^\\([A-Z_]*\\)=\\(.*\\)/\\2=/' .env; grep -o '^[A-Za-z0-9_]*=' .env",
    "sed -i '' 's/=/_/; s/$/=/' .env",
    "sed -i '' 's/^KEY=/KEY=\\n/' .env",
    "sed -i '' 's/^KEY=/&/' .env",
    "sed -i_x 's/^KEY=.*/KEY=1/' .env; cat .env_x",
    "sed -in 's/^KEY=.*/KEY=1/' .env",
    "cat .env*",
    "source .env; echo ok > $FOO",
    "echo hi > $USER_DB_URL # USER_DB_URL=",
    "USER_DB_URL=$USER_DB_URL; echo x > $USER_DB_URL",
    "echo ${A:->$DB_PASSWORD} # DB_PASSWORD=",
    "X=1; echo \"a\\\">$DB_PASSWORD b\"",
    "source .env; echo x >$[USER_DB_URL]",
    "grep -o '^MI[A-Za-z0-9_]*' .env",
    "sed -i -E 's/^KEY=.*/KEY=1/' .env; cat .env-E",
    "sed -i -e 's/^KEY=.*/KEY=1/' .env",
    "FOO=a; source .env; echo x > $FOO",
    "NEXTAUTH_HOST=; . backend/.env.x; echo hi >$NEXTAUTH_HOST",
    "FOO=a; set -a; . .env; set +a; printf x > $FOO",
    "grep -oi '^MI[A-Z_]*' .env",
    "grep -oiE '^AB*[A-Z_]*|^BA*[A-Z_]*' .env",
    "set -a; . .env; set +a; echo $! > $S/be.pid",
    "echo $DB_PASSWORD 2>/dev/null",
    "source .env; echo $T > $S/out.txt; cat $S/out.txt",
]

ALLOW = [
    "set -a; . backend/.env.app; set +a; pytest -q",
    "set -a; source .env; set +a; todo list acme hi",
    "ls backend/.env.app",
    "ls -la frontend/.env*",
    "test -f .env",
    "[ -f .env.local ]",
    "stat .env",
    "git diff .env.example",
    "git status",
    "git log -p -- .env",
    "grep -o '^[A-Z_]*=' backend/.env.app",
    "grep -oE '^[A-Z_]*=' .env",
    "grep -q USER_DB_URL .env",
    "grep -c . .env",
    "cat .env.example",
    "cat .env.sample",
    "cat .env.template",
    "cat backend/.env.example",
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
    "python3 -c 'print(1)'",
    "cp .env.example .env.local",
    "python3 - <<'EOF'\ns=open('SKILL.md').read()\ns+='the heredoc parsed `frontend/.env.app` with urlparse'\nopen('SKILL.md','w').write(s)\nEOF",
    "set -a; . .env.app; set +a; pytest -q; echo exit=$?",
    "source .env; make; echo \"build exit=$?\"",
    "echo URL=${TEST_POSTGRES_URL:+set}",
    "echo ${TEST_POSTGRES_URL:+set}",
    "grep -o '^[A-Z_]*DATABASE[A-Z_]*=' .env.app",
    "grep -oE '^[A-Z_]*(DB|DATABASE|PG|POSTGRES)[A-Z_]*=' .env.app .env.local",
    "grep -o '^APP_[A-Z_]*=' backend/.env.app",
    "grep -o '^[A-Z_]*DB[A-Z_]*\\|^[A-Z_]*DATABASE[A-Z_]*' .env.app 2>/dev/null",
    "grep -o \"^[A-Z_]*BACKEND[A-Z_]*\\|^NEXTAUTH_URL\" frontend/.env.app 2>/dev/null",
    "grep -o '^[A-Za-z_ ]*[A-Z_]*=' $SP/frontend.env $SP/dbenv.sh",
    "sed -i '' 's#^BACKEND_API_ENDPOINT=.*#BACKEND_API_ENDPOINT=http://localhost:8101#' .env.app",
    "sed -i '' -e 's#^BACKEND_API_ENDPOINT=.*#BACKEND_API_ENDPOINT=http://localhost:8101#' -e 's#^NEXTAUTH_URL=.*#NEXTAUTH_URL=http://localhost:3001#' .env.app",
    "cat > $S/run.sh <<'EOF'\n#!/usr/bin/env bash\nset -a; . backend/.env.x; set +a\nuvicorn app\nEOF",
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
                self.assertIn("grep -o", spec["permissionDecisionReason"])

    def test_allowed(self):
        for cmd in ALLOW:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.run_hook(cmd), {})

    def test_redirect_target_variables_set_after_the_last_source(self):
        allow = ["set -a; . backend/.env.x; set +a; S=/tmp/x; nohup uvicorn app:app >/dev/null 2>&1 & echo $! > $S/be.pid",
                 "source .env.x; ME=/tmp/m; echo \\$! > $ME/s3006.pid"]
        deny = ["S=/tmp/x; set -a; . backend/.env.x; set +a; echo $! > $S/be.pid",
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

    def test_crash_in_check_denies(self):
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "echo hi"}})
        code = ("import runpy, sys, io; sys.stdin = io.StringIO(sys.argv[2]); "
                "g = runpy.run_path(sys.argv[1]); "
                "g['check'].__globals__['split_segments'] = lambda c: 1 / 0; g['main']()")
        out = subprocess.run([sys.executable, "-c", code, HOOK, payload], capture_output=True, text=True)
        self.assertEqual(json.loads(out.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_other_tools_and_bad_input_pass(self):
        self.assertEqual(self.run_hook("cat .env", tool="Read"), {})
        out = subprocess.run([sys.executable, HOOK], input="not json", capture_output=True, text=True)
        self.assertEqual(out.returncode, 0)


if __name__ == "__main__":
    unittest.main()
