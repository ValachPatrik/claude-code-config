import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tab_name.py")
FAKE_PS = """#!/bin/sh
col=$2; pid=$4
awk -v p="$pid" -v c="$col" '$1==p { if (c=="ppid=") print $2; else if (c=="comm=") print $3; else print $4 }' "$FAKE_PS_TABLE"
"""
FAKE_OSA = """#!/bin/sh
{ for a in "$@"; do printf '%s\\n' "$a"; done; echo ---; } >> "$FAKE_OSA_LOG"
"""
CLAUDE_PID = 4242
TTY = "ttys016"


class Env:
    def __enter__(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        for sub in ("bin", "sessions", "cache"):
            os.makedirs(os.path.join(t, sub))
        for name, body in (("ps", FAKE_PS), ("osascript", FAKE_OSA)):
            path = os.path.join(t, "bin", name)
            with open(path, "w") as handle:
                handle.write(body)
            os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
        self.log = os.path.join(t, "osa.log")
        open(self.log, "w").close()
        table = os.path.join(t, "ps.txt")
        with open(table, "w") as handle:
            handle.write(f"{os.getpid()} 900 zsh ??\n900 {CLAUDE_PID} node ??\n")
            handle.write(f"{CLAUDE_PID} 1 claude {TTY}\n")
        self.env = dict(os.environ)
        self.env.update(
            PATH=os.path.join(t, "bin") + os.pathsep + os.environ["PATH"],
            FAKE_PS_TABLE=table,
            FAKE_OSA_LOG=self.log,
            TAB_NAME_SESSIONS_DIR=os.path.join(t, "sessions"),
            TAB_NAME_CACHE_DIR=os.path.join(t, "cache"),
            TAB_NAME_WAIT_SECONDS="1",
            TERM_PROGRAM="ghostty",
        )
        return self

    def __exit__(self, *exc):
        self.tmp.cleanup()

    def session(self, name):
        path = os.path.join(self.tmp.name, "sessions", f"{CLAUDE_PID}.json")
        with open(path, "w") as handle:
            json.dump({"name": name, "sessionId": "x"}, handle)

    def run(self):
        start = time.monotonic()
        out = subprocess.run([sys.executable, "-I", HOOK], input="{}", capture_output=True, text=True, env=self.env)
        self.elapsed = time.monotonic() - start
        return out

    def calls(self, wait=0.0):
        time.sleep(wait)
        with open(self.log) as handle:
            return [c.strip().split("\n") for c in handle.read().split("---\n") if c.strip()]


class TabName(unittest.TestCase):
    def test_name_is_set_on_start(self):
        with Env() as e:
            e.session("task-47-3")
            out = e.run()
            self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", ""))
            calls = e.calls(0.5)
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][-2:], [f"/dev/{TTY}", "task-47-3"])

    def test_no_call_outside_ghostty(self):
        with Env() as e:
            e.session("task-47-3")
            e.env["TERM_PROGRAM"] = "iTerm.app"
            out = e.run()
            self.assertEqual((out.returncode, out.stdout), (0, ""))
            self.assertEqual(e.calls(0.5), [])

    def test_no_call_when_cached_name_is_same(self):
        with Env() as e:
            e.session("task-47-3")
            e.run()
            self.assertEqual(len(e.calls(0.5)), 1)
            e.run()
            self.assertEqual(len(e.calls(0.5)), 1)

    def test_call_after_rename(self):
        with Env() as e:
            e.session("task-47-3")
            e.run()
            e.calls(0.5)
            e.session("task-47-4")
            e.run()
            calls = e.calls(0.5)
            self.assertEqual([c[-1] for c in calls], ["task-47-3", "task-47-4"])

    def test_missing_session_file_exits_silently(self):
        with Env() as e:
            out = e.run()
            self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", ""))
            self.assertEqual(e.calls(1.5), [])

    def test_name_with_quote_survives_as_one_argument(self):
        with Env() as e:
            name = 'a "b" \'c\' \\ d'
            e.session(name)
            e.run()
            self.assertEqual(e.calls(0.5)[0][-1], name)

    def test_hook_returns_at_once_while_waiting_for_name(self):
        with Env() as e:
            e.env["TAB_NAME_WAIT_SECONDS"] = "3"
            out = e.run()
            self.assertEqual(out.returncode, 0)
            self.assertLess(e.elapsed, 1.0)

    def test_name_that_appears_late_is_set(self):
        with Env() as e:
            e.env["TAB_NAME_WAIT_SECONDS"] = "3"
            e.run()
            e.session("late-1")
            self.assertEqual(e.calls(1.0)[0][-1], "late-1")

    def test_no_claude_ancestor_does_nothing(self):
        with Env() as e:
            e.session("task-47-3")
            with open(e.env["FAKE_PS_TABLE"], "w") as handle:
                handle.write(f"{os.getpid()} 1 zsh ??\n")
            out = e.run()
            self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", ""))
            self.assertEqual(e.calls(0.5), [])


if __name__ == "__main__":
    unittest.main()
