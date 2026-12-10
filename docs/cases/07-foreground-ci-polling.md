# Case 7: Polling CI in the foreground

## Failure

After a push, the agent checked CI with `gh pr checks <n>` in the foreground, again and again.
It also ran `gh pr checks <n> --watch` in the foreground, which blocks the session until the run ends.
Each repeated check is a turn that spends time and context and gives little new information.

## Why it looked like success

Each check returned a true status. The agent was careful: it looked at CI before it claimed that work was ready.
The behavior looked like diligence.
The cost was in the turns and the blocked session, not in a wrong answer.

## Rule

Watch CI with one background call: run `gh pr checks <n> --watch` with `run_in_background`.
Read the result once when the call exits.
The rule text is in [CLAUDE.md](../../CLAUDE.md), in the group "Waits".

## Enforced by

[`hooks/ci_poll_gate.py`](../../hooks/ci_poll_gate.py). It runs before a Bash call in the main session.

- It parses the command, including chains, `bash -c` strings and wrappers such as `timeout` and `env`.
- It denies a foreground `gh pr checks` call with `--watch` or `-w`.
- It lets the first foreground check of a PR pass and records the time, keyed by the `-R` repository (if given) and the PR number.
- It denies a second foreground check of the same PR within 600 seconds.
- A call with `run_in_background` passes and records nothing. A helper agent is not checked.

## Proven by

Tests in [`hooks/test_ci_poll_gate.py`](../../hooks/test_ci_poll_gate.py):

- `test_foreground_watch_is_denied`
- `test_background_watch_passes_and_records_nothing`
- `test_first_foreground_check_passes_second_is_denied`
- `test_second_check_passes_after_600_seconds_and_resets`
- `test_second_check_inside_window_is_denied_just_before_600`
- `test_two_prs_both_pass`
- `test_watch_forms_are_denied`
- `test_same_number_in_two_repos_does_not_collide`

```python
def test_first_foreground_check_passes_second_is_denied(state):
    assert call(state, "gh pr checks 12", now=1000) == ""
    assert_denied(call(state, "gh pr checks 12", now=1100))


# ...
def test_second_check_passes_after_600_seconds_and_resets(state):
    assert call(state, "gh pr checks 12", now=1000) == ""
    assert call(state, "gh pr checks 12", now=1600) == ""
    assert_denied(call(state, "gh pr checks 12", now=1700))
```

## Limits

- The gate knows only `gh pr checks`. Other ways to poll, such as `gh run watch` or a `sleep` loop, pass.
- The window is per session and per PR. Two sessions do not share it.
- Without `-R`, the same PR number in two repositories shares one window.
- After 10 minutes a new foreground check passes. The gate limits the rate but does not forbid the check.
- A helper agent is exempt, so the gate does not cover polling inside a helper.
- It fails open on bad input or a corrupt state file.
- No measured impact is claimed here. The page describes the mechanism only.
