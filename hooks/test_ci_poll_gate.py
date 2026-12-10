import json
import os
import subprocess
import sys
import tempfile

import pytest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ci_poll_gate.py")
MESSAGE = ("Watch CI with one background call: run `gh pr checks <n> --watch` with run_in_background, "
           "and read the result once when it exits. A second foreground check of the same PR within 10 minutes is denied.")


@pytest.fixture
def state(tmp_path):
    return str(tmp_path)


def call(state, command, background=False, session="s1", now=1000, **extra):
    payload = {"tool_name": "Bash", "session_id": session,
               "tool_input": {"command": command, "run_in_background": background}, **extra}
    env = dict(os.environ, CI_POLL_GATE_STATE_DIR=state, CI_POLL_GATE_NOW=str(now))
    out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True, env=env)
    assert out.returncode == 0, out.stderr
    return out.stdout


def assert_denied(stdout):
    data = json.loads(stdout)["hookSpecificOutput"]
    assert data["hookEventName"] == "PreToolUse"
    assert data["permissionDecision"] == "deny"
    assert data["permissionDecisionReason"] == MESSAGE


def test_foreground_watch_is_denied(state):
    assert_denied(call(state, "gh pr checks 12 --watch"))


def test_foreground_watch_with_flag_before_number_is_denied(state):
    assert_denied(call(state, "gh pr checks --watch 12"))


def test_chained_watch_is_denied(state):
    assert_denied(call(state, "cd x && gh pr checks 5 --watch"))


def test_background_watch_passes_and_records_nothing(state):
    assert call(state, "gh pr checks 12 --watch", background=True) == ""
    assert os.listdir(state) == []


def test_first_foreground_check_passes_second_is_denied(state):
    assert call(state, "gh pr checks 12", now=1000) == ""
    assert_denied(call(state, "gh pr checks 12", now=1100))


def test_second_check_passes_after_600_seconds_and_resets(state):
    assert call(state, "gh pr checks 12", now=1000) == ""
    assert call(state, "gh pr checks 12", now=1600) == ""
    assert_denied(call(state, "gh pr checks 12", now=1700))


def test_second_check_inside_window_is_denied_just_before_600(state):
    call(state, "gh pr checks 12", now=1000)
    assert_denied(call(state, "gh pr checks 12", now=1599))


def test_two_prs_both_pass(state):
    assert call(state, "gh pr checks 12", now=1000) == ""
    assert call(state, "gh pr checks 13", now=1010) == ""


def test_two_sessions_both_pass(state):
    assert call(state, "gh pr checks 12", session="a") == ""
    assert call(state, "gh pr checks 12", session="b") == ""


def test_no_pr_number_keys_on_empty_string(state):
    assert call(state, "gh pr checks", now=1000) == ""
    assert_denied(call(state, "gh pr checks", now=1100))
    assert call(state, "gh pr checks 12", now=1100) == ""


def test_background_call_does_not_consume_the_first_pass(state):
    assert call(state, "gh pr checks 12", background=True) == ""
    assert call(state, "gh pr checks 12", now=1000) == ""


def test_unrelated_commands_pass(state):
    for cmd in ["gh pr view 12", "gh pr checkout 12", "gh pr checkout 12 --watch", "gh pr list", "ls",
                "git log --grep='gh pr checks'", "gh run watch 5"]:
        assert call(state, cmd) == "", cmd
        assert call(state, cmd) == "", cmd


def test_quoted_mention_passes(state):
    assert call(state, 'echo "gh pr checks 12 --watch"') == ""
    assert call(state, 'git commit -m "run gh pr checks 3"') == ""
    assert call(state, 'git commit -m "run gh pr checks 3"') == ""


def test_subagent_passes(state):
    assert call(state, "gh pr checks 12 --watch", agent_id="a1") == ""
    assert call(state, "gh pr checks 12 --watch", agent_type="general-purpose") == ""
    call(state, "gh pr checks 12", agent_id="a1")
    assert call(state, "gh pr checks 12", agent_id="a1") == ""
    assert os.listdir(state) == []


def test_malformed_input_passes(state):
    env = dict(os.environ, CI_POLL_GATE_STATE_DIR=state)
    for text in ["not json", "null", "[]", "3", '{"tool_input": "x"}', '{"tool_input": {"command": 5}}', "{}",
                 '{"tool_input": {"command": "gh pr checks 1"}, "session_id": 5}']:
        out = subprocess.run([sys.executable, HOOK], input=text, capture_output=True, text=True, env=env)
        assert (out.returncode, out.stderr) == (0, ""), text
        assert out.stdout == "", text


def test_corrupt_state_file_passes(state):
    call(state, "gh pr checks 12", now=1000)
    for name in os.listdir(state):
        with open(os.path.join(state, name), "w") as handle:
            handle.write("{broken")
    assert call(state, "gh pr checks 12", now=1100) == ""


def test_default_state_dir_follows_tmpdir(tmp_path):
    env = {k: v for k, v in os.environ.items() if k != "CI_POLL_GATE_STATE_DIR"}
    env["TMPDIR"] = str(tmp_path)
    payload = {"session_id": "s9", "tool_input": {"command": "gh pr checks 7"}}
    subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True, env=env)
    assert any(tmp_path.rglob("*s9*"))


@pytest.mark.parametrize("command", [
    "gh -R o/r pr checks 5 --watch", "gh --repo o/r pr checks 5 --watch", "gh pr checks 5 -w",
    "gh pr checks 5 --watch=true", "timeout 600 gh pr checks 5 --watch", "env X=1 gh pr checks 5 --watch",
    'bash -c "gh pr checks 5 --watch"', "gh pr checks --repo o/r 5 --watch", "gh pr checks --interval 10 5 -w",
])
def test_watch_forms_are_denied(state, command):
    assert_denied(call(state, command))


def test_near_misses_still_pass(state):
    for cmd in ["gh pr checkout 5", "gh pr checkout 5 -w", "gh -R o/r pr view 5 -w"]:
        assert call(state, cmd) == "", cmd
        assert call(state, cmd) == "", cmd
    assert call(state, "gh pr checks 5 --web") == ""


@pytest.mark.parametrize("first,second", [
    ("gh pr checks 5 --repo o/r", "gh pr checks --repo o/r 5"),
    ("gh pr checks 5 -R o/r", "gh pr checks -R o/r 5"),
    ("gh pr checks 5", "gh pr checks --interval 10 5"),
    ("gh pr checks 5", "gh pr checks --json state 5"),
    ("gh pr checks 5", "gh pr checks -q .x --json state 5"),
    ("gh pr checks 5 -t x", "gh pr checks --template x 5"),
    ("gh -R o/r pr checks 5", "gh pr checks 5 -R o/r"),
    ("gh pr checks 5 --jq .x", "gh pr checks --jq .x 5"),
])
def test_flag_values_do_not_change_the_key(state, first, second):
    assert call(state, first, now=1000) == ""
    assert_denied(call(state, second, now=1100))


def test_same_number_in_two_repos_does_not_collide(state):
    assert call(state, "gh pr checks -R a/b 5", now=1000) == ""
    assert call(state, "gh pr checks -R c/d 5", now=1010) == ""
    assert_denied(call(state, "gh pr checks 5 --repo a/b", now=1020))
