import json
import os
import subprocess
import sys
import tempfile
import unittest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "long_message_hint.py")


# Shapes copied from a real main-session transcript (2026-12-01, one content block per line).
def human(text):
    return json.dumps({"parentUuid": "p", "isSidechain": False, "promptId": "x", "type": "user",
                       "message": {"role": "user", "content": text}, "origin": {"kind": "human"},
                       "promptSource": "typed", "turnOrigin": "human"})


def text(body, sidechain=False):
    return json.dumps({"parentUuid": "p", "isSidechain": sidechain, "type": "assistant",
                       "message": {"model": "claude-opus-5-5", "id": "msg_1", "type": "message", "role": "assistant",
                                   "content": [{"type": "text", "text": body}], "stop_reason": "end_turn"}})


def tool_use():
    return json.dumps({"isSidechain": False, "type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": "toolu_1", "name": "Bash", "input": {"command": "ls"}, "caller": {"type": "direct"}}]}})


def tool_result():
    return json.dumps({"isSidechain": False, "type": "user", "message": {"role": "user", "content": [
        {"tool_use_id": "toolu_1", "type": "tool_result", "content": "out"}]}})


def thinking():
    return json.dumps({"isSidechain": False, "type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "thinking", "thinking": "", "signature": "abc"}]}})


def skill_meta():
    return json.dumps({"isSidechain": False, "type": "user", "isMeta": True, "message": {"role": "user", "content": [
        {"type": "text", "text": "Base directory for this skill: x"}]}})


def lines(n, empty_between=False):
    out = []
    for i in range(n):
        out.append(f"- item {i}")
        if empty_between:
            out.append("")
    return "\n".join(out)


class Hint(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.transcript = os.path.join(self.tmp.name, "t.jsonl")

    def tearDown(self):
        self.tmp.cleanup()

    def run_hook(self, *entries, raw=None, **extra):
        with open(self.transcript, "w") as handle:
            handle.write(raw if raw is not None else "\n".join(entries) + "\n")
        payload = {"hook_event_name": "UserPromptSubmit", "transcript_path": self.transcript, "prompt": "next"}
        payload.update(extra)
        result = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)["hookSpecificOutput"] if result.stdout.strip() else None

    def test_long_last_message_fires(self):
        out = self.run_hook(human("do it"), tool_use(), tool_result(), text(lines(20)))
        self.assertEqual(out["hookEventName"], "UserPromptSubmit")
        self.assertIn("20 lines", out["additionalContext"])
        self.assertIn("15", out["additionalContext"])

    def test_exactly_15_lines_is_quiet(self):
        self.assertIsNone(self.run_hook(human("do it"), text(lines(15))))

    def test_empty_lines_not_counted(self):
        self.assertIsNone(self.run_hook(human("do it"), text(lines(15, empty_between=True))))
        self.assertIn("16 lines", self.run_hook(human("do it"), text(lines(16, empty_between=True)))["additionalContext"])

    def test_only_text_after_last_tool_call_counts(self):
        out = self.run_hook(human("do it"), text(lines(30)), tool_use(), tool_result(), thinking(), text("short"))
        self.assertIsNone(out)

    def test_current_prompt_already_in_transcript(self):
        out = self.run_hook(human("do it"), text(lines(20)), human("next"))
        self.assertIn("20 lines", out["additionalContext"])

    def test_detail_request_skips(self):
        for ask in ("explain the plan", "give me detail", "show me all of it", "in depth please", "the full list"):
            self.assertIsNone(self.run_hook(human(ask), text(lines(20))), ask)

    def test_detail_in_older_prompt_does_not_skip(self):
        out = self.run_hook(human("explain x"), text("ok"), human("now fix it"), text(lines(20)))
        self.assertIn("20 lines", out["additionalContext"])

    def test_sidechain_and_meta_ignored(self):
        out = self.run_hook(human("do it"), text(lines(20)), text(lines(3), sidechain=True), skill_meta())
        self.assertIn("20 lines", out["additionalContext"])

    def test_subagent_prompt_is_skipped(self):
        self.assertIsNone(self.run_hook(human("do it"), text(lines(20)), agent_id="a1"))

    def test_tail_only_partial_first_line(self):
        big = text("x" * (600 * 1024))
        self.assertIsNone(self.run_hook(big, human("do it"), text("short")))

    def test_no_transcript_garbage_is_quiet(self):
        self.assertIsNone(self.run_hook(raw="not json\n{\n"))
        self.assertIsNone(self.run_hook(raw=""))
        self.assertIsNone(self.run_hook(human("only a prompt")))
        r = subprocess.run([sys.executable, HOOK], input="{}", capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        r = subprocess.run([sys.executable, HOOK], input="garbage", capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main()
