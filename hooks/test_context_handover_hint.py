import json
import os
import subprocess
import sys
import tempfile
import unittest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "context_handover_hint.py")


def usage(read):
    # Shape copied from a real main-session transcript line (2026-11-11).
    return {"input_tokens": 2, "cache_creation_input_tokens": 462, "cache_read_input_tokens": read,
            "output_tokens": 35, "output_tokens_details": {"thinking_tokens": 0},
            "server_tool_use": {"web_search_requests": 0, "web_fetch_requests": 0}, "service_tier": "standard",
            "cache_creation": {"ephemeral_1h_input_tokens": 462, "ephemeral_5m_input_tokens": 0},
            "inference_geo": "global", "speed": "standard", "fallback_credit": None}


def assistant(read, sidechain=False):
    return json.dumps({"type": "assistant", "isSidechain": sidechain, "sessionId": "s1",
                       "message": {"id": f"msg_{read}", "role": "assistant", "model": "claude-opus-5-5",
                                   "content": [{"type": "text", "text": "ok"}], "usage": usage(read)}})


def user(text):
    return json.dumps({"type": "user", "isSidechain": False, "message": {"role": "user", "content": text}})


class Hint(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.transcript = os.path.join(self.tmp.name, "t.jsonl")
        self.state = os.path.join(self.tmp.name, "state")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, *lines):
        with open(self.transcript, "w") as handle:
            handle.write("\n".join(lines) + "\n")

    def run_hook(self, event="UserPromptSubmit", **extra):
        data = {"session_id": "s1", "transcript_path": self.transcript, "hook_event_name": event, **extra}
        env = dict(os.environ, CONTEXT_HINT_STATE=self.state)
        out = subprocess.run([sys.executable, HOOK], input=json.dumps(data), capture_output=True, text=True, env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)["hookSpecificOutput"] if out.stdout.strip() else None

    def test_below_300k_says_nothing(self):
        self.write(user("hi"), assistant(290_000))
        self.assertIsNone(self.run_hook())

    def test_past_300k_proposes_a_handover_with_the_size(self):
        self.write(user("hi"), assistant(320_000))
        out = self.run_hook()
        self.assertEqual(out["hookEventName"], "UserPromptSubmit")
        self.assertIn("320k", out["additionalContext"])
        self.assertIn("handover", out["additionalContext"])
        self.assertIn("Do not ask", out["additionalContext"])
        self.assertNotIn("propose", out["additionalContext"])

    def test_same_100k_step_warns_once(self):
        self.write(user("hi"), assistant(320_000))
        self.assertIsNotNone(self.run_hook())
        self.write(user("hi"), assistant(350_000))
        self.assertIsNone(self.run_hook())

    def test_next_100k_step_warns_again(self):
        self.write(user("hi"), assistant(320_000))
        self.run_hook()
        self.write(user("hi"), assistant(410_000))
        self.assertIn("410k", self.run_hook()["additionalContext"])

    def test_after_a_compaction_the_threshold_warns_again(self):
        self.write(user("hi"), assistant(420_000))
        self.run_hook()
        self.write(user("hi"), assistant(90_000))
        self.assertIsNone(self.run_hook())
        self.write(user("hi"), assistant(310_000))
        self.assertIsNotNone(self.run_hook())

    def test_post_tool_use_answers_for_its_own_event(self):
        self.write(user("hi"), assistant(320_000))
        self.assertEqual(self.run_hook("PostToolUse")["hookEventName"], "PostToolUse")

    def test_a_subagent_gets_no_hint(self):
        self.write(user("hi"), assistant(500_000))
        self.assertIsNone(self.run_hook(agent_id="a1"))

    def test_the_last_turn_counts_not_the_largest(self):
        self.write(user("hi"), assistant(500_000), user("again"), assistant(120_000))
        self.assertIsNone(self.run_hook())

    def test_a_sidechain_turn_does_not_count(self):
        self.write(user("hi"), assistant(120_000), assistant(600_000, sidechain=True))
        self.assertIsNone(self.run_hook())

    def test_a_large_tool_result_after_the_turn_does_not_hide_it(self):
        self.write(user("hi"), assistant(330_000), user("x" * 3_000_000))
        self.assertIn("330k", self.run_hook()["additionalContext"])

    def test_a_missing_transcript_says_nothing(self):
        self.assertIsNone(self.run_hook(transcript_path=os.path.join(self.tmp.name, "none.jsonl")))


if __name__ == "__main__":
    unittest.main()
