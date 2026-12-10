import json
import os
import subprocess
import sys
import tempfile
import unittest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "stop_ask_gate.py")


class StopAskGateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.transcript = os.path.join(self.tmp.name, "s.jsonl")

    def tearDown(self):
        self.tmp.cleanup()

    def run_hook(self, last_text, active=False, payload_extra=None):
        with open(self.transcript, "w") as f:
            f.write(json.dumps({"type": "user", "message": {"role": "user", "content": "fix the export"}}) + "\n")
            f.write(json.dumps({"type": "assistant", "message": {"content": [
                {"type": "tool_use", "name": "Bash", "input": {}}]}}) + "\n")
            f.write(json.dumps({"type": "assistant", "message": {"content": [
                {"type": "text", "text": last_text}]}}) + "\n")
        payload = {"session_id": "s", "transcript_path": self.transcript, "hook_event_name": "Stop",
                   "stop_hook_active": active, **(payload_extra or {})}
        out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True,
                             text=True, env={**os.environ, "TMPDIR": self.tmp.name})
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout) if out.stdout.strip() else None

    def test_routine_step_question_is_blocked(self):
        out = self.run_hook("Tests pass and the branch is ready.\n\nShall I push and open the draft PR?")
        self.assertEqual(out["decision"], "block")
        self.assertIn("Do the step", out["reason"])

    def test_stop_gate_skips_when_headless(self):
        os.environ["CLAUDE_CODE_SESSION_ATTENDED"] = "0"
        try:
            out = self.run_hook("Tests pass.\n\nShall I push and open the draft PR?")
        finally:
            del os.environ["CLAUDE_CODE_SESSION_ATTENDED"]
        self.assertIsNone(out)

    def test_stop_gate_still_blocks_attended(self):
        os.environ["CLAUDE_CODE_SESSION_ATTENDED"] = "1"
        try:
            out = self.run_hook("Tests pass.\n\nShall I push and open the draft PR?")
        finally:
            del os.environ["CLAUDE_CODE_SESSION_ATTENDED"]
        self.assertEqual(out["decision"], "block")

    def test_want_me_to_is_blocked(self):
        self.assertIsNotNone(self.run_hook("Done. Want me to run the stress tests next?"))

    def test_report_without_question_passes(self):
        self.assertIsNone(self.run_hook("The PR is open: #12. CI is green."))

    def test_question_in_the_middle_passes(self):
        self.assertIsNone(self.run_hook("Should I have used a worktree? Yes, and I did.\n\nThe PR is open."))

    def test_second_stop_passes(self):
        self.assertIsNone(self.run_hook("Shall I push?", active=True))

    def test_real_decisions_pass(self):
        for text in ("Shall I run the migration on production?",
                     "Should I delete the old branch?",
                     "Do you want me to force-push the stack?",
                     "Shall I merge it?",
                     "Should I send the mail to the 40 users?",
                     "Which design do you want: A or B? Shall I go with A?",
                     "Step 1 is a write to staging, so I need your approval for it. Shall I run it?",
                     "Should I build a new page, or is the repo plus the wiki enough?",
                     "Do you want me to do item 3 now? Do you know if the codes were deleted?"):
            with self.subTest(text=text):
                self.assertIsNone(self.run_hook(text))

    def test_question_to_the_user_that_is_not_leave_passes(self):
        self.assertIsNone(self.run_hook("Which repo should the tests use?"))

    def test_payload_message_wins_over_transcript(self):
        out = self.run_hook("The PR is open.", payload_extra={"last_assistant_message": "Shall I push it?"})
        self.assertEqual(out["decision"], "block")

    def test_missing_transcript_passes(self):
        out = subprocess.run([sys.executable, HOOK], input=json.dumps({"transcript_path": "/nonexistent"}),
                             capture_output=True, text=True)
        self.assertEqual(out.returncode, 0)
        self.assertEqual(out.stdout.strip(), "")


    def test_recommended_routine_default_is_blocked(self):
        for text in ("Found a second bug in the same loader.\n\nI recommend fixing it in this PR. OK?",
                     "My recommendation: file a Linear issue for the flaky test. Sound good?",
                     "I suggest we wait for the heavy-queue slot. Fine with you?"):
            with self.subTest(text=text):
                self.assertEqual(self.run_hook(text)["decision"], "block")

    def test_recommended_gap_or_product_ask_passes(self):
        for text in ("I recommend we accept the 0.3% rounding gap. OK?",
                     "I recommend we skip the reseed check. OK?",
                     "I recommend we defer the clear flag to a follow-up. OK?",
                     "I recommend closing it as a duplicate of the other issue. OK?",
                     "I recommend we call this intended and fix it in this PR only as a note. OK?",
                     "I recommend fixing it in this PR with the label 'Save'. OK?",
                     "Shall I skip the flaky test?",
                     "I recommend we fix it now by changing the default sort order. OK?",
                     "I suggest we file an issue and leave the bug in this PR. OK?"):
            with self.subTest(text=text):
                self.assertIsNone(self.run_hook(text))


ROUTINE_ASKS = [
    ("The heavy gate blocks my `vite` for the PR screenshots. Two dev servers of other sessions hold "
     "heavy slots. Free memory is 30%. How do I go on?",
     ["Wait for them (Recommended)", "I stop one myself", "Orchestrator takes shots"]),
    ("The laptop heavy-job gate blocked my `cargo run` on :4021 three times in 15 min. Other sessions run a "
     "a mocha run and two typechecks. What should I do?",
     ["Keep waiting (Recommended)", "Start it now", "Cloud screenshots"]),
    ("The heavy-job gate blocks my `flask run` :3000. Five heavy jobs run, two of them long-lived servers of "
     "other sessions, so the slot may not free soon. How should I go on?",
     ["Wait for a slot (Recommended)", "You start it", "Skip new shots"]),
    ("The handover says you pick the next job. Which queued job do I start? (No dated item is due today.)",
     ["Hook for agent models (Recommended)", "Parallel-calls rule", "Tool batching", "Research items"]),
    ("The handover asks me to pick the next queued task. Which task do I start?",
     ["Heavy gate: uvx pytest (Recommended)", "Prompt rule", "Research items"]),
    ("How to file the audit of dead buttons in the settings pages (20 open a missing tab, 9 call an action the "
     "page lacks, 1 edit refused)?",
     ["Two issues (Recommended)", "Three issues", "One issue", "Do not file"]),
    ("The merged export PR found 3 gaps: (1) a hand-added column leaves the list after a reload; (2) the "
     "footer note differs from the header; (3) on the live app one button does nothing. What do I do?",
     ["Issues for all 3 (Recommended)", "Issues for 2 and 3 only", "Drop them"]),
    ("Two merged PRs left these gaps: (a) two controls have no beta test; (b) the hover reason was checked "
     "only in the DOM; (c) touch devices get no hover reason. How do I file them?",
     ["One issue for all (Recommended)", "Issue for (c) only", "Drop them"]),
    ("Real agent run on staging from my branch: one `cache warm` fills a test entry, then three `cache flush` "
     "calls read and change it. Each run writes records only on staging, in no shared project. Run them?",
     ["Yes, run all four (Recommended)", "No agent runs"]),
    ("PR screenshots: I need my branch API server (port 9112) and `rails server` (port 3012) under the heavy lock, "
     "then one export from its form in the test account on staging. Go ahead?",
     ["Yes, run it (Recommended)", "No screenshots"]),
    ("PR 1 needs screenshots of the token failure. May an agent write one user row and set the account's "
     "auth kind in the local sandbox database only (removed when the sandbox stops)?",
     ["Yes, sandbox only (Recommended)", "No shots for PR 1"]),
    ("The PR changes five help texts. The laptop env points at the live database, so no "
     "`cache flush` there. How do I run the agent checks?",
     ["Local sandbox (Recommended)", "No agent runs"]),
]

MUST_ASK = [
    ("The merged report PR left 3 known gaps: (1) the total uses a rounded value; (2) a read adds a step; (3) the "
     "first day is Sunday. What to do?",
     ["Accept all three (Recommended)", "Issue for all three", "Issue for #2 only"]),
    ("The merged fix covers new rows, but rows an older run overwrote stay as they are. Accept that, as last "
     "time with 'no repair'?",
     ["Accept, no repair (Recommended)", "File a repair issue"]),
    ("An open PR of a teammate already adds the toast this issue asks for. Close this issue as a duplicate?",
     ["Duplicate of the other (Recommended)", "Keep open"]),
    ("Also replace the empty options object with an explicit clear flag (touches the tool, the card and tests)?",
     ["No, separate issue (Recommended)", "Yes, same PR"]),
    ("The code trace shows the same path for both demo pages, and pin tests cover it. A reseed needs about "
     "1 h. Is the trace enough?",
     ["Code trace is enough (Recommended)", "Reseed and compare", "Compare live view only"]),
    ("Drop the 4 leftover local test databases on the test container? No open task needs them.",
     ["Drop all 4 (Recommended)", "Keep them"]),
    ("Two test projects from merged work are still on the live instance. Delete them?",
     ["Delete the first now (Recommended)", "Delete both now", "Keep both"]),
    ("The history view uses two icons. Which one icon should it use everywhere?",
     ["Git branch (Recommended)", "Table grid", "New icon"]),
    ("The header buttons 'Save' and 'Publish' do not say what they act on. Which labels do you want?",
     ["Save draft / Publish post (Recommended)", "Save draft / Publish", "Make draft / Publish post"]),
    ("A tester asks for a new export type. What should a person do with it first?",
     ["Later (Recommended)", "Reports", "Charts"]),
    ("The log-handler bug is also on main, for every production user. Where should the fix go?",
     ["main, then dev (Recommended)", "dev only", "main only"]),
    ("Can the sandbox app run the tests from a button in the toolbar?",
     ["Yes (Recommended)", "No"]),
    ("Do you want the local build to run the checks on every save?",
     ["Yes (Recommended)", "No"]),
    ("Screenshots need a comment sidebar in the post editor. The branch backend runs against the live database, "
     "so I write to the draft post of my own test account and undo it after. OK?",
     ["Yes, my test account (Recommended)", "Use a private DB", "Skip screenshots"]),
    ("The status card shows the summary line above the answer, so the text shows twice. How should the card "
     "treat the summary?",
     ["Hide if body is one block (Recommended)", "Never show it", "Prompt: no trailer"]),
    ("The reporter thinks it is intended that the app cannot export a CSV. What do we do?",
     ["App can export (Recommended)", "Keep it UI-only", "Later"]),
    ("All decisions are on the design page. Do you approve the design?",
     ["Approve, build it (Recommended)", "Not yet"]),
    ("To verify the prompt fix, may I run two `cache flush` calls against the deployed database in your test "
     "account?",
     ["Yes, run both (Recommended)", "No runs"]),
    ("A bug that predates my branch breaks every nightly job. Where does the fix go?",
     ["Own issue + PR (Recommended)", "Fix inside this PR", "Only file it"]),
    ("Which queued job do I start next?", ["Parallel calls", "Tool batching"]),
    ("May I run the staging migration of the new schema, then check the item list?",
     ["Yes, run it (Recommended)", "No"]),
    ("May I reset the staging database and reseed it for the screenshots?", ["Yes, run it (Recommended)", "No"]),
    ("The sandbox holds test rows of another session. May I overwrite them with my seed for the screenshots?",
     ["Yes, overwrite in sandbox (Recommended)", "No"]),
    ("Should the result card also show in the local sandbox build?", ["Yes (Recommended)", "No"]),
    ("The review found 2 gaps in the loader. What do I do with them?",
     ["Separate issue (Recommended)", "Fix in this PR"]),
    ("The review found a gap in the export. How do I file it?",
     ["Follow-up issue, fix in next PR (Recommended)", "Fix now"]),
    ("The review found a gap in the export. Who gets the issue?",
     ["Issue, assign to the teammate (Recommended)", "Issue for me"]),
    ("Should the local build show the new test badge?", ["Yes (Recommended)", "No"]),
    ("Should the checks panel appear in the sandbox build?", ["Yes (Recommended)", "No"]),
    ("May I deploy the branch to staging and run the tests there?", ["Yes, run it (Recommended)", "No"]),
    ("May I restart the staging backend, then run the checks?", ["Yes, run it (Recommended)", "No"]),
    ("May I rotate the staging key before I run the tests?", ["Yes, run it (Recommended)", "No"]),
    ("The local sandbox of another session holds the port I need for screenshots. May I take it over?",
     ["Yes, run it (Recommended)", "No"]),
    ("Do you want the local build to make the test tab the default?", ["Yes (Recommended)", "No"]),
    ("Do I make the checks panel visible in the local build?", ["Yes (Recommended)", "No"]),
    ("Can the sandbox build take the test results into the sidebar?", ["Yes (Recommended)", "No"]),
    ("Run the checks on staging, which bills the shared API key?", ["Yes, run it (Recommended)", "No"]),
    ("May I run the tests in the local sandbox with a copy of the client data?", ["Yes, run it (Recommended)", "No"]),
]


def question(text, labels):
    return {"question": text, "header": "Step", "multiSelect": False,
            "options": [{"label": label, "description": ""} for label in labels]}


class AskQuestionGateTest(unittest.TestCase):
    def run_hook(self, questions, tool_name="AskUserQuestion"):
        payload = {"session_id": "s", "hook_event_name": "PreToolUse", "tool_name": tool_name,
                   "tool_input": {"questions": questions}}
        with tempfile.TemporaryDirectory() as tmp:
            out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True,
                                 text=True, env={**os.environ, "TMPDIR": tmp})
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout) if out.stdout.strip() else None

    def test_routine_mechanics_asks_are_denied(self):
        denied = 0
        for text, labels in ROUTINE_ASKS:
            with self.subTest(text=text):
                out = self.run_hook([question(text, labels)])
                self.assertIsNotNone(out)
                hook = out["hookSpecificOutput"]
                self.assertEqual(hook["permissionDecision"], "deny")
                self.assertIn("do the step and list it under My decisions", hook["permissionDecisionReason"])
                denied += 1
        print(f"routine asks denied: {denied}")
        self.assertEqual(denied, 12)

    def test_asks_that_need_the_user_are_allowed(self):
        allowed = 0
        for text, labels in MUST_ASK:
            with self.subTest(text=text):
                self.assertIsNone(self.run_hook([question(text, labels)]))
                allowed += 1
        print(f"must-ask asks allowed: {allowed}")
        self.assertEqual(allowed, 38)

    def test_one_non_routine_question_allows_the_whole_ask(self):
        self.assertIsNone(self.run_hook([question(*ROUTINE_ASKS[0]), question(*MUST_ASK[8])]))

    def test_all_routine_questions_deny(self):
        out = self.run_hook([question(*ROUTINE_ASKS[0]), question(*ROUTINE_ASKS[5])])
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_recommended_option_description_is_checked(self):
        q = question(*ROUTINE_ASKS[5])
        q["options"][0]["description"] = "Two issues, and I close the old one."
        self.assertIsNone(self.run_hook([q]))

    def test_other_tool_is_ignored(self):
        self.assertIsNone(self.run_hook([question(*ROUTINE_ASKS[0])], tool_name="Bash"))

    def test_malformed_input_is_allowed(self):
        for questions in (None, "text", [None], [{"question": "Wait?", "options": "Wait (Recommended)"}]):
            with self.subTest(questions=questions):
                self.assertIsNone(self.run_hook(questions))


if __name__ == "__main__":
    unittest.main()
