import json
import os
import subprocess
import sys
import tempfile
import unittest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "guess_claim_gate.py")


class GuessClaimGateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def run_hook(self, text, active=False):
        payload = {"session_id": "s", "hook_event_name": "Stop", "stop_hook_active": active,
                   "last_assistant_message": text}
        out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True,
                             text=True, env={**os.environ, "TMPDIR": self.tmp.name})
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout) if out.stdout.strip() else None

    def test_probably_flaky_is_blocked(self):
        out = self.run_hook("It waits only 1 s, so it is probably flaky on the slow cloud machine.")
        self.assertEqual(out["decision"], "block")
        self.assertIn("probably", out["reason"])

    def test_each_guess_word_is_blocked(self):
        cases = ["Most likely another server wrote the cookie.", "I think it is unstable under load.",
                 "The fix should work now.", "It seems to come from the seed.", "ABC-99: likely a duplicate."]
        for text in cases:
            self.assertIsNotNone(self.run_hook(text), text)
        print(f"checked {len(cases)} cases")

    def test_checked_claim_passes(self):
        self.assertIsNone(self.run_hook("The test fails on dev-main too: run 45102503467 shows the same error."))

    def test_guess_inside_code_or_quote_passes(self):
        self.assertIsNone(self.run_hook('The docs say "existence proofs are likely appropriate" (p. 118).'))
        self.assertIsNone(self.run_hook("Renamed `probably_stale()` to `is_stale()`."))
        self.assertIsNone(self.run_hook("```\n# should be fast\n```\nDone."))

    def test_labelled_guess_passes(self):
        self.assertIsNone(self.run_hook("Not checked: the laptop probably slept; the job log would show it."))
        self.assertIsNone(self.run_hook("Unverified: probably a file between the two removes the tables."))

    def test_second_stop_passes(self):
        self.assertIsNone(self.run_hook("It is probably flaky.", active=True))

    def test_bad_input_passes(self):
        out = subprocess.run([sys.executable, HOOK], input="not json", capture_output=True, text=True)
        self.assertEqual(out.returncode, 0)
        self.assertEqual(out.stdout.strip(), "")


if __name__ == "__main__":
    unittest.main()
