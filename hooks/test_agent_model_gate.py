import json
import os
import subprocess
import sys

import pytest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "agent_model_gate.py")


@pytest.fixture
def state(tmp_path):
    return str(tmp_path)


def call(state, description, model=None, subagent_type="general-purpose", session="s1", tool="Agent", prompt="Do it. Final message at most 200 words.", **extra):
    tool_input = {"description": description, "prompt": prompt}
    if model is not None:
        tool_input["model"] = model
    if subagent_type is not None:
        tool_input["subagent_type"] = subagent_type
    payload = {"tool_name": tool, "session_id": session, "tool_input": tool_input, **extra}
    env = dict(os.environ, AGENT_MODEL_GATE_STATE_DIR=state)
    out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True, env=env)
    assert out.returncode == 0, out.stderr
    return out.stdout


def reason(stdout):
    data = json.loads(stdout)["hookSpecificOutput"]
    assert data["hookEventName"] == "PreToolUse"
    assert data["permissionDecision"] == "deny"
    return data["permissionDecisionReason"]


@pytest.mark.parametrize("description,role,recommended", [
    ("Write ABC-1 PR description", "PR description", "haiku"),
    ("Update nine stack PR bodies", "PR description", "haiku"),
    ("Rebase stack onto new main", "git chore", "sonnet"),
    ("Cherry-pick task 4 onto the tip", "git chore", "sonnet"),
    ("Restack the ABC-2 stack", "git chore", "sonnet"),
    ("Upload PR screenshots via Chrome", "browser", "sonnet"),
    ("ABC-3 stress tests in browser", "browser", "sonnet"),
    ("Find chart label style code", "explore", "haiku"),
    ("ABC-5: find label code", "explore", "haiku"),
    ("Look for the CSV readers", "explore", "haiku"),
    ("Write PR #123 description", "PR description", "haiku"),
    ("PR 1 description", "PR description", "haiku"),
    ("Write footer-fixes PR description", "PR description", "haiku"),
    ("Open the draft PR stack", "git chore", "sonnet"),
    ("Upload screenshots into PR descriptions", "browser", "sonnet"),
])
def test_opus_for_cheap_role_is_denied_with_role_and_model(state, description, role, recommended):
    text = reason(call(state, description, model="opus"))
    assert role in text
    assert f'model "{recommended}"' in text
    assert description in text


def test_fable_is_denied_like_opus(state):
    assert "git chore" in reason(call(state, "Rebase stack onto main", model="fable"))


def test_explore_type_with_opus_is_denied_whatever_the_description(state):
    assert "explore" in reason(call(state, "Research libraries for 13 packages", model="opus", subagent_type="Explore"))


@pytest.mark.parametrize("model", ["sonnet", "haiku"])
def test_cheap_model_passes(state, model):
    assert call(state, "Rebase stack onto main", model=model) == ""
    assert os.listdir(state) == []


@pytest.mark.parametrize("description", [
    "Task 11c frontend stress fixes",
    "Review PR screenshots task",
    "Adversary on the rebase logic",
    "Design review of the stack page",
    "Resolve rebase conflicts on parser-fn",
    "Rebase onto main, reconcile overlap",
    "Find why the PDF export misses CSV columns",
    "Trace lost error key",
    "Sidebar item list editing",
    "Badges and list item z-order",
])
def test_work_that_needs_judgement_passes(state, description):
    assert call(state, description, model="opus") == ""


def test_unknown_role_passes(state):
    assert call(state, "Batch run for acme", model="opus") == ""


def test_same_call_again_passes(state):
    reason(call(state, "Rebase stack onto main", model="opus"))
    assert call(state, "Rebase stack onto main", model="opus") == ""


def test_other_description_is_denied_after_one_override(state):
    reason(call(state, "Rebase stack onto main", model="opus"))
    assert call(state, "Rebase stack onto main", model="opus") == ""
    reason(call(state, "Rebase grid branch on main", model="opus"))


def test_override_holds_only_in_its_session(state):
    reason(call(state, "Rebase stack onto main", model="opus", session="a"))
    reason(call(state, "Rebase stack onto main", model="opus", session="b"))


def test_omitted_model_on_general_purpose_inherits_and_is_denied(state):
    assert 'model "sonnet"' in reason(call(state, "Rebase stack onto main"))


def test_omitted_model_without_type_is_denied(state):
    assert "git chore" in reason(call(state, "Rebase stack onto main", subagent_type=None))


def test_omitted_model_on_defined_agent_type_passes(state):
    assert call(state, "Find style docs", subagent_type="Explore") == ""
    assert call(state, "Find style docs", subagent_type="code-explorer") == ""


def test_omitted_model_inside_a_subagent_passes(state):
    assert call(state, "Rebase stack onto main", agent_id="a1", agent_type="general-purpose") == ""


def test_explicit_opus_inside_a_subagent_is_denied(state):
    reason(call(state, "Rebase stack onto main", model="opus", agent_id="a1", agent_type="general-purpose"))


def test_fork_passes(state):
    assert call(state, "Find point label code", model="opus", subagent_type="fork") == ""


def test_other_tool_passes(state):
    assert call(state, "Rebase stack onto main", model="opus", tool="Bash") == ""


@pytest.mark.parametrize("payload", ["not json", "[]", '{"tool_name": "Agent", "tool_input": "x"}',
                                     '{"tool_name": "Agent", "tool_input": {"model": "opus"}}'])
def test_bad_input_passes(state, payload):
    env = dict(os.environ, AGENT_MODEL_GATE_STATE_DIR=state)
    out = subprocess.run([sys.executable, HOOK], input=payload, capture_output=True, text=True, env=env)
    assert out.returncode == 0 and out.stdout == ""


def test_fixture_is_not_a_fix(state):
    reason(call(state, "Find fixture files for tests", model="opus"))


@pytest.mark.parametrize("model", ["Opus", "claude-opus-5-5", "opus[1m]", "claude-fable-5-2"])
def test_other_spellings_of_expensive_models_are_denied(state, model):
    reason(call(state, "Rebase stack onto main", model=model))


def test_resend_with_inherited_model_made_explicit_passes(state):
    text = reason(call(state, "Rebase stack onto main"))
    assert "(" not in text.split("not ", 1)[1].split(".", 1)[0]
    assert call(state, "Rebase stack onto main", model="opus") == ""


def test_resend_without_type_passes(state):
    reason(call(state, "Rebase stack onto main", model="opus"))
    assert call(state, "Rebase stack onto main", model="opus", subagent_type=None) == ""


def test_override_holds_only_for_its_prompt(state):
    reason(call(state, "Write PR description", model="opus", prompt="PR 1. At most 200 words."))
    assert call(state, "Write PR description", model="opus", prompt="PR 1. At most 200 words.") == ""
    reason(call(state, "Write PR description", model="opus", prompt="PR 2. At most 200 words."))


@pytest.mark.parametrize("description,hint", [
    ("Write PR description", '"sonnet" for a PR over about 100 diff lines'),
    ("Find label code", '"sonnet" for a wide sweep'),
])
def test_message_names_the_larger_case(state, description, hint):
    assert hint in reason(call(state, description, model="opus"))


def transcript(tmp_path, model):
    path = tmp_path / "t.jsonl"
    lines = [{"type": "user", "message": {"content": "hi"}},
             {"type": "assistant", "message": {"model": model, "content": []}}]
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n")
    return str(path)


def test_inherited_sonnet_passes(state, tmp_path):
    assert call(state, "Rebase stack onto main", transcript_path=transcript(tmp_path, "claude-sonnet-5-5")) == ""


def test_inherited_opus_from_transcript_is_denied(state, tmp_path):
    reason(call(state, "Rebase stack onto main", transcript_path=transcript(tmp_path, "claude-opus-5-5")))


def test_missing_transcript_assumes_opus(state, tmp_path):
    reason(call(state, "Rebase stack onto main", transcript_path=str(tmp_path / "missing.jsonl")))


def test_parallel_calls_keep_every_override(state):
    descriptions = [f"Rebase branch {i} onto main" for i in range(30)]
    env = dict(os.environ, AGENT_MODEL_GATE_STATE_DIR=state)
    procs = [subprocess.Popen([sys.executable, HOOK], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env)
             for _ in descriptions]
    for proc, description in zip(procs, descriptions):
        proc.stdin.write(json.dumps({"tool_name": "Agent", "session_id": "s1", "tool_input": {
            "description": description, "prompt": "Do it. Final message at most 200 words.", "model": "opus"}}))
        proc.stdin.close()
    outputs = [proc.stdout.read() for proc in procs]
    for proc in procs:
        proc.wait()
    assert sum(1 for out in outputs if out) == 30
    for description in descriptions:
        assert call(state, description, model="opus") == ""


def test_broken_state_file_still_denies(state):
    with open(os.path.join(state, "s1.json"), "w") as handle:
        handle.write("{broken")
    reason(call(state, "Rebase stack onto main", model="opus"))


def rewrite(stdout):
    data = json.loads(stdout)["hookSpecificOutput"]
    assert data["hookEventName"] == "PreToolUse"
    assert "permissionDecision" not in data
    return data["updatedInput"], data["additionalContext"]


# Descriptions below are copied from real Agent calls, for example
# a session transcript under ~/.claude/projects/
@pytest.mark.parametrize("description,role", [
    ("Upload PR screenshots via Chrome", "browser"),
    ("Retake 12 dashboard screenshots", "browser"),
    ("Restack the ABC-2 stack", "git chore"),
    ("Cherry-pick task 4 onto the tip", "git chore"),
])
@pytest.mark.parametrize("mode", ["default", "acceptEdits", "bypassPermissions", "plan"])
def test_clear_cheap_role_outside_auto_mode_gets_sonnet_set(state, description, role, mode):
    updated, note = rewrite(call(state, description, model="opus", prompt="the brief. At most 200 words.", permission_mode=mode))
    assert updated == {"description": description, "prompt": "the brief. At most 200 words.", "subagent_type": "general-purpose",
                       "model": "sonnet"}
    assert role in note and '"sonnet"' in note and "opus" in note


def test_rewrite_sets_model_on_an_inherited_call(state):
    updated, note = rewrite(call(state, "Retake 12 dashboard screenshots", permission_mode="default"))
    assert updated["model"] == "sonnet" and "opus" in note


def test_rewrite_repeats_and_records_no_state(state):
    for _ in range(2):
        rewrite(call(state, "Retake 12 dashboard screenshots", model="opus", permission_mode="default"))
    assert [name for name in os.listdir(state) if not name.endswith(".lock")] == []


@pytest.mark.parametrize("mode", ["auto", None])
def test_clear_cheap_role_in_auto_or_unknown_mode_is_denied_once(state, mode):
    extra = {"permission_mode": mode} if mode else {}
    assert 'model "sonnet"' in reason(call(state, "Retake 12 dashboard screenshots", model="opus", **extra))
    assert call(state, "Retake 12 dashboard screenshots", model="opus", **extra) == ""


@pytest.mark.parametrize("description", ["Write ABC-4 PR description", "Find chart label style code"])
def test_role_with_a_size_choice_is_denied_also_outside_auto_mode(state, description):
    reason(call(state, description, model="opus", permission_mode="default"))


@pytest.mark.parametrize("description", [
    "Implement Task 2: long names",
    "Implement T3 loader error audit",
    "Implement final-review fix wave",
    "Fix two Sidebar review findings",
    "Fix wave: final review findings",
    "Task 61 docs implementer",
])
@pytest.mark.parametrize("model", ["opus", "fable", None])
def test_implementer_on_opus_is_denied_once(state, description, model):
    text = reason(call(state, description, model=model, permission_mode="default"))
    assert "sonnet for a straightforward, well-specified task" in text
    assert "opus for a hard task or one that needs design decisions" in text
    assert "unchanged" in text and description in text
    assert call(state, description, model=model, permission_mode="default") == ""


@pytest.mark.parametrize("model", ["sonnet", "haiku"])
def test_implementer_on_cheap_model_passes(state, model):
    assert call(state, "Implement Task 2: long names", model=model) == ""


def test_implementer_on_inherited_sonnet_passes(state, tmp_path):
    assert call(state, "Implement Task 2: long names",
                transcript_path=transcript(tmp_path, "claude-sonnet-5-5")) == ""


@pytest.mark.parametrize("description", [
    "Re-review Task A fix rounds",
    "Adversarial review of dark theme fix",
    "Adversary: break chart edit",
    "Design review of the 20 Nov changes",
    "Write the one-PR implementation plan",
])
def test_review_adversary_and_design_on_opus_pass(state, description):
    assert call(state, description, model="opus", permission_mode="default") == ""


def test_implementer_wording_on_a_reviewer_type_passes(state):
    assert call(state, "Fix two Sidebar review findings", model="opus", subagent_type="code-reviewer") == ""


def test_message_names_the_subagents_section(state):
    assert '"Subagents"' in reason(call(state, "Rebase stack onto main", model="opus"))


@pytest.mark.parametrize("description", [
    "Review Task 3 implementer report",
    "Adversary on the implementer diff",
    "Spec check of Task 2 implementer",
    "Implementation review of Task 3",
    "Implementation blueprint",
])
def test_review_naming_the_implementer_passes(state, description):
    assert call(state, description, model="opus", permission_mode="default") == ""


@pytest.mark.parametrize("subagent_type", ["Plan", "code-architect"])
def test_implementer_wording_on_a_planning_type_passes(state, subagent_type):
    assert call(state, "Implement Task 2: long names", model="opus", subagent_type=subagent_type) == ""


@pytest.mark.parametrize("description", [
    "ABC-4: Fix the label",
    "Task 3: Implement loader",
    "Task 9 fix round 1",
    "Final fix wave",
    "PR4: fix loader",
])
def test_implementer_with_a_prefix_or_fix_round_is_denied(state, description):
    assert "unchanged" in reason(call(state, description, model="opus"))


def test_implementer_in_auto_mode_is_denied_once(state):
    reason(call(state, "Implement Task 2: long names", model="opus", permission_mode="auto"))
    assert call(state, "Implement Task 2: long names", model="opus", permission_mode="auto") == ""


def test_rewrite_on_fable_names_fable(state):
    updated, note = rewrite(call(state, "Retake 12 dashboard screenshots", model="fable", permission_mode="default"))
    assert updated["model"] == "sonnet" and "fable" in note


def test_rewrite_keeps_every_other_field(state):
    tool_input = {"description": "Retake 12 dashboard screenshots", "prompt": "x. At most 200 words.", "model": "opus",
                  "subagent_type": "general-purpose", "run_in_background": True, "isolation": "worktree"}
    payload = {"tool_name": "Agent", "session_id": "s1", "permission_mode": "default", "tool_input": tool_input}
    env = dict(os.environ, AGENT_MODEL_GATE_STATE_DIR=state)
    out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True, env=env)
    updated, _ = rewrite(out.stdout)
    assert updated == {**tool_input, "model": "sonnet"}


@pytest.mark.parametrize("mode", ["Auto", "", "someNewMode"])
def test_unknown_or_auto_spelling_is_denied_not_rewritten(state, mode):
    reason(call(state, "Retake 12 dashboard screenshots", model="opus", permission_mode=mode))


def limit_call(state, prompt, subagent_type="general-purpose"):
    return call(state, "Implement the thing", model="sonnet", subagent_type=subagent_type, prompt=prompt)


@pytest.mark.parametrize("prompt", [
    "Do the work. Report the result.",
    "Implement Task 3 and say what you did.",
    "x",
])
def test_brief_without_a_final_message_limit_is_denied(state, prompt):
    text = reason(limit_call(state, prompt))
    assert "200 words" in text
    assert "final message" in text


def test_missing_limit_is_denied_every_time(state):
    reason(limit_call(state, "Do the work."))
    reason(limit_call(state, "Do the work."))


@pytest.mark.parametrize("prompt", [
    "Final message: at most 200 words.",
    "Keep the final message under 150 words.",
    "Final message \u2264200 words.",
    "Return a 200-word summary.",
    "Then hand back ONCE, under 40 lines: Status.",
    "Budget 300 words; lists and tables count.",
    "Final message: one line with the file path.",
    "Reply with only the exact model ID, nothing else.",
    "## Report Format\nStatus: DONE",
    "### Spec Compliance\n- ok",
    "**Task quality:** Approved",
])
def test_brief_with_a_limit_or_a_skill_format_passes(state, prompt):
    assert limit_call(state, prompt) == ""


def test_fork_is_exempt_from_the_limit(state):
    assert limit_call(state, "Do the work.", subagent_type="fork") == ""


def test_non_string_prompt_passes(state):
    payload = {"tool_name": "Agent", "session_id": "s", "tool_input": {"description": "d", "prompt": None}}
    out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True)
    assert out.returncode == 0 and out.stdout == ""


def test_brief_that_names_a_file_with_the_limit_passes(state, tmp_path):
    rules = tmp_path / "common.md"
    rules.write_text("Rules.\nFinal message: at most 200 words.\n")
    assert limit_call(state, f"Read {rules} and follow it. Output file: {tmp_path}/pr1.md") == ""


def test_brief_that_names_a_template_with_the_limit_passes(state, tmp_path):
    template = tmp_path / "implementer-prompt.txt"
    template.write_text("## Report Format\nStatus: DONE\n")
    assert limit_call(state, f"Read the skill template {template} and use it.") == ""


def test_brief_that_names_a_file_without_the_limit_is_denied(state, tmp_path):
    rules = tmp_path / "common.md"
    rules.write_text("Rules. Write tests.\n")
    reason(limit_call(state, f"Read {rules} and follow it."))


def test_brief_that_names_an_unreadable_file_is_denied(state, tmp_path):
    reason(limit_call(state, f"Read {tmp_path}/missing.md and follow it."))
