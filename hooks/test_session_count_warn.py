import json
import os
import subprocess
import sys
import tempfile
import unittest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "session_count_warn.py")
SESSION = " 9899  1006   3.8 01:22:05 577920 claude           claude --resume report"
SESSION_NO_NAME = "10263  1040   0.2 01:21:17 242768 claude           claude"
CHILD = "10076  9899   0.0 01:21:57   7120 claude           claude --chrome-native-host"
HOOK_NODE = (
    "87525 87238   0.1    00:02  48304 node             node "
    "/Users/example/.claude/plugins/cache/ecc/ecc/2.2.3/scripts/hooks/run-with-flags.js pre:observe"
)
OTHER = "58591  9899   0.0 01:01:39     32 /bin/zsh         /bin/zsh -c source /Users/example/.claude/shell-snapshots/x.sh"


def row(pid, cpu="1.0", name="work"):
    return f"{pid:5d}  1000 {cpu:>5} 01:00:00 100000 claude           claude --resume {name}"


def run(ps_text=None, ps_file=None):
    env = dict(os.environ)
    with tempfile.TemporaryDirectory() as tmp:
        if ps_file is None:
            ps_file = os.path.join(tmp, "ps.txt")
            with open(ps_file, "w") as handle:
                handle.write(ps_text)
        env["SESSION_COUNT_PS_FILE"] = ps_file
        return subprocess.run([sys.executable, HOOK], input="{}", capture_output=True, text=True, env=env)


class SessionCountWarn(unittest.TestCase):
    def test_eight_sessions_print_nothing(self):
        out = run("\n".join(row(100 + i) for i in range(8)))
        self.assertEqual(out.stdout, "")
        self.assertEqual(out.returncode, 0)

    def test_nine_sessions_warn_with_the_count(self):
        out = run("\n".join(row(100 + i) for i in range(9)))
        message = json.loads(out.stdout)["systemMessage"]
        self.assertIn("9", message)
        self.assertIn("idle", message)

    def test_child_claude_processes_are_not_counted(self):
        lines = [row(100 + i) for i in range(8)]
        lines += [f"{900 + i:5d}   100   0.0 01:00:00   7000 claude           claude --chrome-native-host" for i in range(3)]
        self.assertEqual(run("\n".join(lines)).stdout, "")

    def test_non_claude_process_with_claude_in_args_is_not_counted(self):
        lines = [row(100 + i) for i in range(8)] + [HOOK_NODE, OTHER]
        self.assertEqual(run("\n".join(lines)).stdout, "")

    def test_message_sorts_by_cpu_and_shows_resume_name(self):
        lines = [row(100 + i, cpu=f"{9 - i}.0", name=f"s{i}") for i in range(8)] + [SESSION, SESSION_NO_NAME]
        message = json.loads(run("\n".join(lines)).stdout)["systemMessage"]
        self.assertLess(message.index("pid 10263"), message.index("pid 9899"))
        self.assertLess(message.index("pid 107"), message.index("pid 100"))
        self.assertIn("--resume report", message)
        self.assertIn("564 MB", message)

    def test_child_row_from_real_ps_is_skipped(self):
        lines = [row(100 + i) for i in range(8)] + [SESSION, CHILD]
        message = json.loads(run("\n".join(lines)).stdout)["systemMessage"]
        self.assertIn("9 ", message)
        self.assertNotIn("pid 10076", message)

    def test_unreadable_ps_file_prints_nothing(self):
        out = run(ps_file="/nonexistent/ps.txt")
        self.assertEqual(out.stdout, "")
        self.assertEqual(out.returncode, 0)

    def test_garbage_ps_output_prints_nothing(self):
        out = run("not ps output\n\x00\xff garbage")
        self.assertEqual(out.stdout, "")
        self.assertEqual(out.returncode, 0)

    def test_ps_command_failure_prints_nothing(self):
        env = dict(os.environ, PATH="/nonexistent")
        env.pop("SESSION_COUNT_PS_FILE", None)
        out = subprocess.run([sys.executable, HOOK], input="{}", capture_output=True, text=True, env=env)
        self.assertEqual(out.stdout, "")
        self.assertEqual(out.returncode, 0)


if __name__ == "__main__":
    unittest.main()
