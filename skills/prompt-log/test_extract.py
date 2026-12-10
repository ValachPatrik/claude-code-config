import json
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "extract.py")


def user(ts, content, **extra):
    return {"type": "user", "isMeta": None, "isSidechain": False, "timestamp": ts,
            "message": {"role": "user", "content": content}, **extra}


def assistant(ts, blocks, cache_read=70297, cache_create=2073):
    return {"type": "assistant", "isSidechain": False, "timestamp": ts,
            "message": {"model": "claude-opus-5-5", "content": blocks,
                        "usage": {"input_tokens": 2, "cache_creation_input_tokens": cache_create,
                                  "cache_read_input_tokens": cache_read, "output_tokens": 378}}}


def tool_result(ts, is_error=False, text="ok"):
    return {"type": "user", "isSidechain": False, "timestamp": ts, "toolUseResult": {},
            "message": {"content": [{"type": "tool_result", "is_error": is_error,
                                     "tool_use_id": "toolu_01DnqB116kC4wL84EFFG5pfJ", "content": text}]}}


REJECT = "The user doesn't want to proceed with this tool use. The tool use was rejected."

RECORDS = [
    {"type": "summary", "sessionId": "s"},
    user("2026-11-13T10:00:00.000Z", "<command-message>handover</command-message>", isMeta=True),
    user("2026-11-13T10:00:00.000Z", "add a csv export to the report"),
    assistant("2026-11-13T10:00:05.000Z", [{"type": "tool_use", "name": "Bash", "input": {}}]),
    tool_result("2026-11-13T10:00:06.000Z"),
    assistant("2026-11-13T10:00:07.000Z", [{"type": "tool_use", "name": "Edit", "input": {}}]),
    tool_result("2026-11-13T10:00:08.000Z", is_error=True, text=REJECT),
    assistant("2026-11-13T10:00:09.000Z", [{"type": "tool_use", "name": "Bash", "input": {}}]),
    tool_result("2026-11-13T10:00:10.000Z", is_error=True, text="Exit code 1"),
    assistant("2026-11-13T10:00:20.000Z", [{"type": "text", "text": "Done. Should I also add tests?"}],
              cache_read=90000, cache_create=1000),
    user("2026-11-13T10:01:20.000Z", "no, don't ask, always add tests"),
    assistant("2026-11-13T10:01:30.000Z", [{"type": "text", "text": "Added."}]),
    user("2026-11-13T10:02:00.000Z", [{"type": "text", "text": "[Request interrupted by user]"}]),
    user("2026-11-13T10:02:05.000Z", [{"type": "text", "text": "continue"}]),
    user("2026-11-13T10:03:00.000Z", "This session is being continued from a previous conversation"),
    {**user("2026-11-13T10:03:00.000Z", "subagent brief text"), "isSidechain": True},
]


def run(records, *args):
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "abc.jsonl")
        with open(path, "w") as f:
            for r in records:
                f.write(json.dumps(r) + "\n")
            f.write("not json\n")
        out = subprocess.run([sys.executable, SCRIPT, "--session", path, *args],
                             capture_output=True, text=True, check=True).stdout
    return out


class ExtractTest(unittest.TestCase):
    def setUp(self):
        self.turns = [json.loads(line) for line in run(RECORDS).splitlines()]

    def test_keeps_only_real_user_turns(self):
        self.assertEqual([t["text"] for t in self.turns], [
            "add a csv export to the report", "no, don't ask, always add tests",
            "[Request interrupted by user]", "continue"])

    def test_hint_classes(self):
        self.assertEqual([t["hint"] for t in self.turns],
                         ["other", "correction", "interrupt", "continue"])

    def test_context_of_a_turn(self):
        t = self.turns[1]
        self.assertEqual(t["prev_assistant"], "Done. Should I also add tests?")
        self.assertEqual(t["tools_before"], 3)
        self.assertEqual(t["rejected_before"], 1)
        self.assertEqual(t["errors_before"], 1)
        self.assertEqual(t["context_tokens"], 91002)
        self.assertEqual(t["reply_gap_s"], 60)

    def test_first_turn_has_no_previous_context(self):
        t = self.turns[0]
        self.assertIsNone(t["prev_assistant"])
        self.assertIsNone(t["reply_gap_s"])
        self.assertIsNone(t["context_tokens"])
        self.assertEqual(t["tools_before"], 0)

    def test_same_text_sent_again_is_a_resend(self):
        records = [user("2026-11-13T10:00:00.000Z", "fix the export"),
                   user("2026-11-13T10:00:05.000Z", [{"type": "text", "text": "[Request interrupted by user]"}]),
                   user("2026-11-13T10:00:09.000Z", "fix the export")]
        turns = [json.loads(line) for line in run(records).splitlines()]
        self.assertEqual([t["hint"] for t in turns], ["other", "interrupt", "resend"])

    def test_turn_after_an_api_error_is_marked(self):
        err = assistant("2026-11-13T10:00:05.000Z", [{"type": "text", "text": "API Error: 403"}])
        err.update(isApiErrorMessage=True, error="authentication_failed")
        records = [user("2026-11-13T10:00:00.000Z", "fix the export"), err,
                   user("2026-11-13T10:01:00.000Z", "continue"),
                   assistant("2026-11-13T10:01:05.000Z", [{"type": "text", "text": "Done."}]),
                   user("2026-11-13T10:02:00.000Z", "thanks")]
        turns = [json.loads(line) for line in run(records).splitlines()]
        self.assertEqual([t["api_error_before"] for t in turns], [False, True, False])

    def test_turn_knows_when_instructions_were_last_loaded(self):
        def load(ts):
            return {"type": "attachment", "timestamp": ts, "attachment": {"type": "instructions", "files": [
                {"path": "~/.claude/CLAUDE.md", "type": "User", "content": "# Global instructions"}]}}
        records = [user("2026-11-13T09:59:00.000Z", "before any load"),
                   load("2026-11-13T10:00:00.000Z"), user("2026-11-13T10:00:01.000Z", "fix the export"),
                   load("2026-11-13T11:00:00.000Z"), user("2026-11-13T11:00:01.000Z", "now the import")]
        turns = [json.loads(line) for line in run(records).splitlines()]
        self.assertEqual([t["instructions_loaded_at"] for t in turns],
                         [None, "2026-11-13T10:00:00.000Z", "2026-11-13T11:00:00.000Z"])

    def test_scripted_sessions_are_skipped(self):
        records = [user("2026-11-13T10:00:00.000Z", "Summarise this diff", entrypoint="sdk-cli")]
        self.assertEqual(run(records), "")

    def test_summary_counts(self):
        out = run(RECORDS, "--summary")
        self.assertIn("turns 4", out)
        self.assertIn("correction 1", out)
        self.assertIn("continue 1", out)
        self.assertIn("interrupt 1", out)
        self.assertIn("rejected 1", out)


if __name__ == "__main__":
    unittest.main()
