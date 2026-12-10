"""handle(payload, env) of the Bash guard gates: one deny case and one allow case each, plus thread tests."""
import importlib
import json
import os
import subprocess
import sys
import threading

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

GATES = {
    "prod_db_guard": ("deny", False, False),
    "env_read_guard": ("deny", False, True),
    "root_checkout_guard": ("deny", False, False),
    "force_push_allow": ("open", False, False),
    "conflict_marker_gate": ("deny", False, False),
    "ci_poll_gate": ("open", True, False),
    "grep_sed_gate": ("open", False, False),
    "zsh_modifier_gate": ("open", False, False),
    "push_deps_gate": ("open", False, True),
}


def gate(name):
    return importlib.import_module(name)


def payload(command, cwd="/tmp", **tool_input):
    return {"cwd": cwd, "effort": {"level": "high"}, "hook_event_name": "PreToolUse", "permission_mode": "default",
            "prompt_id": "p1", "session_id": "s1",
            "tool_input": {"command": command, "description": "d", **tool_input}, "tool_name": "Bash",
            "tool_use_id": "toolu_1", "transcript_path": os.devnull}


def decision(out):
    return out["hookSpecificOutput"]["permissionDecision"]


def git(*args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                   check=True, capture_output=True)


@pytest.mark.parametrize("name", GATES)
def test_constants(name):
    fail_mode, side_effects, rewrites = GATES[name]
    module = gate(name)
    assert (module.FAIL_MODE, module.SIDE_EFFECTS, module.REWRITES) == (fail_mode, side_effects, rewrites)
    assert callable(module.handle)


@pytest.mark.parametrize("name", GATES)
def test_non_bash_tool_gives_none(name):
    other = payload("cat .env", cwd="/tmp")
    other["tool_name"] = "Read"
    assert gate(name).handle(other, {}) is None


@pytest.fixture
def prod_db(monkeypatch):
    monkeypatch.setenv("PROD_DB_GUARD_CLI", "app")
    monkeypatch.setenv("PROD_DB_GUARD_HOST", "prod-db")


def test_prod_db_guard(tmp_path, prod_db):
    (tmp_path / ".env.mod").write_text("DATABASE_URL=db://u:p@prod-db:4406/x\n")
    out = gate("prod_db_guard").handle(payload("app report mod hi", str(tmp_path)), {})
    assert decision(out) == "deny"
    assert gate("prod_db_guard").handle(payload("app --production report mod hi", str(tmp_path)), {}) is None


def test_env_read_guard():
    out = gate("env_read_guard").handle(payload("cat app/.env.app1"), {})
    assert decision(out) == "deny"
    assert gate("env_read_guard").handle(payload("ls app"), {}) is None


def test_root_checkout_guard(monkeypatch):
    root = "/home/user/repo"
    monkeypatch.setenv("ROOT_CHECKOUT_GUARD_ROOTS", root)
    out = gate("root_checkout_guard").handle(payload("gunicorn app:app", root), {})
    assert decision(out) == "deny"
    assert gate("root_checkout_guard").handle(payload("gunicorn app:app", root + "/.worktrees/x"), {}) is None


def test_force_push_allow(tmp_path):
    git("init", "-q", "-b", "main", str(tmp_path))
    out = gate("force_push_allow").handle(payload("git push --force-with-lease origin abc-1-x", str(tmp_path)), {})
    assert decision(out) == "allow"
    assert gate("force_push_allow").handle(payload("git push --force-with-lease origin main", str(tmp_path)), {}) is None


def test_conflict_marker_gate(tmp_path):
    repo = str(tmp_path)
    git("init", "-q", "-b", "main", repo)
    (tmp_path / "a.txt").write_text("ok\n")
    git("-C", repo, "add", "a.txt")
    assert gate("conflict_marker_gate").handle(payload("git commit -m x", repo), {}) is None
    (tmp_path / "a.txt").write_text("<<<<<<< HEAD\nx\n=======\ny\n>>>>>>> other\n")
    git("-C", repo, "add", "a.txt")
    out = gate("conflict_marker_gate").handle(payload("git commit -m x", repo), {})
    assert decision(out) == "deny"


def test_ci_poll_gate_deny_and_allow(tmp_path, monkeypatch):
    monkeypatch.delenv("CI_POLL_GATE_STATE_DIR", raising=False)
    monkeypatch.delenv("CI_POLL_GATE_NOW", raising=False)
    env = {"TMPDIR": str(tmp_path)}
    out = gate("ci_poll_gate").handle(payload("gh pr checks 12 --watch"), env)
    assert decision(out) == "deny"
    assert gate("ci_poll_gate").handle(payload("gh pr checks 12 --watch", run_in_background=True), env) is None
    assert gate("ci_poll_gate").handle(payload("gh pr checks 12"), env) is None
    assert os.path.isdir(tmp_path / "ci_poll_gate")
    assert decision(gate("ci_poll_gate").handle(payload("gh pr checks 12"), env)) == "deny"


def test_ci_poll_gate_state_follows_env_tmpdir_per_call(tmp_path, monkeypatch):
    monkeypatch.delenv("CI_POLL_GATE_STATE_DIR", raising=False)
    monkeypatch.delenv("CI_POLL_GATE_NOW", raising=False)
    one, two = tmp_path / "one", tmp_path / "two"
    one.mkdir()
    two.mkdir()
    handle = gate("ci_poll_gate").handle
    assert handle(payload("gh pr checks 7"), {"TMPDIR": str(one)}) is None
    assert handle(payload("gh pr checks 7"), {"TMPDIR": str(two)}) is None
    assert decision(handle(payload("gh pr checks 7"), {"TMPDIR": str(one)})) == "deny"


def test_ci_poll_gate_threads_same_session_one_wins(tmp_path, monkeypatch):
    monkeypatch.delenv("CI_POLL_GATE_STATE_DIR", raising=False)
    monkeypatch.delenv("CI_POLL_GATE_NOW", raising=False)
    handle = gate("ci_poll_gate").handle
    env = {"TMPDIR": str(tmp_path)}
    results, barrier = [], threading.Barrier(8)

    def work():
        barrier.wait()
        results.append(handle(payload("gh pr checks 99"), env))

    threads = [threading.Thread(target=work) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(results) == 8
    assert sum(r is None for r in results) == 1


def test_ci_poll_gate_threads_different_sessions_do_not_mix(tmp_path, monkeypatch):
    monkeypatch.delenv("CI_POLL_GATE_STATE_DIR", raising=False)
    monkeypatch.delenv("CI_POLL_GATE_NOW", raising=False)
    handle = gate("ci_poll_gate").handle
    answers = {}

    def work(session):
        env = {"TMPDIR": str(tmp_path / session)}
        (tmp_path / session).mkdir()
        p = payload("gh pr checks 5")
        p["session_id"] = session
        answers[session] = [handle(p, env), handle(p, env)]

    threads = [threading.Thread(target=work, args=(f"s{i}",)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(answers) == 2
    for first, second in answers.values():
        assert first is None
        assert decision(second) == "deny"


def test_grep_sed_gate(tmp_path):
    handle = gate("grep_sed_gate").handle
    out = handle(payload("grep -n foo f.txt && sed -n '1,5p' f.txt", str(tmp_path)), {})
    assert decision(out) == "deny"
    assert handle(payload("sed -n '1,5p' f.txt", str(tmp_path)), {}) is None


def test_grep_sed_gate_reads_transcript_of_the_payload(tmp_path):
    transcript = tmp_path / "t.jsonl"
    entry = {"message": {"content": [{"type": "tool_use", "name": "Bash",
                                      "input": {"command": "grep foo f.txt"}}]}, "cwd": str(tmp_path)}
    transcript.write_text(json.dumps(entry) + "\n")
    p = payload("sed -n '1,5p' f.txt", str(tmp_path))
    p["transcript_path"] = str(transcript)
    assert decision(gate("grep_sed_gate").handle(p, {})) == "deny"


def test_zsh_modifier_gate():
    out = gate("zsh_modifier_gate").handle(payload("git show $T:web/x.json"), {})
    assert decision(out) == "deny"
    assert gate("zsh_modifier_gate").handle(payload("git show ${T}:web/x.json"), {}) is None


def test_push_deps_gate(tmp_path, monkeypatch):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"push_deps_gate": {"app_dir": "web", "deps_dir": "vendor", "install_command": "make deps",
                                                     "manifest_file": "deps.lock", "hook_marker": "formatter"}}))
    monkeypatch.setenv("CLAUDE_HOOKS_CONFIG", str(config))
    (tmp_path / ".git").write_text("gitdir: elsewhere\n")
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "deps.lock").write_text("{}")
    (tmp_path / ".pre-commit-config.yaml").write_text("- id: formatter\n")
    handle = gate("push_deps_gate").handle
    out = handle(payload("git push origin fix/x", str(tmp_path)), {})
    assert out["hookSpecificOutput"]["updatedInput"]["command"].endswith("\ngit push origin fix/x")
    (tmp_path / "web" / "vendor").mkdir()
    assert handle(payload("git push origin fix/x", str(tmp_path)), {}) is None


def test_two_threads_with_different_cwd_get_their_own_answer(tmp_path, prod_db):
    bad, good = tmp_path / "bad", tmp_path / "good"
    bad.mkdir()
    good.mkdir()
    (bad / ".env.mod").write_text("DATABASE_URL=db://u:p@prod-db:4406/x\n")
    handle = gate("prod_db_guard").handle
    results, barrier = {}, threading.Barrier(2)

    def work(name, directory):
        barrier.wait()
        results[name] = [handle(payload("app report mod hi", str(directory)), {}) for _ in range(50)]

    threads = [threading.Thread(target=work, args=a) for a in (("bad", bad), ("good", good))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert all(r is not None for r in results["bad"]) and len(results["bad"]) == 50
    assert all(r is None for r in results["good"]) and len(results["good"]) == 50
