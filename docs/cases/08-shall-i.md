# Case 8: "Shall I…?" for a routine step

## Failure

At the end of a turn, the agent asked for leave to do a step that was already part of the agreed task.
Examples: "Shall I push and open the draft PR?" or "Want me to run the stress tests next?"
The user had to answer a question with an obvious answer. The task stopped until the user came back.

## Why it looked like success

The question sounded polite and careful. The agent had done the work and asked before the next step.
A user who is present can see this as good manners.
The cost is a stalled task and one more round trip for each routine step.

## Rule

Do not end a turn with a question about a step inside the agreed task. Do the step, then report it.
Ask only for a design decision, a production write, a delete, a push to a shared branch, or a send.
The rule text is in [CLAUDE.md](../../CLAUDE.md), in the paragraph "Close every gap without asking" and the list that follows it.

## Enforced by

[`hooks/stop_ask_gate.py`](../../hooks/stop_ask_gate.py). It has two entry points.

- At a stop, it takes the last paragraph of the last message. It blocks the stop when that paragraph ends with a question that asks for leave ("shall I", "want me to", "may I").
- It lets the question pass when the text names a real decision (production, delete, merge, send, design, migration) or a gap word (skip, defer, label, scope).
- It also blocks a recommendation such as "I recommend fixing it in this PR. OK?" when the step is routine.
- Before an `AskUserQuestion` call, it denies the ask when every recommended option is a routine default.
- It does nothing on a second stop in a row, or in a session that has no user attending.

## Proven by

Tests in [`hooks/test_stop_ask_gate.py`](../../hooks/test_stop_ask_gate.py):

- `test_routine_step_question_is_blocked`
- `test_want_me_to_is_blocked`
- `test_real_decisions_pass`
- `test_second_stop_passes`
- `test_recommended_routine_default_is_blocked`
- `test_recommended_gap_or_product_ask_passes`
- `test_stop_gate_skips_when_headless`

```python
    def test_routine_step_question_is_blocked(self):
        out = self.run_hook("Tests pass and the branch is ready.\n\nShall I push and open the draft PR?")
        self.assertEqual(out["decision"], "block")
        self.assertIn("Do the step", out["reason"])

    # ...
    def test_second_stop_passes(self):
        self.assertIsNone(self.run_hook("Shall I push?", active=True))
```

## Limits

- The gate matches words, not meaning. A routine step that uses a "real decision" word passes, and a real decision with odd wording may be blocked.
- It checks only the last paragraph, and only when that paragraph ends with a question mark.
- It blocks once. The second stop passes, so the agent can still end with the question.
- The words of the deny message tell the agent to do the step. The gate cannot make it do the step.
- It fails open on bad input.
