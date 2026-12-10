"""HOOK_DEADLINE: a gate with side effects skips them after the deadline that the hook server sets."""
import importlib
import json
import os
import sys
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import hooklib  # noqa: E402
import heavy_job_gate  # noqa: E402
from test_gates_handle_b3 import CAP_FLAGS, payload, queue_home  # noqa: E402,F401
from test_gates_handle_b2 import agent_call, assistant, ask, pre, prompt_submit, write  # noqa: E402

spec = importlib.util.spec_from_file_location("skill_gate_deadline_under_test", os.path.join(HERE, "skill-gate.py"))
skill_gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(skill_gate)


def past():
    return {hooklib.DEADLINE: time.monotonic() - 1}


def files(folder):
    return sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file())


def test_past_deadline():
    assert hooklib.past_deadline({}) is False
    assert hooklib.past_deadline({hooklib.DEADLINE: time.monotonic() + 60}) is False
    assert hooklib.past_deadline(past()) is True


def test_heavy_job_gate_adds_no_queue_entry_after_the_deadline(queue_home, tmp_path):
    command = "pytest tests " + CAP_FLAGS
    assert heavy_job_gate.handle(payload(command, str(tmp_path)), past()) is None
    jobs = json.loads((queue_home / "state.json").read_text())["jobs"] if (queue_home / "state.json").exists() else []
    assert jobs == []
    out = heavy_job_gate.handle(payload(command, str(tmp_path)), {hooklib.DEADLINE: time.monotonic() + 60})
    assert "updatedInput" in out["hookSpecificOutput"]
    assert len(json.loads((queue_home / "state.json").read_text())["jobs"]) == 1


def test_heavy_job_gate_takes_no_server_lease_after_the_deadline(queue_home, tmp_path):
    out = heavy_job_gate.handle(payload("uvicorn app:app", str(tmp_path)), past())
    assert out is None
    jobs = json.loads((queue_home / "state.json").read_text())["jobs"] if (queue_home / "state.json").exists() else []
    assert jobs == []


def test_ci_poll_gate_writes_no_state_after_the_deadline(tmp_path, monkeypatch):
    for key in ("CI_POLL_GATE_STATE_DIR", "CI_POLL_GATE_NOW"):
        monkeypatch.delenv(key, raising=False)
    gate = importlib.import_module("ci_poll_gate")
    call = pre("Bash", {"command": "gh pr checks 12", "description": "d"})
    assert gate.handle(call, dict(past(), TMPDIR=str(tmp_path))) is None
    assert [f for f in files(tmp_path) if f.endswith(".json")] == []
    gate.handle(call, {"TMPDIR": str(tmp_path)})
    assert [f for f in files(tmp_path) if f.endswith(".json")] == ["ci_poll_gate/s1.json"]


def test_context_handover_hint_writes_no_state_after_the_deadline(tmp_path, monkeypatch):
    monkeypatch.delenv("CONTEXT_HINT_STATE", raising=False)
    gate = importlib.import_module("context_handover_hint")
    transcript = write(tmp_path / "t.jsonl", assistant(350_000))
    state = tmp_path / "state"
    assert gate.handle(prompt_submit(transcript), dict(past(), TMPDIR=str(state))) is None
    assert files(state) == []
    assert gate.handle(prompt_submit(transcript), {"TMPDIR": str(state)}) is not None
    assert files(state) == ["claude-context-hint/s1"]


def test_agent_model_gate_records_no_call_after_the_deadline(tmp_path, monkeypatch):
    monkeypatch.delenv("AGENT_MODEL_GATE_STATE_DIR", raising=False)
    gate = importlib.import_module("agent_model_gate")
    call = agent_call("Find point label style code")
    assert gate.handle(call, dict(past(), TMPDIR=str(tmp_path))) is None
    assert [f for f in files(tmp_path) if f.endswith(".json")] == []
    assert gate.handle(call, {"TMPDIR": str(tmp_path)})["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_stop_ask_gate_logs_nothing_after_the_deadline(tmp_path):
    gate = importlib.import_module("stop_ask_gate")
    gate.handle(pre("AskUserQuestion", ask("Delete it", "Delete the old table?")), dict(past(), TMPDIR=str(tmp_path)))
    assert files(tmp_path) == []
    gate.handle(pre("AskUserQuestion", ask("Delete it", "Delete the old table?")), {"TMPDIR": str(tmp_path)})
    assert files(tmp_path) == ["claude-stop-ask/log"]


@pytest.mark.parametrize("event", ["PostToolUse", "PreToolUse", "UserPromptSubmit"])
def test_skill_gate_saves_no_state_after_the_deadline(tmp_path, monkeypatch, event):
    monkeypatch.delenv("SKILL_GATE_STATE", raising=False)
    if event == "UserPromptSubmit":
        call = {"cwd": "/tmp", "hook_event_name": event, "prompt": "hello", "session_id": "s1",
                "transcript_path": os.devnull}
    else:
        call = pre("Skill", {"skill": "verifying-work"}) if event == "PostToolUse" else \
            pre("Edit", {"file_path": "/tmp/x.py", "old_string": "a", "new_string": "b"})
        call["hook_event_name"] = event
    skill_gate.handle(call, dict(past(), TMPDIR=str(tmp_path)))
    assert [f for f in files(tmp_path) if f.endswith(".json")] == []
    skill_gate.handle(call, {"TMPDIR": str(tmp_path)})
    assert [f for f in files(tmp_path) if f.endswith(".json")] != []


def test_skill_gate_time_limit():
    assert skill_gate.TIME_LIMIT == 7


def test_subprocess_deny_gates_get_6_seconds():
    import conflict_marker_gate
    import heavy_job_gate
    assert (conflict_marker_gate.TIME_LIMIT, heavy_job_gate.TIME_LIMIT) == (6, 6)
