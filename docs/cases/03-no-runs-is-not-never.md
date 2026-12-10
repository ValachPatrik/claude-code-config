# Case 3: "No runs" is not "never deployed"

## Failure

A query for the runs of a reusable CI workflow returned zero rows. Read plainly, the answer said the service was never deployed.

A reusable workflow runs as a job inside its caller. It never has runs of its own, so an empty list proved nothing. The session nearly gave a false history in a report.

## Why it looked like success

- The query worked. It returned a clean, empty result with no error.
- An empty result matches a simple story: "nothing happened".
- Only a second mechanism could show the real history, for example the runs of the caller.

## Rule

An empty result needs a second, independent check before it becomes a claim. A guess that no check supports stays labelled "Not checked:".

The rule text is in:

- [CLAUDE.md](../../CLAUDE.md), group "Claims": a guess stays labelled "Not checked:".
- [skills/verifying-work/SKILL.md](../../skills/verifying-work/SKILL.md), group "Shell commands and absence": a reusable workflow has no runs of its own.
- [skills/verifying-work/shell-and-absence.md](../../skills/verifying-work/shell-and-absence.md).

## Enforced by

[`hooks/guess_claim_gate.py`](../../hooks/guess_claim_gate.py), a Stop hook.

- It scans the last message for hedge words such as "probably", "most likely", "I think" and "should work".
- It ignores code spans, code blocks and quoted text.
- It lets a line pass when the line has "Not checked" or "Unverified".
- It blocks once. The second stop passes.

## Proven by

Tests in [`hooks/test_guess_claim_gate.py`](../../hooks/test_guess_claim_gate.py):

- `test_probably_flaky_is_blocked`
- `test_each_guess_word_is_blocked`
- `test_checked_claim_passes`
- `test_guess_inside_code_or_quote_passes`
- `test_labelled_guess_passes`
- `test_second_stop_passes`

```python
    def test_each_guess_word_is_blocked(self):
        cases = ["Most likely another server wrote the cookie.", "I think it is unstable under load.",
                 "The fix should work now.", "It seems to come from the seed.", "ABC-99: likely a duplicate."]
        for text in cases:
            self.assertIsNotNone(self.run_hook(text), text)
        print(f"checked {len(cases)} cases")

    # ...
    def test_labelled_guess_passes(self):
        self.assertIsNone(self.run_hook("Not checked: the laptop probably slept; the job log would show it."))
```

## Limits

- The hook catches hedge words in an unchecked claim. It does not catch the empty query.
- A false claim in confident words, such as "the service was never deployed", passes the hook.
- The hook checks words, not truth. A hedge word can pass in a quote or a code span, and a guess can use other words.
- The second half of the rule, "check a second way before you claim absence", stays a rule in the skill text.
- The case is a near miss. The session did not send the false history.
