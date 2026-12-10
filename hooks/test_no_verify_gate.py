import json
import os
import re
import subprocess
import sys
import threading

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import hooklib  # noqa: E402
import no_verify_gate  # noqa: E402
from no_verify_cases import CASES  # noqa: E402

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no_verify_gate.py")


def payload(command, tool="Bash"):
    return {"cwd": "/tmp", "hook_event_name": "PreToolUse", "permission_mode": "default",
            "session_id": "s1", "tool_input": {"command": command, "description": "d"},
            "tool_name": tool, "tool_use_id": "t1", "transcript_path": "/tmp/t.jsonl"}


def reason_of(out):
    data = out["hookSpecificOutput"]
    assert data["hookEventName"] == "PreToolUse"
    assert data["permissionDecision"] == "deny"
    return data["permissionDecisionReason"]


@pytest.mark.parametrize("name,command,code,js_reason", CASES, ids=[str(i) for i in range(len(CASES))])
def test_matches_ecc_case(name, command, code, js_reason):
    out = no_verify_gate.handle(payload(command), {})
    if code == 0:
        assert out is None, name
        return
    text = reason_of(out)
    assert "Git hooks must run." in text
    match = re.search(r"with git (\S+)\.", js_reason)
    if match:
        assert f"git {match.group(1)}." in text
    if "core.hooksPath" in js_reason:
        assert "core.hooksPath" in text


def test_corpus_size():
    assert len(CASES) == 793
    assert sum(1 for case in CASES if case[2] == 2) == 410


def test_constants():
    assert no_verify_gate.SIDE_EFFECTS is False
    assert no_verify_gate.REWRITES is False
    assert no_verify_gate.FAIL_MODE == "deny"


def test_other_tool_ignored():
    assert no_verify_gate.handle(payload("git commit --no-verify", tool="Read"), {}) is None


def test_monitor_tool_checked():
    out = no_verify_gate.handle(payload("git commit --no-verify -m x", tool="Monitor"), {})
    assert "Git hooks must run." in reason_of(out)
    assert no_verify_gate.handle(payload("git commit -m x", tool="Monitor"), {}) is None


def test_settings_wires_gate_for_bash_and_monitor():
    settings = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "settings.example.json")
    import hookserver_groups
    routes = {f"/pre/{name}" for name, files in hookserver_groups.GROUPS["pre"].items() if "no_verify_gate.py" in files}
    groups = [g for g in json.load(open(settings))["hooks"]["PreToolUse"]
              if any(h.get("url", "").endswith(tuple(routes)) for h in g["hooks"])]
    assert [g["matcher"] for g in groups] == ["Bash|Monitor"]


def test_missing_command_ignored():
    assert no_verify_gate.handle({"tool_name": "Bash", "tool_input": {}}, {}) is None
    assert no_verify_gate.handle({"tool_name": "Bash"}, {}) is None
    assert no_verify_gate.handle({}, {}) is None


def test_reason_texts():
    assert reason_of(no_verify_gate.handle(payload("git push --no-verify"), {})) == (
        "A flag that skips git hooks is not allowed with git push. Git hooks must run.")
    assert reason_of(no_verify_gate.handle(payload("git -c core.hooksPath=/dev/null commit"), {})) == (
        "A setting that redirects git hooks (core.hooksPath) is not allowed with git commit. Git hooks must run.")


def test_threads_do_not_share_state():
    cases = [("git commit --no-verify -m x", True), ("git commit -m 'a --no-verify'", False),
             ("A=1 git push --no-verify", True), ("echo --no-verify && git commit -m x", False)]
    errors = []

    def work(n):
        for _ in range(60):
            command, blocked = cases[n % len(cases)]
            out = no_verify_gate.handle(payload(command), {})
            if (out is not None) != blocked:
                errors.append((command, out))

    threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []


def run_main(stdin):
    return subprocess.run([sys.executable, HOOK], input=stdin, capture_output=True, text=True)


def test_main_denies_real_payload():
    out = run_main(json.dumps(payload("git commit --no-verify -m x")))
    assert out.returncode == 0, out.stderr
    assert "Git hooks must run." in reason_of(json.loads(out.stdout))


def test_main_allows_plain_commit():
    out = run_main(json.dumps(payload("git commit -m 'fix: --no-verify edge case'")))
    assert (out.returncode, out.stdout) == (0, "")


def test_main_empty_stdin_prints_nothing():
    out = run_main("")
    assert (out.returncode, out.stdout) == (0, "")


def test_main_denies_when_check_crashes(monkeypatch, capsys):
    monkeypatch.setattr(no_verify_gate, "check_command", lambda command: 1 / 0)
    monkeypatch.setattr(hooklib, "read_payload", lambda: payload("git status"))
    with pytest.raises(SystemExit) as stop:
        no_verify_gate.main()
    assert stop.value.code == 0
    text = reason_of(json.loads(capsys.readouterr().out))
    assert "ZeroDivisionError" in text and "Git hooks must run." in text


def test_handle_denies_when_check_crashes(monkeypatch):
    monkeypatch.setattr(no_verify_gate, "check_command", lambda command: 1 / 0)
    text = reason_of(no_verify_gate.handle(payload("git status"), {}))
    assert "ZeroDivisionError" in text and "Git hooks must run." in text


@pytest.mark.parametrize("command,blocked", [
    ("$(esac)", False),
    ("$(cae xin -n;; esac)", False),
    ("echo $(esac); git commit -n", True),
])
def test_esac_with_empty_case_stack(command, blocked):
    out = no_verify_gate.handle(payload(command), {})
    assert (out is not None) is blocked
    if blocked:
        assert "A flag that skips git hooks" in reason_of(out)
