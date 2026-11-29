import json
import os
import subprocess
import sys
import unittest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ask_question_reminder.py")


def run(tool="AskUserQuestion"):
    payload = {"tool_name": tool, "tool_input": {"questions": []}}
    return subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True)


class AskQuestionReminder(unittest.TestCase):
    def test_adds_context_and_no_decision(self):
        out = run()
        self.assertEqual(out.returncode, 0)
        output = json.loads(out.stdout)["hookSpecificOutput"]
        self.assertEqual(output["hookEventName"], "PreToolUse")
        self.assertNotIn("permissionDecision", output)
        self.assertIn("Ask only what research cannot answer", output["additionalContext"])

    def test_other_tool_gets_nothing(self):
        self.assertEqual(run("Bash").stdout, "")

    def test_bad_stdin_gets_nothing(self):
        out = subprocess.run([sys.executable, HOOK], input="nope", capture_output=True, text=True)
        self.assertEqual((out.returncode, out.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main()
