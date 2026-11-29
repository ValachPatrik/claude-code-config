import json
import os
import subprocess
import sys

import pytest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "push_deps_gate.py")


def call(command, cwd):
    payload = {"tool_name": "Bash", "cwd": str(cwd), "tool_input": {"command": command}}
    out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return out.stdout


def denied(stdout):
    return bool(stdout) and json.loads(stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"


def make_repo(root, prettier=True, node_modules=False):
    (root / ".git").write_text("gitdir: elsewhere\n")
    (root / "frontend").mkdir()
    (root / "frontend" / "package.json").write_text("{}")
    hook = "- id: prettier\n  stages: [pre-push]\n" if prettier else "- id: ruff\n"
    (root / ".pre-commit-config.yaml").write_text(hook)
    if node_modules:
        (root / "frontend" / "node_modules").mkdir()
    (root / "backend").mkdir()
    return root


@pytest.mark.parametrize("command", [
    "git push -q origin fix/x",
    "git add a && git commit -m x && git push origin HEAD",
    "cd backend && git push",
    "gh stack submit --yes",
])
def test_push_without_node_modules_is_denied(tmp_path, command):
    repo = make_repo(tmp_path)
    assert denied(call(command, repo))


def test_push_from_a_subdirectory_is_denied(tmp_path):
    repo = make_repo(tmp_path)
    assert denied(call("git push", repo / "backend"))


def test_push_with_git_c_into_the_repo_is_denied(tmp_path):
    (tmp_path / "wt").mkdir()
    repo = make_repo(tmp_path / "wt")
    other = tmp_path / "other"
    other.mkdir()
    assert denied(call(f"git -C {repo} push origin x", other))


def test_cd_into_the_repo_is_followed(tmp_path):
    (tmp_path / "wt").mkdir()
    repo = make_repo(tmp_path / "wt")
    other = tmp_path / "other"
    other.mkdir()
    assert denied(call(f"cd {repo} && git push", other))


@pytest.mark.parametrize("command", [
    "git push origin x",
    "gh stack submit",
])
def test_push_with_node_modules_passes(tmp_path, command):
    repo = make_repo(tmp_path, node_modules=True)
    assert not denied(call(command, repo))


def test_repo_without_prettier_hook_passes(tmp_path):
    repo = make_repo(tmp_path, prettier=False)
    assert not denied(call("git push", repo))


@pytest.mark.parametrize("command", [
    "git status",
    "git log --oneline origin/main..HEAD",
    "grep -n 'git push' notes.md",
    "gh pr view 1",
])
def test_other_commands_pass(tmp_path, command):
    repo = make_repo(tmp_path)
    assert not denied(call(command, repo))


def test_push_outside_any_repo_passes(tmp_path):
    assert not denied(call("git push", tmp_path))
