"""handle(payload, env) of the AskUserQuestion, Agent, Linear and prompt-hint gates, plus thread tests."""
import importlib
import json
import os
import sys
import threading

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

GATES = {
    "ask_question_reminder": ("open", False, False),
    "stop_ask_gate": ("open", True, False),
    "agent_model_gate": ("open", True, True),
    "linear_assignee_gate": ("open", False, False),
    "context_handover_hint": ("open", True, False),
    "long_message_hint": ("open", False, False),
}


def gate(name):
    return importlib.import_module(name)


def pre(tool, tool_input, session="s1", **extra):
    return {"cwd": "/tmp", "effort": {"level": "high"}, "hook_event_name": "PreToolUse",
            "permission_mode": "default", "prompt_id": "p1", "session_id": session, "tool_input": tool_input,
            "tool_name": tool, "tool_use_id": "toolu_1", "transcript_path": os.devnull, **extra}


def prompt_submit(transcript, session="s1", **extra):
    return {"cwd": "/tmp", "hook_event_name": "UserPromptSubmit", "permission_mode": "default",
            "prompt": "go on", "prompt_id": "p1", "session_id": session, "transcript_path": str(transcript), **extra}


def post_tool(transcript, session="s1", **extra):
    return {"cwd": "/tmp", "hook_event_name": "PostToolUse", "permission_mode": "default", "prompt_id": "p1",
            "session_id": session, "transcript_path": str(transcript), "tool_name": "Bash",
            "tool_input": {"command": "ls", "description": "d"}, "tool_response": {"stdout": "x", "stderr": ""},
            "tool_use_id": "toolu_1", "duration_ms": 12, **extra}


def decision(out):
    return out["hookSpecificOutput"]["permissionDecision"]


@pytest.mark.parametrize("name", GATES)
def test_constants(name):
    fail_mode, side_effects, rewrites = GATES[name]
    module = gate(name)
    assert (module.FAIL_MODE, module.SIDE_EFFECTS, module.REWRITES) == (fail_mode, side_effects, rewrites)
    assert callable(module.handle)


@pytest.mark.parametrize("name", GATES)
def test_empty_payload_gives_none(name, tmp_path):
    assert gate(name).handle({}, {"TMPDIR": str(tmp_path)}) is None


def test_ask_question_reminder():
    handle = gate("ask_question_reminder").handle
    out = handle(pre("AskUserQuestion", {"questions": []}), {})
    assert out["hookSpecificOutput"]["hookEventName"] == "PreToolUse"
    assert "Ask only what research cannot answer" in out["hookSpecificOutput"]["additionalContext"]
    assert handle(pre("Bash", {"command": "ls"}), {}) is None


def ask(label, question, description=""):
    return {"questions": [{"question": question, "header": "h", "multiSelect": False, "options": [
        {"label": label + " (Recommended)", "description": description}, {"label": "No", "description": "n"}]}]}


def test_stop_ask_gate_pretooluse_deny_and_allow(tmp_path):
    handle = gate("stop_ask_gate").handle
    env = {"TMPDIR": str(tmp_path)}
    routine = ask("Wait for the slot", "The heavy queue is full. Wait for the slot?")
    assert decision(handle(pre("AskUserQuestion", routine), env)) == "deny"
    real = ask("Delete it", "Delete the old table?")
    assert handle(pre("AskUserQuestion", real), env) is None
    assert (tmp_path / "claude-stop-ask" / "log").read_text().count("\n") == 2


def stop_payload(tmp_path, text, session="s1"):
    transcript = tmp_path / f"{session}.jsonl"
    transcript.write_text(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}) + "\n")
    return {"session_id": session, "transcript_path": str(transcript), "hook_event_name": "Stop",
            "stop_hook_active": False}


def test_stop_ask_gate_stop_path_through_handle(tmp_path):
    handle = gate("stop_ask_gate").handle
    env = {"TMPDIR": str(tmp_path)}
    out = handle(stop_payload(tmp_path, "Done.\n\nShall I push and open the draft PR?"), env)
    assert out["decision"] == "block"
    assert handle(stop_payload(tmp_path, "The PR is open."), env) is None


def test_stop_ask_gate_log_follows_env_tmpdir_per_call(tmp_path):
    handle = gate("stop_ask_gate").handle
    one, two = tmp_path / "one", tmp_path / "two"
    one.mkdir()
    two.mkdir()
    handle(pre("AskUserQuestion", {"questions": []}), {"TMPDIR": str(one)})
    handle(pre("AskUserQuestion", {"questions": []}), {"TMPDIR": str(two)})
    assert (one / "claude-stop-ask" / "log").exists() and (two / "claude-stop-ask" / "log").exists()


def agent_call(description="Rebase stack onto new main", model="opus", **extra):
    return pre("Agent", {"description": description, "prompt": "Do it. Final message at most 200 words.",
                         "subagent_type": "general-purpose", "model": model}, **extra)


def test_agent_model_gate_deny_then_pass(tmp_path, monkeypatch):
    monkeypatch.delenv("AGENT_MODEL_GATE_STATE_DIR", raising=False)
    handle = gate("agent_model_gate").handle
    env = {"TMPDIR": str(tmp_path)}
    call = agent_call("Find point label style code")
    assert "haiku" in handle(call, env)["hookSpecificOutput"]["permissionDecisionReason"]
    assert handle(call, env) is None
    assert os.path.isdir(tmp_path / "agent_model_gate")


def test_agent_model_gate_rewrite_in_default_mode(tmp_path, monkeypatch):
    monkeypatch.delenv("AGENT_MODEL_GATE_STATE_DIR", raising=False)
    out = gate("agent_model_gate").handle(agent_call(), {"TMPDIR": str(tmp_path)})
    assert out["hookSpecificOutput"]["updatedInput"]["model"] == "sonnet"


def test_agent_model_gate_limit_deny(tmp_path):
    p = agent_call()
    p["tool_input"]["prompt"] = "Do it."
    assert "Reply limit" in gate("agent_model_gate").handle(p, {"TMPDIR": str(tmp_path)})["hookSpecificOutput"][
        "permissionDecisionReason"]


def test_agent_model_gate_threads_same_call_one_denied(tmp_path, monkeypatch):
    monkeypatch.delenv("AGENT_MODEL_GATE_STATE_DIR", raising=False)
    handle = gate("agent_model_gate").handle
    env, results, barrier = {"TMPDIR": str(tmp_path)}, [], threading.Barrier(8)
    call = agent_call("Find point label style code")

    def work():
        barrier.wait()
        results.append(handle(call, env))

    threads = [threading.Thread(target=work) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(results) == 8 and sum(r is not None for r in results) == 1


def test_agent_model_gate_threads_sessions_do_not_mix(tmp_path, monkeypatch):
    monkeypatch.delenv("AGENT_MODEL_GATE_STATE_DIR", raising=False)
    handle = gate("agent_model_gate").handle
    answers = {}

    def work(session):
        env = {"TMPDIR": str(tmp_path / session)}
        (tmp_path / session).mkdir()
        call = agent_call("Find point label style code", session=session)
        answers[session] = [handle(call, env), handle(call, env)]

    threads = [threading.Thread(target=work, args=(f"s{i}",)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(answers) == 2
    assert all(first is not None and second is None for first, second in answers.values())


def test_linear_assignee_gate():
    handle = gate("linear_assignee_gate").handle
    out = handle(pre("mcp__linear__save_issue", {"team": "Team", "title": "Parser: a bug"}), {})
    assert decision(out) == "deny" and '"me"' in out["hookSpecificOutput"]["permissionDecisionReason"]
    assert handle(pre("mcp__linear__save_issue", {"team": "Team", "title": "x", "assignee": "me"}), {}) is None
    assert handle(pre("mcp__linear__save_issue", {"team": "Team", "title": "x", "labels": ["QA"]}), {}) is None
    assert handle(pre("mcp__linear__save_comment", {"title": "x"}), {}) is None


def assistant(read):
    usage = {"input_tokens": 2, "cache_creation_input_tokens": 462, "cache_read_input_tokens": read,
             "output_tokens": 35, "service_tier": "standard"}
    return json.dumps({"type": "assistant", "isSidechain": False, "sessionId": "s1",
                       "message": {"id": f"msg_{read}", "role": "assistant", "model": "claude-opus-5-5",
                                   "content": [{"type": "text", "text": "ok"}], "usage": usage}})


def write(path, *lines):
    path.write_text("\n".join(lines) + "\n")
    return path


def test_context_handover_hint_user_prompt_and_post_tool(tmp_path, monkeypatch):
    monkeypatch.delenv("CONTEXT_HINT_STATE", raising=False)
    handle = gate("context_handover_hint").handle
    env = {"TMPDIR": str(tmp_path)}
    transcript = write(tmp_path / "t.jsonl", assistant(350_000))
    out = handle(prompt_submit(transcript), env)
    assert out["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
    assert "350k" in out["hookSpecificOutput"]["additionalContext"]
    assert handle(prompt_submit(transcript), env) is None
    write(transcript, assistant(450_000))
    assert handle(post_tool(transcript), env)["hookSpecificOutput"]["hookEventName"] == "PostToolUse"
    assert (tmp_path / "claude-context-hint" / "s1").exists()
    assert handle(prompt_submit(transcript, agent_id="a1"), env) is None


def test_context_handover_hint_state_follows_env_tmpdir_per_call(tmp_path, monkeypatch):
    monkeypatch.delenv("CONTEXT_HINT_STATE", raising=False)
    handle = gate("context_handover_hint").handle
    transcript = write(tmp_path / "t.jsonl", assistant(350_000))
    assert handle(prompt_submit(transcript), {"TMPDIR": str(tmp_path / "one")}) is not None
    assert handle(prompt_submit(transcript), {"TMPDIR": str(tmp_path / "two")}) is not None


def test_context_handover_hint_threads_sessions_do_not_mix(tmp_path, monkeypatch):
    monkeypatch.delenv("CONTEXT_HINT_STATE", raising=False)
    handle = gate("context_handover_hint").handle
    env, answers, barrier = {"TMPDIR": str(tmp_path)}, {}, threading.Barrier(2)
    big = write(tmp_path / "big.jsonl", assistant(350_000))
    small = write(tmp_path / "small.jsonl", assistant(10_000))

    def work(session, transcript):
        barrier.wait()
        answers[session] = [handle(prompt_submit(transcript, session=session), env) for _ in range(30)]

    threads = [threading.Thread(target=work, args=a) for a in (("big", big), ("small", small))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(r is not None for r in answers["big"]) == 1 and len(answers["big"]) == 30
    assert all(r is None for r in answers["small"]) and len(answers["small"]) == 30


def test_context_handover_hint_threads_same_session_one_hint(tmp_path, monkeypatch):
    monkeypatch.delenv("CONTEXT_HINT_STATE", raising=False)
    handle = gate("context_handover_hint").handle
    env, results, barrier = {"TMPDIR": str(tmp_path)}, [], threading.Barrier(8)
    transcript = write(tmp_path / "t.jsonl", assistant(350_000))

    def work():
        barrier.wait()
        results.append(handle(prompt_submit(transcript), env))

    threads = [threading.Thread(target=work) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(results) == 8 and sum(r is not None for r in results) == 1


def long_transcript(tmp_path, count, prompt="go on"):
    human = {"isSidechain": False, "type": "user", "message": {"role": "user", "content": prompt},
             "origin": {"kind": "human"}}
    body = "\n".join(f"line {i}" for i in range(count))
    reply = {"isSidechain": False, "type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "text", "text": body}]}}
    return write(tmp_path / "t.jsonl", json.dumps(human), json.dumps(reply))


def test_long_message_hint(tmp_path):
    handle = gate("long_message_hint").handle
    out = handle(prompt_submit(long_transcript(tmp_path, 20)), {})
    assert out["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
    assert "20 lines" in out["hookSpecificOutput"]["additionalContext"]
    assert handle(prompt_submit(long_transcript(tmp_path, 5)), {}) is None
    assert handle(post_tool(long_transcript(tmp_path, 20)), {})["hookSpecificOutput"]["hookEventName"] == "PostToolUse"
    assert handle(prompt_submit(long_transcript(tmp_path, 20), agent_id="a"), {}) is None


def test_long_message_hint_threads_different_transcripts(tmp_path):
    handle = gate("long_message_hint").handle
    long_t = long_transcript(tmp_path, 20)
    (tmp_path / "short").mkdir()
    short_t = long_transcript(tmp_path / "short", 3)
    results, barrier = {}, threading.Barrier(2)

    def work(name, transcript):
        barrier.wait()
        results[name] = [handle(prompt_submit(transcript), {}) for _ in range(30)]

    threads = [threading.Thread(target=work, args=a) for a in (("long", long_t), ("short", short_t))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert all(r is not None for r in results["long"]) and len(results["long"]) == 30
    assert all(r is None for r in results["short"]) and len(results["short"]) == 30

