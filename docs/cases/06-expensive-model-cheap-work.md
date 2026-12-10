# Case 6: An expensive model for cheap work

## Failure

The main session started helper agents on an expensive model (such as opus) for cheap work.
Examples are a PR description, a rebase of a stack, a browser check or a simple code search.
A helper agent that inherits the session model also runs on that model.
A second failure came with the first: a brief that gave the helper no limit on the size of its final message.

## Why it looked like success

The helper agent finished the work and gave a correct result.
A stronger model does not make cheap work fail, so no error appeared.
The only difference was cost, and nobody reads cost at the moment of the call.

## Rule

Choose the model of each helper agent by its work.
Explore and search work takes haiku or sonnet. A PR description takes haiku or sonnet. A git chore takes sonnet.
An implementer takes sonnet, or opus for a hard task.
Every brief limits the final message to about 200 words.
The rule text is in [CLAUDE.md](../../CLAUDE.md), in the section "Subagents", including the paragraph "Hand-back size".

## Enforced by

[`hooks/agent_model_gate.py`](../../hooks/agent_model_gate.py). It runs before an Agent call.

- It denies a brief that sets no limit on the final message. A readable file named in the brief can set the limit.
- It reads the description and finds a cheap role. It acts only when the model is one of the most expensive models, or inherited from such a session.
- For a git chore or a browser task outside auto mode, it sets model sonnet in the call.
- In other cases it denies the first call with the recommended model. The same call sent again passes.
- Work that needs judgement (review, design, conflict) passes.
- A brief that reads as implementation work (for example a description that starts with "implement" or "fix") gets its own deny on an expensive model. The deny recommends sonnet for a straightforward task. The same call sent again passes.

## Proven by

Tests in [`hooks/test_agent_model_gate.py`](../../hooks/test_agent_model_gate.py):

- `test_opus_for_cheap_role_is_denied_with_role_and_model`
- `test_same_call_again_passes`
- `test_work_that_needs_judgement_passes`
- `test_omitted_model_on_general_purpose_inherits_and_is_denied`
- `test_brief_without_a_final_message_limit_is_denied`
- `test_missing_limit_is_denied_every_time`
- `test_clear_cheap_role_outside_auto_mode_gets_sonnet_set`

```python
def test_same_call_again_passes(state):
    reason(call(state, "Rebase stack onto main", model="opus"))
    assert call(state, "Rebase stack onto main", model="opus") == ""


# ...
def test_missing_limit_is_denied_every_time(state):
    reason(limit_call(state, "Do the work."))
    reason(limit_call(state, "Do the work."))
```

## Limits

- The gate reads the description with word patterns. A cheap task with a vague description passes.
- The model check is a speed bump. The same call sent again passes, so the agent can keep opus on purpose.
- The limit check looks for a number with a size unit or a known phrase. It does not check that the agent obeys the limit.
- A fork and a defined agent type with no model are not checked for the model.
- It fails open on any error.
