import json
import os
import subprocess
import sys

import pytest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "linear_assignee_gate.py")


def run(tool_input, tool="mcp__linear__save_issue"):
    payload = {"tool_name": tool, "tool_input": tool_input}
    out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return out.stdout


def test_new_issue_without_assignee_is_denied():
    data = json.loads(run({"team": "Team", "title": "Parser: a bug"}))["hookSpecificOutput"]
    assert data["permissionDecision"] == "deny"
    assert '"me"' in data["permissionDecisionReason"]


@pytest.mark.parametrize("extra", [
    {"assignee": "me"},
    {"assignee": "Jane Doe"},
    {"id": "ABC-12"},
    {"labels": ["QA", "Bugfix"]},
    {"labels": '["qa"]'},
    {"labels": "QA"},
    {"addLabels": ["QA"]},
    {"title": "QA 2026-11-25: session"},
    {"assignee": None, "state": "Backlog"},
    {"assignee": None, "state": "backlog"},
])
def test_allowed_calls(extra):
    assert run({"team": "Team", "title": "Parser: a bug", **extra}) == ""


def test_non_qa_labels_are_denied():
    assert run({"team": "Team", "title": "Parser: x", "labels": ["Bugfix", "Frontend"]}) != ""


@pytest.mark.parametrize("extra", [
    {"state": "Backlog"},
    {"assignee": None},
    {"assignee": None, "state": "Todo"},
])
def test_null_assignee_needs_backlog_and_the_key(extra):
    assert run({"team": "Team", "title": "Parser: x", **extra}) != ""


def test_other_tool_and_bad_input_pass():
    assert run({"title": "x"}, tool="mcp__linear__save_comment") == ""
    out = subprocess.run([sys.executable, HOOK], input="not json", capture_output=True, text=True)
    assert out.returncode == 0 and out.stdout == ""
