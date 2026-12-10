import io
import json
import os
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import hooklib  # noqa: E402

ENV_KEYS = ("TMPDIR", "CLAUDE_PROJECT_DIR", "CLAUDE_CODE_SESSION_ATTENDED")


def test_read_payload_parses_json(monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"tool_name": "Bash"}'))
    assert hooklib.read_payload() == {"tool_name": "Bash"}


@pytest.mark.parametrize("text", ["", "  \n", "{bad", "[1]"])
def test_read_payload_empty_or_bad_gives_empty_dict(monkeypatch, text):
    monkeypatch.setattr(sys, "stdin", io.StringIO(text))
    assert hooklib.read_payload() == {}


def test_env_from_os_copies_the_three_keys_only(monkeypatch):
    for key in ENV_KEYS:
        monkeypatch.setenv(key, "v-" + key)
    monkeypatch.setenv("HOME_OTHER", "x")
    assert hooklib.env_from_os() == {key: "v-" + key for key in ENV_KEYS}


def test_env_from_os_omits_missing_keys(monkeypatch):
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("TMPDIR", "/t")
    assert hooklib.env_from_os() == {"TMPDIR": "/t"}


def test_run_prints_output_and_exits_zero(monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"a": 1}'))
    seen = []

    def handle(payload, env):
        seen.append((payload, env))
        return {"x": 2}

    with pytest.raises(SystemExit) as stop:
        hooklib.run(handle)
    assert stop.value.code == 0
    assert json.loads(capsys.readouterr().out) == {"x": 2}
    assert seen[0][0] == {"a": 1}


def test_run_prints_nothing_for_none(monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    with pytest.raises(SystemExit) as stop:
        hooklib.run(lambda payload, env: None)
    assert stop.value.code == 0
    assert capsys.readouterr().out == ""


def test_run_as_real_process(tmp_path):
    script = tmp_path / "gate.py"
    script.write_text(f"import sys\nsys.path.insert(0, {HERE!r})\nimport hooklib\n"
                      "hooklib.run(lambda p, e: {'cwd': p.get('cwd'), 'tmp': e.get('TMPDIR')})\n")
    out = subprocess.run([sys.executable, str(script)], input='{"cwd": "/w"}', capture_output=True, text=True,
                         env=dict(os.environ, TMPDIR="/tt"))
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == {"cwd": "/w", "tmp": "/tt"}


def test_load_config_reads_section_from_env_path(tmp_path, monkeypatch):
    cfg = tmp_path / "c.json"
    cfg.write_text(json.dumps({"heavy": {"kinds": ["x"]}, "other": 1}))
    monkeypatch.setenv("CLAUDE_HOOKS_CONFIG", str(cfg))
    assert hooklib.load_config("heavy", {"kinds": [], "keep": 2}) == {"kinds": ["x"], "keep": 2}


@pytest.mark.parametrize("content", [None, "{bad", "[1]", '{"heavy": 3}'])
def test_load_config_falls_back_to_defaults(tmp_path, monkeypatch, content):
    cfg = tmp_path / "c.json"
    if content is not None:
        cfg.write_text(content)
    monkeypatch.setenv("CLAUDE_HOOKS_CONFIG", str(cfg))
    assert hooklib.load_config("heavy", {"kinds": []}) == {"kinds": []}


def test_load_config_default_path_is_under_home(tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_HOOKS_CONFIG", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".claude" / "hooks").mkdir(parents=True)
    (tmp_path / ".claude" / "hooks" / "config.json").write_text('{"s": {"a": 1}}')
    assert hooklib.load_config("s", {}) == {"a": 1}
