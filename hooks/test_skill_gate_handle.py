"""handle(payload, env) of skill-gate.py: per-call context, state under the session's TMPDIR, the PR cache."""
import importlib.util
import json
import os
import subprocess
import sys
import threading
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
HOOK = os.path.join(HERE, "skill-gate.py")
sys.path.insert(0, HERE)
import skill_gate_gh_recorded as recorded  # noqa: E402

spec = importlib.util.spec_from_file_location("skill_gate_handle_under_test", HOOK)
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)



def bash(command, session, cwd="/tmp", **extra):
    return {"cwd": cwd, "effort": {"level": "high"}, "hook_event_name": "PreToolUse", "permission_mode": "default",
            "prompt_id": "p1", "session_id": session, "tool_input": {"command": command, "description": "d"},
            "tool_name": "Bash", "tool_use_id": "toolu_1", "transcript_path": os.devnull, **extra}


def prompt(text, session):
    return {"cwd": "/tmp", "hook_event_name": "UserPromptSubmit", "permission_mode": "default", "prompt": text,
            "prompt_id": "p1", "session_id": session, "transcript_path": os.devnull}


def tool(name, tool_input, session, event="PreToolUse"):
    return {"cwd": "/tmp", "hook_event_name": event, "permission_mode": "default", "prompt_id": "p1",
            "session_id": session, "tool_input": tool_input, "tool_name": name, "tool_use_id": "toolu_1",
            "transcript_path": os.devnull}


@pytest.fixture(autouse=True)
def clean_env(tmp_path, monkeypatch):
    for key in ("SKILL_GATE_STATE", "SKILL_GATE_GH_FIXTURE", "SKILL_GATE_BODY_CAP"):
        monkeypatch.delenv(key, raising=False)
    other = tmp_path / "process-tmpdir"
    other.mkdir()
    monkeypatch.setenv("TMPDIR", str(other))
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / "skills").symlink_to(os.path.join(HERE, "..", "skills"))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(gate, "SKILLS_DIR", str(home / ".claude" / "skills"))
    return other


def test_constants():
    assert (gate.SIDE_EFFECTS, gate.REWRITES, gate.FAIL_MODE) == (True, False, "open")


def test_handle_matches_the_command_hook(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    payload = bash("pkill next", "s1")
    env = {k: v for k, v in os.environ.items() if k != "SKILL_GATE_STATE"}
    env["TMPDIR"] = str(tmp_path / "a")
    cli = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True, env=env)
    assert cli.returncode == 0, cli.stderr
    direct = gate.handle(payload, {"TMPDIR": str(tmp_path / "b")})
    assert json.loads(cli.stdout) == direct
    assert direct["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert gate.handle(prompt("hello", "s1"), {"TMPDIR": str(tmp_path / "b")}) is None


def test_state_lives_under_the_env_tmpdir(tmp_path, clean_env):
    env = {"TMPDIR": str(tmp_path)}
    gate.handle(bash("pkill next", "s2"), env)
    assert (tmp_path / "claude-skill-gate" / "s2.json").is_file()
    assert not (clean_env / "claude-skill-gate").exists()


def test_compact_command_and_handle_share_state(tmp_path):
    env = {"TMPDIR": str(tmp_path)}
    read = tool("Read", {"file_path": os.path.join(gate.SKILLS_DIR, "local-serve", "SKILL.md")}, "sc", "PostToolUse")
    assert gate.handle(read, env) is None
    assert gate.handle(bash("pkill next", "sc"), env) is None
    os_env = {k: v for k, v in os.environ.items() if k != "SKILL_GATE_STATE"}
    os_env["TMPDIR"] = str(tmp_path)
    compact = {"cwd": "/tmp", "hook_event_name": "SessionStart", "session_id": "sc", "source": "compact",
               "transcript_path": os.devnull}
    cli = subprocess.run([sys.executable, HOOK], input=json.dumps(compact), capture_output=True, text=True,
                         env=os_env)
    assert cli.returncode == 0 and cli.stdout == "", cli.stderr
    out = gate.handle(bash("pkill next", "sc"), env)
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "local-serve" in out["hookSpecificOutput"]["permissionDecisionReason"]


def test_work_file_uses_the_env_tmpdir(tmp_path):
    path = str(tmp_path / "work" / "task-2-report.md")
    assert gate.handle(tool("Write", {"file_path": path, "content": "x"}, "sw"), {"TMPDIR": str(tmp_path)}) is None


def test_two_sessions_at_the_same_time(tmp_path):
    rounds = 40
    dirs = {"sa": tmp_path / "ta", "sb": tmp_path / "tb"}
    hint = "Skill gate: `git-hygiene` governs this step. " + gate.skill_description("git-hygiene")
    answers, errors, barrier = {"sa": [], "sb": []}, [], threading.Barrier(2)

    def work(session):
        env = {"TMPDIR": str(dirs[session])}
        try:
            barrier.wait()
            for i in range(rounds):
                if session == "sa":
                    out = gate.handle(bash("git add x", "sa"), env)
                    gate.handle(prompt("a" * 7, "sa"), env)
                else:
                    sub = bash("git add x", "sb", agent_id=f"agb{i}", agent_type="general-purpose")
                    out = gate.handle(sub, env)
                    gate.handle(prompt("b" * 11, "sb"), env)
                answers[session].append(out["hookSpecificOutput"]["additionalContext"] if out else None)
        except Exception as error:  # a thread exception does not fail the test by itself
            errors.append(error)

    threads = [threading.Thread(target=work, args=(s,)) for s in dirs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert len(answers["sa"]) == rounds and len(answers["sb"]) == rounds
    assert answers["sa"][0].startswith("Skill gate: the rules of `git-hygiene` follow below") and answers["sa"][1:] == [None] * (rounds - 1)
    assert all(a == hint for a in answers["sb"])
    files_a = sorted(os.listdir(dirs["sa"] / "claude-skill-gate"))
    files_b = sorted(os.listdir(dirs["sb"] / "claude-skill-gate"))
    assert files_a == ["last-prompt-meta.json", "sa.json", "sa.json.lock"]
    assert files_b == sorted(["last-prompt-meta.json"] + [f"sb-agb{i}.json{e}" for i in range(rounds) for e in ("", ".lock")])
    assert json.loads((dirs["sa"] / "claude-skill-gate" / "last-prompt-meta.json").read_text())["length"] == 7
    assert json.loads((dirs["sb"] / "claude-skill-gate" / "last-prompt-meta.json").read_text())["length"] == 11
    assert json.loads((dirs["sa"] / "claude-skill-gate" / "sa.json").read_text())["loaded"] == ["git-hygiene"]
    assert json.loads((dirs["sb"] / "claude-skill-gate" / "sb-agb0.json").read_text())["hinted"] == ["git-hygiene"]


@pytest.fixture
def fake_gh(tmp_path, monkeypatch):
    """A `gh` on PATH that answers with the recorded responses and logs each call."""
    bin_dir, log = tmp_path / "bin", tmp_path / "gh.log"
    bin_dir.mkdir()
    (tmp_path / "pr.json").write_text(recorded.PR_VIEW_101)
    (tmp_path / "stack.json").write_text(recorded.STACK_101)
    script = bin_dir / "gh"
    script.write_text(f"""#!/bin/sh
echo "$1 $2 $3" >> {log}
if [ "$1" = api ]; then cat {tmp_path / "stack.json"}
else cat {tmp_path / "pr.json"}; fi
""")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    return {"log": log, "pr": tmp_path / "pr.json", "stack": tmp_path / "stack.json"}


def calls(fake):
    return fake["log"].read_text().splitlines() if fake["log"].exists() else []


def test_stack_members_come_from_the_cache_of_the_call(fake_gh):
    stack = json.loads(recorded.STACK_101)
    stack["data"]["repository"]["pullRequest"]["stack"]["entries"]["nodes"][-1]["pullRequest"]["title"] += " [skip deploy]"
    fake_gh["stack"].write_text(json.dumps(stack))
    out = gate.lost_marker_gate("gh stack merge 106 --squash", "/tmp")
    assert out["permissionDecision"] == "deny"
    assert out["permissionDecisionReason"].startswith("Blocked: #105:")
    assert calls(fake_gh) == ["pr view 106", "api graphql -f"]


def test_a_later_merge_check_does_not_read_an_earlier_answer(fake_gh):
    assert gate.lost_marker_gate("gh stack merge 106 --squash", "/tmp") is None
    pr = json.loads(recorded.PR_VIEW_101)
    pr["title"] += " [skip deploy]"
    pr["commits"] = pr["commits"][:1]
    fake_gh["pr"].write_text(json.dumps(pr))
    out = gate.lost_marker_gate("gh pr merge 101 --squash", "/tmp")
    assert calls(fake_gh) == ["pr view 106", "api graphql -f", "pr view 101"]
    assert out["permissionDecisionReason"].startswith("Blocked: #101:")


def test_one_session_in_parallel_keeps_every_record(tmp_path):
    env = {"TMPDIR": str(tmp_path)}
    path = tmp_path / "claude-skill-gate" / "same.json"
    barrier = threading.Barrier(3)
    errors, reads = [], []
    done = threading.Event()

    def record(prefix):
        barrier.wait()
        for i in range(60):
            gate.handle(tool("Skill", {"skill": f"{prefix}-{i}"}, "same", event="PostToolUse"), env)

    def read():
        barrier.wait()
        while not done.is_set():
            try:
                with open(path) as f:
                    json.load(f)
                reads.append(1)
            except FileNotFoundError:
                pass
            except ValueError as error:
                errors.append(error)

    writers = [threading.Thread(target=record, args=(p,)) for p in ("a", "b")]
    reader = threading.Thread(target=read)
    for thread in [*writers, reader]:
        thread.start()
    for thread in writers:
        thread.join()
    done.set()
    reader.join()
    loaded = json.loads(path.read_text())["loaded"]
    print(f"records {len(loaded)}, clean reads {len(reads)}")
    assert errors == []
    assert sorted(loaded) == sorted(f"{p}-{i}" for p in ("a", "b") for i in range(60))


def test_slow_gh_does_not_hold_the_session_lock(tmp_path, monkeypatch):
    fakebin = tmp_path / "bin"
    fakebin.mkdir()
    started = tmp_path / "gh-started"
    (fakebin / "gh").write_text(f"#!/bin/sh\ntouch {started}\nsleep 3\necho '{{}}'\n")
    (fakebin / "gh").chmod(0o755)
    monkeypatch.setenv("PATH", f"{fakebin}:{os.environ['PATH']}")
    env = {"TMPDIR": str(tmp_path)}
    merge = bash("gh pr merge 5 --squash", "slow", cwd=HERE)
    start = time.monotonic()
    first = gate.handle(merge, env)
    assert time.monotonic() - start < 1
    assert first["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "pull-requests" in first["hookSpecificOutput"]["permissionDecisionReason"]
    assert not started.exists()
    slow = threading.Thread(target=gate.handle, args=(merge, dict(env)))
    slow.start()
    deadline = time.monotonic() + 2
    while not started.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert started.exists()
    start = time.monotonic()
    out = gate.handle(bash("pkill -f foo", "slow", cwd=HERE), dict(env, HOOK_DEADLINE=time.monotonic() + 2))
    took = time.monotonic() - start
    slow.join()
    assert took < 1, took
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "pkill -f" in out["hookSpecificOutput"]["permissionDecisionReason"]


def test_a_busy_state_lock_waits_only_until_the_deadline(tmp_path):
    import fcntl
    env = {"TMPDIR": str(tmp_path)}
    path = gate.state_path(bash("ls", "busy"), env)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    errors = []

    def call():
        try:
            gate.handle(bash("ls", "busy"), dict(env, HOOK_DEADLINE=time.monotonic() + 0.3))
        except TimeoutError as error:
            errors.append(error)

    with open(path + ".lock", "a") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        waiter = threading.Thread(target=call, daemon=True)
        waiter.start()
        waiter.join(1.0)
        assert not waiter.is_alive()
    assert len(errors) == 1
