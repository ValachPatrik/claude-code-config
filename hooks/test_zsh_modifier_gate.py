import json
import os
import subprocess
import sys

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "zsh_modifier_gate.py")


def run(command, tool="Bash"):
    payload = {"tool_name": tool, "cwd": "/tmp", "tool_input": {"command": command}}
    out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return out.stdout


def denied(out, name):
    data = json.loads(out)["hookSpecificOutput"]
    assert data["permissionDecision"] == "deny"
    assert "${" + name + "}" in data["permissionDecisionReason"]


# Each command below broke a real session (session-log entries 2026-11-29 to 2026-12-02).
def test_git_show_tree_path_denied():
    denied(run('git show $T:web/lib/catalogue.json'), "T")


def test_double_quoted_var_denied():
    denied(run('git show "$T:web/lib/x.json" | head'), "T")


def test_refs_modifier_denied():
    denied(run('git log "$C:refs/heads"'), "C")


def test_braced_var_allowed():
    assert run('git show "${T}:web/lib/x.json"') == ""


def test_path_append_allowed():
    assert run('PATH=/opt/homebrew/opt/mysql-client/bin:$PATH mysql') == ""
    assert run('export PATH=$PATH:/usr/local/bin') == ""


def test_port_after_var_allowed():
    assert run('curl http://$HOST:8080/health') == ""


def test_single_quoted_allowed():
    assert run("awk -F: '{print $1:$2}' f; echo '$T:frontend'") == ""


def test_quoted_heredoc_body_allowed():
    assert run("python3 - <<'EOF'\nprint('$T:frontend')\nEOF") == ""


def test_other_tool_ignored():
    assert run('git show $T:frontend', tool="Read") == ""
