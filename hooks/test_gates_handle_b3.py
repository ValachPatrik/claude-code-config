"""handle(payload, env) of heavy_job_gate, plus the thread-safe main_repo cache of heavy_queue."""
import json
import os
import subprocess
import sys
import threading

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import heavy_job_gate  # noqa: E402
import heavy_queue  # noqa: E402
from test_heavy_queue import vm_stat_file  # noqa: E402

CAP_FLAGS = "-n 4"
CAP_RULE = {"tool": "pytest", "scripts": False, "flag": "-n|--numprocesses", "max": 4, "hint": CAP_FLAGS}


def payload(command, cwd="/tmp", session="s1", **tool_input):
    return {"cwd": cwd, "effort": {"level": "high"}, "hook_event_name": "PreToolUse", "permission_mode": "default",
            "prompt_id": "p1", "session_id": session,
            "tool_input": {"command": command, "description": "d", **tool_input}, "tool_name": "Bash",
            "tool_use_id": "toolu_1", "transcript_path": os.devnull}


@pytest.fixture
def queue_home(tmp_path, monkeypatch):
    home = tmp_path / "queue"
    home.mkdir()
    (home / "fake.ps").write_text(f"1 0 {2048 * 1024} 0:01.00\n")
    for key, value in {"HEAVY_QUEUE_HOME": str(home), "HEAVY_QUEUE_PS_FILE": str(home / "fake.ps"),
                       "HEAVY_QUEUE_PRESSURE": "1", "HEAVY_QUEUE_TOTAL_MB": "16384",
                       "HEAVY_QUEUE_VM_STAT_FILE": vm_stat_file(2048, str(home))}.items():
        monkeypatch.setenv(key, value)
    for key in ("HEAVY_GATE_AVAILABLE_MB", "HEAVY_GATE_PS_FILE", "CLAUDE_CODE_SESSION_ATTENDED"):
        monkeypatch.delenv(key, raising=False)
    return home


def test_constants():
    assert (heavy_job_gate.FAIL_MODE, heavy_job_gate.SIDE_EFFECTS, heavy_job_gate.REWRITES) == ("deny", True, True)


def test_non_bash_and_light_commands_give_none(queue_home, tmp_path):
    other = payload("pytest tests", str(tmp_path))
    other["tool_name"] = "Read"
    assert heavy_job_gate.handle(other, {}) is None
    assert heavy_job_gate.handle(payload("git status", str(tmp_path)), {}) is None
    assert heavy_job_gate.handle({}, {}) is None
    assert not (queue_home / "state.json").exists()


def test_a_test_run_without_a_worker_cap_is_denied(queue_home, tmp_path, monkeypatch):
    monkeypatch.setitem(heavy_job_gate.CONFIG, "worker_caps", [CAP_RULE])
    out = heavy_job_gate.handle(payload("pytest tests", str(tmp_path)), {})
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert CAP_FLAGS in out["hookSpecificOutput"]["permissionDecisionReason"]


def test_heavy_command_gets_wait_line_and_queue_job(queue_home, tmp_path):
    command = "pytest tests " + CAP_FLAGS
    out = heavy_job_gate.handle(payload(command, str(tmp_path)), {})
    updated = out["hookSpecificOutput"]["updatedInput"]
    first, rest = updated["command"].split("\n", 1)
    job = heavy_job_gate.wait_line_job(first)
    assert job is not None
    assert rest == command
    assert updated["description"] == "d"
    state = json.loads((queue_home / "state.json").read_text())
    assert [(j["id"], j["session"]) for j in state["jobs"]] == [(job, "s1")]


def test_handle_matches_main_output(queue_home, tmp_path):
    command = "pytest tests " + CAP_FLAGS
    p = payload(command, str(tmp_path), session="cli")
    out = subprocess.run([sys.executable, heavy_job_gate.__file__], input=json.dumps(p), capture_output=True,
                         text=True, env=dict(os.environ))
    assert (out.returncode, out.stderr) == (0, "")
    cli = json.loads(out.stdout)
    direct = heavy_job_gate.handle(dict(p, session_id="direct"), {})
    assert set(cli["hookSpecificOutput"]) == set(direct["hookSpecificOutput"])
    ids = []
    for out in (cli, direct):
        first, rest = out["hookSpecificOutput"]["updatedInput"]["command"].split("\n", 1)
        assert rest == command
        ids.append(heavy_job_gate.wait_line_job(first))
    state = json.loads((queue_home / "state.json").read_text())
    assert [(j["id"], j["session"]) for j in state["jobs"]] == [(ids[0], "cli"), (ids[1], "direct")]


def test_two_sessions_enqueue_at_the_same_time(queue_home, tmp_path):
    command = "pytest tests " + CAP_FLAGS
    rounds = 10
    barrier = threading.Barrier(2)
    ids, errors = {"a": [], "b": []}, []

    def work(session):
        try:
            barrier.wait()
            for _ in range(rounds):
                out = heavy_job_gate.handle(payload(command, str(tmp_path), session=session), {})
                first = out["hookSpecificOutput"]["updatedInput"]["command"].split("\n", 1)[0]
                ids[session].append(heavy_job_gate.wait_line_job(first))
        except Exception as error:  # a thread exception does not fail the test by itself
            errors.append(error)

    threads = [threading.Thread(target=work, args=(s,)) for s in ids]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    every = ids["a"] + ids["b"]
    assert len(every) == 2 * rounds
    assert len(set(every)) == 2 * rounds and None not in every
    numbers = sorted(int(job[2:]) for job in every)
    assert numbers == list(range(numbers[0], numbers[0] + 2 * rounds))
    state = json.loads((queue_home / "state.json").read_text())
    assert state["next"] == numbers[-1] + 1
    by_id = {j["id"]: j["session"] for j in state["jobs"]}
    assert len(by_id) == 2 * rounds
    for session in ids:
        assert all(by_id[job] == session for job in ids[session])


def linked_worktree(root, name, main):
    path = root / name
    gitdir = main / ".git" / "worktrees" / name
    gitdir.mkdir(parents=True)
    (gitdir / "commondir").write_text("../..\n")
    path.mkdir()
    (path / ".git").write_text(f"gitdir: {gitdir}\n")
    return path


def test_main_repo_cache_has_lifetime(tmp_path, monkeypatch):
    tmp_path = tmp_path.resolve()
    main, other = tmp_path / "main", tmp_path / "other"
    (main / ".git").mkdir(parents=True)
    (other / ".git").mkdir(parents=True)
    wt = linked_worktree(tmp_path, "wt", main)
    clock = [1000.0]
    monkeypatch.setattr(heavy_queue.time, "monotonic", lambda: clock[0])
    assert heavy_queue.main_repo(str(wt)) == str(main)
    gitdir = other / ".git" / "worktrees" / "wt"
    gitdir.mkdir(parents=True)
    (gitdir / "commondir").write_text("../..\n")
    (wt / ".git").write_text(f"gitdir: {gitdir}\n")
    assert heavy_queue.main_repo(str(wt)) == str(main)
    clock[0] += heavy_queue.MAIN_REPO_TTL + 1
    assert heavy_queue.main_repo(str(wt)) == str(other)


def test_main_repo_cache_is_bounded(tmp_path):
    for i in range(heavy_queue.MAIN_REPO_MAX + 50):
        heavy_queue.main_repo(str(tmp_path / f"r{i}"))
    assert 0 < len(heavy_queue.MAIN_REPO_CACHE) <= heavy_queue.MAIN_REPO_MAX


def test_main_repo_threads_get_their_own_answer(tmp_path):
    tmp_path = tmp_path.resolve()
    mains = [tmp_path / f"m{i}" for i in range(4)]
    for m in mains:
        (m / ".git").mkdir(parents=True)
    worktrees = [linked_worktree(tmp_path, f"w{i}", m) for i, m in enumerate(mains)]
    wrong, barrier = [], threading.Barrier(4)

    def work(i):
        barrier.wait()
        for _ in range(200):
            if heavy_queue.main_repo(str(worktrees[i])) != str(mains[i]):
                wrong.append(i)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert wrong == []


def test_probe_port_is_read_per_call(queue_home, tmp_path, monkeypatch):
    monkeypatch.setattr(heavy_job_gate, "DB_COMMAND", "dbcli-check -p {port} ok")
    command = "TEST_DB_URL=x python3 -c 1"
    lines = []
    for port in ("47322", "47323"):
        monkeypatch.setenv("VM_ONDEMAND_PORT", port)
        out = heavy_job_gate.handle(payload(command, str(tmp_path)), {})
        lines.append(out["hookSpecificOutput"]["updatedInput"]["command"].split("\n")[0])
    assert "-p 47322 " in lines[0] and "-p 47323 " in lines[1]
