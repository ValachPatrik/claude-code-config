import json
import os
import subprocess
import sys
import tempfile
import unittest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "conflict_marker_gate.py")


def run(command, cwd):
    payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd}
    return subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True)


def git(*args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                   check=True, capture_output=True)


def denied(result):
    if not result.stdout.strip():
        return False
    return json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"


class ConflictMarkerGate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = os.path.join(self.tmp.name, "work")
        git("init", "-q", "-b", "main", self.repo)
        self.write("a.txt", "one\n")
        git("-C", self.repo, "add", "a.txt")
        git("-C", self.repo, "commit", "-q", "-m", "init")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, text):
        with open(os.path.join(self.repo, name), "w") as handle:
            handle.write(text)

    def conflict(self):
        git("-C", self.repo, "checkout", "-q", "-b", "other")
        self.write("a.txt", "theirs\n")
        git("-C", self.repo, "commit", "-q", "-am", "theirs")
        git("-C", self.repo, "checkout", "-q", "main")
        self.write("a.txt", "ours\n")
        git("-C", self.repo, "commit", "-q", "-am", "ours")
        subprocess.run(["git", "-C", self.repo, "cherry-pick", "other"], capture_output=True)

    def test_continue_with_markers_in_an_unmerged_file_is_denied(self):
        self.conflict()
        result = run(f"git -C {self.repo} add a.txt && git -C {self.repo} cherry-pick --continue", self.tmp.name)
        self.assertTrue(denied(result), result.stdout + result.stderr)
        self.assertIn("a.txt", result.stdout)

    def test_continue_from_cwd_is_denied(self):
        self.conflict()
        self.assertTrue(denied(run("git add a.txt && GIT_EDITOR=true git cherry-pick --continue", self.repo)))

    def test_a_shell_variable_for_the_repo_is_resolved(self):
        self.conflict()
        result = run(f"P={self.repo}; git -C $P add a.txt && git -C $P cherry-pick --continue", self.tmp.name)
        self.assertTrue(denied(result), result.stdout + result.stderr)

    def test_commit_of_a_staged_file_with_markers_is_denied(self):
        self.write("a.txt", "<<<<<<< HEAD\nx\n=======\ny\n>>>>>>> b\n")
        git("-C", self.repo, "add", "a.txt")
        self.assertTrue(denied(run("git commit -m x", self.repo)))

    def test_resolved_continue_passes(self):
        self.conflict()
        self.write("a.txt", "both\n")
        self.assertFalse(denied(run("git add a.txt && git cherry-pick --continue", self.repo)))

    def test_a_setext_heading_is_not_a_marker(self):
        self.write("a.txt", "Title\n=======\n")
        git("-C", self.repo, "add", "a.txt")
        self.assertFalse(denied(run("git commit -m x", self.repo)))

    def test_other_commands_give_no_output(self):
        self.conflict()
        self.assertEqual(run("git status", self.repo).stdout.strip(), "")
        self.assertEqual(run("echo git commit", self.repo).stdout.strip(), "")

    def test_outside_a_repo_gives_no_output(self):
        self.assertEqual(run("git commit -m x", self.tmp.name).stdout.strip(), "")


if __name__ == "__main__":
    unittest.main()
