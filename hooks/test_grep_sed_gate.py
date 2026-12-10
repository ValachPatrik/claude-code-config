import json
import os
import subprocess
import sys

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "grep_sed_gate.py")
CWD = "/home/user/repo"


def line(name, tool_input, cwd=CWD):
    # Shape copied from a real session transcript line (type assistant, message.content tool_use).
    return json.dumps({"parentUuid": "x", "isSidechain": False, "type": "assistant", "cwd": cwd,
                       "message": {"role": "assistant", "content": [
                           {"type": "tool_use", "id": "toolu_01", "name": name, "input": tool_input,
                            "caller": {"type": "direct"}}]}})


def run(tmp_path, calls, command, cwd=CWD, raw_prefix=""):
    transcript = tmp_path / "t.jsonl"
    transcript.write_text(raw_prefix + "\n".join(line(n, i, c) for n, i, c in calls) + "\n")
    payload = {"tool_name": "Bash", "cwd": cwd, "transcript_path": str(transcript),
               "tool_input": {"command": command}}
    out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return out.stdout


def bash(c, cwd=CWD):
    return ("Bash", {"command": c, "description": "d"}, cwd)


def denied(out):
    data = json.loads(out)["hookSpecificOutput"]
    assert data["permissionDecision"] == "deny"
    assert "grep -n -B" in data["permissionDecisionReason"]


def test_grep_then_sed_same_file_denied(tmp_path):
    denied(run(tmp_path, [bash("grep -n foo app/a.py")], "sed -n '10,20p' app/a.py"))


def test_rg_then_sed_denied(tmp_path):
    denied(run(tmp_path, [bash("rg -n foo app/a.py")], "sed -n 10p app/a.py"))


def test_grep_tool_path_then_sed_denied(tmp_path):
    calls = [("Grep", {"pattern": "foo", "path": CWD + "/app/a.py"}, CWD)]
    denied(run(tmp_path, calls, "sed -n '5,9p' app/a.py"))


def test_same_command_grep_then_sed_denied(tmp_path):
    denied(run(tmp_path, [], "grep -n foo a.py && sed -n '3,9p' a.py"))


def test_current_call_in_transcript_is_not_its_own_history(tmp_path):
    cmd = "sed -n '3,9p' a.py"
    assert run(tmp_path, [bash(cmd)], cmd) == ""


def test_current_call_in_transcript_is_skipped_but_grep_before_it_counts(tmp_path):
    cmd = "sed -n '3,9p' a.py"
    denied(run(tmp_path, [bash("grep -n foo a.py"), bash(cmd)], cmd))


def test_different_file_allowed(tmp_path):
    assert run(tmp_path, [bash("grep -n foo a.py")], "sed -n '3,9p' b.py") == ""


def test_grep_older_than_three_calls_allowed(tmp_path):
    calls = [bash("grep -n foo a.py"), bash("ls"), bash("ls"), bash("ls")]
    assert run(tmp_path, calls, "sed -n '3,9p' a.py") == ""


def test_grep_three_calls_back_denied(tmp_path):
    calls = [bash("grep -n foo a.py"), bash("ls"), bash("ls")]
    denied(run(tmp_path, calls, "sed -n '3,9p' a.py"))


def test_same_basename_other_directory_allowed(tmp_path):
    assert run(tmp_path, [bash("grep -n foo x/a.py")], "sed -n '3,9p' y/a.py") == ""


def test_absolute_and_relative_same_file_denied(tmp_path):
    denied(run(tmp_path, [bash("grep -n foo " + CWD + "/a.py")], "sed -n '3p' a.py"))


def test_sed_reading_a_pipe_allowed(tmp_path):
    assert run(tmp_path, [bash("grep -n foo a.py")], "grep -n foo a.py | sed -n '3,9p'") == ""


def test_sed_substitution_allowed(tmp_path):
    assert run(tmp_path, [bash("grep -n foo a.py")], "sed -n 's/a/b/p' a.py") == ""


def test_bad_transcript_allows(tmp_path):
    assert run(tmp_path, [], "sed -n '3p' a.py", raw_prefix="not json\n") == ""
    payload = {"tool_name": "Bash", "tool_input": {"command": "sed -n '3p' a.py"},
               "transcript_path": str(tmp_path / "missing.jsonl")}
    out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True)
    assert out.returncode == 0 and out.stdout == ""


def test_garbage_stdin_allows():
    out = subprocess.run([sys.executable, HOOK], input="{", capture_output=True, text=True)
    assert out.returncode == 0 and out.stdout == ""


def test_grep_after_sed_in_same_command_allowed(tmp_path):
    assert run(tmp_path, [], "sed -n '3,9p' a.py; grep -n foo a.py") == ""


def test_heredoc_body_is_not_a_command(tmp_path):
    body = "python3 - <<'EOF'\ngrep -n foo a.py\nEOF"
    assert run(tmp_path, [bash(body)], "sed -n '3,9p' a.py") == ""
    denied(run(tmp_path, [bash("cat <<EOF\nx\nEOF\ngrep -n foo a.py")], "sed -n '3,9p' a.py"))


def test_cd_in_the_same_command_moves_the_sed_file(tmp_path):
    assert run(tmp_path, [], "cd /repo/a && grep -n foo setup.py; cd /repo/b && sed -n 1,20p setup.py") == ""
    denied(run(tmp_path, [], "cd /repo/a && grep -n foo setup.py; cd /repo/b && sed -n 1,20p ../a/setup.py"))


def test_cd_in_an_earlier_call_moves_its_grep_target(tmp_path):
    calls = [bash("cd /repo/a && grep -n foo setup.py")]
    assert run(tmp_path, calls, "sed -n 1,20p setup.py", cwd="/repo/b") == ""
    denied(run(tmp_path, calls, "sed -n 1,20p /repo/a/setup.py", cwd="/repo/b"))


def test_transcript_cwd_of_an_earlier_call_counts(tmp_path):
    calls = [bash("grep -n foo setup.py", cwd="/repo/a")]
    assert run(tmp_path, calls, "sed -n 1,20p setup.py", cwd="/repo/b") == ""
    denied(run(tmp_path, calls, "sed -n 1,20p /repo/a/setup.py", cwd="/repo/b"))


def test_sed_with_output_to_a_file_allowed(tmp_path):
    assert run(tmp_path, [], "grep -n '^### Task' plan.md; sed -n 155,171p plan.md > brief.md") == ""
    assert run(tmp_path, [], "grep -n x plan.md; sed -n 1,9p plan.md >> brief.md") == ""
    denied(run(tmp_path, [], "grep -n x plan.md; sed -n 1,9p plan.md 2>/dev/null"))


def test_grep_pattern_is_not_a_file(tmp_path):
    assert run(tmp_path, [], "grep -rn README docs/; sed -n 1,5p README") == ""
    assert run(tmp_path, [], "grep -n -A 3 README docs/x.md; sed -n 1,5p README") == ""
    denied(run(tmp_path, [], "grep -n -e foo README; sed -n 1,5p README"))
    denied(run(tmp_path, [], "grep -n -A 3 foo README; sed -n 1,5p README"))
