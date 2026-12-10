import json
import os
import subprocess
import sys
import tempfile

import pytest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "push_deps_gate.py")
SECTION = {"app_dir": "web", "deps_dir": "vendor", "install_command": "make deps", "manifest_file": "deps.lock",
           "hook_marker": "formatter"}
CONFIG = tempfile.mkdtemp() + "/config.json"
with open(CONFIG, "w") as handle:
    json.dump({"push_deps_gate": SECTION}, handle)


def environ(config=CONFIG):
    return {**os.environ, "CLAUDE_HOOKS_CONFIG": config}


def call(command, cwd):
    payload = {"tool_name": "Bash", "cwd": str(cwd), "tool_input": {"command": command}}
    out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True, env=environ())
    assert out.returncode == 0, out.stderr
    return out.stdout


def denied(stdout):
    return bool(stdout) and json.loads(stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"


def out_of(stdout):
    return json.loads(stdout)["hookSpecificOutput"]


def rewritten(stdout):
    return bool(stdout) and "updatedInput" in out_of(stdout)


def call_full(command, cwd, **extra):
    payload = {"tool_name": "Bash", "cwd": str(cwd), "tool_input": dict({"command": command}, **extra)}
    out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True, env=environ())
    assert out.returncode == 0, out.stderr
    return out_of(out.stdout)


def make_repo(root, formatter=True, vendor=False):
    (root / ".git").write_text("gitdir: elsewhere\n")
    (root / "web").mkdir()
    (root / "web" / "deps.lock").write_text("{}")
    hook = "- id: formatter\n  stages: [pre-push]\n" if formatter else "- id: linter\n"
    (root / ".pre-commit-config.yaml").write_text(hook)
    if vendor:
        (root / "web" / "vendor").mkdir()
    (root / "src").mkdir()
    return root


@pytest.mark.parametrize("command", [
    "git push -q origin fix/x",
    "git add a && git commit -m x && git push origin HEAD",
    "cd src && git push",
    "gh stack submit --yes",
])
def test_push_without_vendor_is_rewritten(tmp_path, command):
    repo = make_repo(tmp_path)
    assert rewritten(call(command, repo))


def test_push_from_a_subdirectory_is_rewritten(tmp_path):
    repo = make_repo(tmp_path)
    assert rewritten(call("git push", repo / "src"))


def test_push_with_git_c_into_the_repo_is_rewritten(tmp_path):
    (tmp_path / "wt").mkdir()
    repo = make_repo(tmp_path / "wt")
    other = tmp_path / "other"
    other.mkdir()
    assert rewritten(call(f"git -C {repo} push origin x", other))


def test_cd_into_the_repo_is_followed(tmp_path):
    (tmp_path / "wt").mkdir()
    repo = make_repo(tmp_path / "wt")
    other = tmp_path / "other"
    other.mkdir()
    assert rewritten(call(f"cd {repo} && git push", other))


@pytest.mark.parametrize("command", [
    "git push origin x",
    "gh stack submit",
])
def test_push_with_vendor_passes(tmp_path, command):
    repo = make_repo(tmp_path, vendor=True)
    assert not denied(call(command, repo))


def test_repo_without_formatter_hook_passes(tmp_path):
    repo = make_repo(tmp_path, formatter=False)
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


def test_rewrite_puts_install_line_before_push_and_does_not_deny(tmp_path):
    repo = make_repo(tmp_path)
    hook = call_full("git push -q origin x", repo)
    assert "permissionDecision" not in hook
    install = f"(cd {repo}/web && make deps) || exit 1"
    assert hook["updatedInput"]["command"] == f"{install}\ngit push -q origin x"
    assert "make deps" in hook["additionalContext"]


@pytest.mark.parametrize("given,expected", [(None, 600000), (120000, 600000), (900000, 900000)])
def test_rewrite_keeps_timeout_at_least_600000(tmp_path, given, expected):
    repo = make_repo(tmp_path)
    extra = {} if given is None else {"timeout": given}
    hook = call_full("git push", repo, **extra)
    assert hook["updatedInput"]["timeout"] == expected


def test_rewrite_keeps_other_tool_input_fields(tmp_path):
    repo = make_repo(tmp_path)
    hook = call_full("git push", repo, description="push it", run_in_background=False)
    assert hook["updatedInput"]["description"] == "push it"
    assert hook["updatedInput"]["run_in_background"] is False


def test_install_uses_the_pushed_repo_not_the_cwd(tmp_path):
    (tmp_path / "wt").mkdir()
    repo = make_repo(tmp_path / "wt")
    other = tmp_path / "other"
    other.mkdir()
    hook = call_full(f"git -C {repo} push origin x", other)
    assert hook["updatedInput"]["command"].startswith(f"(cd {repo}/web && make deps")


def test_command_with_the_install_line_already_passes(tmp_path):
    repo = make_repo(tmp_path)
    first = call_full("git push", repo)["updatedInput"]["command"]
    assert not call(first, repo)


def test_default_config_is_off(tmp_path):
    repo = make_repo(tmp_path)
    out = subprocess.run([sys.executable, HOOK], capture_output=True, text=True, env=environ(CONFIG + ".missing"),
                         input=json.dumps({"tool_name": "Bash", "cwd": str(repo), "tool_input": {"command": "git push"}}))
    assert out.returncode == 0 and out.stdout == ""


def test_configured_names_replace_the_example(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "api").mkdir()
    (repo / "api" / "go.sum").write_text("")
    other = tmp_path / "other.json"
    other.write_text(json.dumps({"push_deps_gate": {"app_dir": "api", "deps_dir": "pkg", "install_command": "go mod vendor",
                                                    "manifest_file": "go.sum"}}))
    payload = {"tool_name": "Bash", "cwd": str(repo), "tool_input": {"command": "git push"}}
    out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True,
                         env=environ(str(other)))
    assert out_of(out.stdout)["updatedInput"]["command"].startswith(f"(cd {repo}/api && go mod vendor) || exit 1")
