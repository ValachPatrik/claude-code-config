"""hookserver.py: the real server on a free port, real HTTP requests, test gate modules in a temp folder."""
import http.client
import json
import os
import subprocess
import sys
import textwrap
import threading
import time
import urllib.parse

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import hookserver  # noqa: E402
import hookserver_groups  # noqa: E402
from hookserver_test_fixture import PRE_SWITCH_SETTINGS  # noqa: E402


def write_gate(folder, name, body, side=False, rewrites=False, fail="open"):
    path = os.path.join(str(folder), name + ".py")
    with open(path, "w") as f:
        f.write(f"SIDE_EFFECTS = {side}\nREWRITES = {rewrites}\nFAIL_MODE = {fail!r}\n\n")
        f.write(textwrap.dedent(body))
    return path


def bump(path, seconds=2):
    stat = os.stat(path)
    os.utime(path, (stat.st_atime + seconds, stat.st_mtime + seconds))


@pytest.fixture
def serve():
    servers = []

    def start(hooks_dir, groups, **options):
        options.setdefault("reload_interval", 0.0)
        server = hookserver.HookServer(("127.0.0.1", 0), hooks_dir=str(hooks_dir), groups=groups, **options)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return server.server_address[1]

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def post(port, path, payload, headers=None, host=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    sent = {"Content-Type": "application/json", "X-Claude-Hook": "1"} if headers is None else headers
    if host is not None:
        conn.putrequest("POST", path, skip_host=True)
        conn.putheader("Host", host)
        body = json.dumps(payload).encode()
        for key, value in sent.items():
            conn.putheader(key, value)
        conn.putheader("Content-Length", str(len(body)))
        conn.endheaders(body)
    else:
        conn.request("POST", path, body=json.dumps(payload), headers=sent)
    response = conn.getresponse()
    data = response.read()
    conn.close()
    return response.status, (json.loads(data) if data else None)


def bash(command, session="s1", **extra):
    return {"cwd": "/tmp", "hook_event_name": "PreToolUse", "permission_mode": "default", "session_id": session,
            "tool_input": {"command": command, "description": "d"}, "tool_name": "Bash",
            "tool_use_id": "toolu_1", "transcript_path": os.devnull, **extra}


DENY = '''
def handle(payload, env):
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": "no from %s"}}
'''

MARK = '''
import os
MARKER = %r

def handle(payload, env):
    open(MARKER, "a").write(payload["tool_input"]["command"] + "\\n")
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "marked"}}
'''

CONTEXT = '''
def handle(payload, env):
    return {"systemMessage": "msg %s", "hookSpecificOutput": {"hookEventName": "PreToolUse",
                                                              "additionalContext": "ctx %s"}}
'''


def test_deny_wins_and_no_side_effect_gate_runs(tmp_path, serve):
    marker = tmp_path / "marker.txt"
    write_gate(tmp_path, "mark", MARK % str(marker), side=True)
    write_gate(tmp_path, "ctx", CONTEXT % ("c", "c"))
    write_gate(tmp_path, "deny_a", DENY % "a")
    write_gate(tmp_path, "deny_b", DENY % "b")
    port = serve(tmp_path, {"pre": {"g": ["mark.py", "ctx.py", "deny_a.py", "deny_b.py"]}})
    status, out = post(port, "/pre/g", bash("ls"))
    assert status == 200
    assert out == {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                          "permissionDecisionReason": "no from a"}}
    assert not marker.exists()


def test_a_deny_from_a_side_effect_gate_stops_the_later_ones(tmp_path, serve):
    marker = tmp_path / "marker.txt"
    write_gate(tmp_path, "deny_se", DENY % "se", side=True)
    write_gate(tmp_path, "mark", MARK % str(marker), side=True)
    port = serve(tmp_path, {"pre": {"g": ["deny_se.py", "mark.py"]}})
    status, out = post(port, "/pre/g", bash("ls"))
    assert out["hookSpecificOutput"]["permissionDecisionReason"] == "no from se"
    assert not marker.exists()


def test_texts_join_in_group_order_and_no_allow_is_added(tmp_path, serve):
    marker = tmp_path / "marker.txt"
    write_gate(tmp_path, "ctx_a", CONTEXT % ("a", "a"))
    write_gate(tmp_path, "mark", MARK % str(marker), side=True)
    write_gate(tmp_path, "ctx_c", CONTEXT % ("c", "c"))
    write_gate(tmp_path, "silent", "def handle(payload, env):\n    return None\n")
    port = serve(tmp_path, {"pre": {"g": ["ctx_a.py", "mark.py", "silent.py", "ctx_c.py"]}})
    status, out = post(port, "/pre/g", bash("ls"))
    assert status == 200
    assert out == {"systemMessage": "msg a\nmsg c",
                   "hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "ctx a\nmarked\nctx c"}}
    assert marker.read_text() == "ls\n"


def test_no_gate_answer_gives_an_empty_object(tmp_path, serve):
    write_gate(tmp_path, "silent", "def handle(payload, env):\n    return None\n")
    port = serve(tmp_path, {"pre": {"g": ["silent.py"]}})
    assert post(port, "/pre/g", bash("ls")) == (200, {})


REWRITE = '''
SEEN = %r

def handle(payload, env):
    tool_input = payload["tool_input"]
    open(SEEN, "a").write(tool_input["command"] + "\\n")
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "rewrote %s",
                                   "updatedInput": dict(tool_input, command=tool_input["command"] + " %s")}}
'''


def test_rewrite_chain(tmp_path, serve):
    seen = tmp_path / "seen.txt"
    write_gate(tmp_path, "one", REWRITE % (str(seen), "one", "one"), rewrites=True)
    write_gate(tmp_path, "two", REWRITE % (str(seen), "two", "two"), side=True, rewrites=True)
    port = serve(tmp_path, {"pre": {"g": ["one.py", "two.py"]}})
    status, out = post(port, "/pre/g", bash("echo x"))
    assert out == {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "rewrote one\nrewrote two",
                                          "updatedInput": {"command": "echo x one two", "description": "d"}}}
    assert seen.read_text() == "echo x\necho x one\n"


def test_allow_from_a_gate_passes_with_the_rewrite(tmp_path, serve):
    write_gate(tmp_path, "allow", '''
def handle(payload, env):
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow",
                                   "permissionDecisionReason": "fine"}}
''')
    write_gate(tmp_path, "ask", '''
def handle(payload, env):
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask",
                                   "permissionDecisionReason": "check"}}
''')
    write_gate(tmp_path, "one", REWRITE % (str(tmp_path / "seen.txt"), "one", "one"), rewrites=True)
    port = serve(tmp_path, {"pre": {"g": ["allow.py", "one.py"], "h": ["allow.py", "ask.py"]}})
    status, out = post(port, "/pre/g", bash("echo x"))
    assert out["hookSpecificOutput"] == {"hookEventName": "PreToolUse", "permissionDecision": "allow",
                                         "permissionDecisionReason": "fine", "additionalContext": "rewrote one",
                                         "updatedInput": {"command": "echo x one", "description": "d"}}
    status, out = post(port, "/pre/h", bash("echo x"))
    assert out["hookSpecificOutput"] == {"hookEventName": "PreToolUse", "permissionDecision": "ask",
                                         "permissionDecisionReason": "check"}


SLOW = '''
import time

def handle(payload, env):
    time.sleep(%s)
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "slow done"}}
'''


def test_time_limit(tmp_path, serve):
    write_gate(tmp_path, "slow_guard", SLOW % 3, fail="deny")
    write_gate(tmp_path, "slow_hint", SLOW % 3)
    write_gate(tmp_path, "ctx", CONTEXT % ("c", "c"))
    port = serve(tmp_path, {"pre": {"guard": ["slow_guard.py"], "hint": ["slow_hint.py", "ctx.py"]}},
                 gate_timeout=0.5)
    start = time.monotonic()
    status, out = post(port, "/pre/guard", bash("ls"))
    assert time.monotonic() - start < 2
    assert out == {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                          "permissionDecisionReason": "hookserver: slow_guard failed: timed out after 0.5 s"}}
    start = time.monotonic()
    status, out = post(port, "/pre/hint", bash("ls"))
    assert time.monotonic() - start < 2
    assert out == {"systemMessage": "msg c", "hookSpecificOutput": {"hookEventName": "PreToolUse",
                                                                    "additionalContext": "ctx c"}}


def test_route_answers_within_its_budget(tmp_path, serve):
    write_gate(tmp_path, "slow_a", SLOW % 3)
    write_gate(tmp_path, "slow_b", SLOW % 3)
    write_gate(tmp_path, "guard", "def handle(payload, env):\n    return None\n", fail="deny")
    port = serve(tmp_path, {"pre": {"g": ["slow_a.py", "slow_b.py", "guard.py"]}}, gate_timeout=0.8, route_budget=1.0)
    start = time.monotonic()
    status, out = post(port, "/pre/g", bash("ls"))
    assert time.monotonic() - start < 1.8
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert out["hookSpecificOutput"]["permissionDecisionReason"].startswith("hookserver: guard failed: timed out")


RAISE = '''
def handle(payload, env):
    raise ValueError("boom")
'''


def test_gate_raises(tmp_path, serve):
    write_gate(tmp_path, "boom_guard", RAISE, fail="deny")
    write_gate(tmp_path, "boom_hint", RAISE)
    write_gate(tmp_path, "bad_type", "def handle(payload, env):\n    return 'text'\n", fail="deny")
    write_gate(tmp_path, "ctx", CONTEXT % ("c", "c"))
    port = serve(tmp_path, {"pre": {"guard": ["boom_guard.py"], "hint": ["boom_hint.py", "ctx.py"],
                                    "typed": ["bad_type.py"]},
                            "prompt": ["boom_guard.py"]})
    status, out = post(port, "/pre/guard", bash("ls"))
    assert out == {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                          "permissionDecisionReason": "hookserver: boom_guard failed: ValueError: boom"}}
    status, out = post(port, "/pre/hint", bash("ls"))
    assert out == {"systemMessage": "msg c", "hookSpecificOutput": {"hookEventName": "PreToolUse",
                                                                    "additionalContext": "ctx c"}}
    status, out = post(port, "/pre/typed", bash("ls"))
    assert out["hookSpecificOutput"]["permissionDecisionReason"] == "hookserver: bad_type failed: handle() gave str"
    status, out = post(port, "/prompt", {"hook_event_name": "UserPromptSubmit", "prompt": "hi", "session_id": "s1"})
    assert (status, out) == (200, {})


def test_prompt_and_post_routes_fail_open(tmp_path, serve):
    write_gate(tmp_path, "boom_guard", RAISE, fail="deny")
    write_gate(tmp_path, "slow_guard", SLOW % 2, fail="deny")
    write_gate(tmp_path, "broken_guard", "def handle(payload, env)\n", fail="deny")
    write_gate(tmp_path, "ctx", CONTEXT % ("c", "c"))
    routes = ["boom_guard.py", "slow_guard.py", "broken_guard.py", "missing_guard.py", "ctx.py"]
    port = serve(tmp_path, {"post": {"p": routes}, "prompt": routes}, gate_timeout=0.3)
    prompt = {"hook_event_name": "UserPromptSubmit", "prompt": "hi", "session_id": "s1"}
    for path, payload in (("/prompt", prompt), ("/post/p", dict(bash("ls"), hook_event_name="PostToolUse"))):
        status, out = post(port, path, payload)
        assert status == 200
        assert "decision" not in out, (path, out)
        assert out["hookSpecificOutput"] == {"hookEventName": "PreToolUse", "additionalContext": "ctx c"}


VERSION = '''
def handle(payload, env):
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "%s"}}
'''


def test_gate_with_syntax_error_keeps_last_good(tmp_path, serve):
    path = write_gate(tmp_path, "gate", VERSION % "v1")
    port = serve(tmp_path, {"pre": {"g": ["gate.py"]}})
    assert post(port, "/pre/g", bash("ls"))[1]["hookSpecificOutput"]["additionalContext"] == "v1"
    write_gate(tmp_path, "gate", "def handle(payload, env)\n    return None\n")
    bump(path)
    status, out = post(port, "/pre/g", bash("ls"))
    assert status == 200
    assert out["hookSpecificOutput"]["additionalContext"] == "v1"
    assert out["systemMessage"].startswith("hookserver: gate failed to load; the last good version stays: SyntaxError")
    status, out = post(port, "/pre/g", bash("ls"))
    assert out == {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "v1"}}
    write_gate(tmp_path, "gate", VERSION % "v2")
    bump(path, 4)
    assert post(port, "/pre/g", bash("ls"))[1] == {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                                                           "additionalContext": "v2"}}


def test_gate_that_never_loaded_uses_the_fail_mode_in_its_file(tmp_path, serve):
    write_gate(tmp_path, "broken_guard", "def handle(payload, env)\n", fail="deny")
    write_gate(tmp_path, "broken_hint", "def handle(payload, env)\n")
    write_gate(tmp_path, "ctx", CONTEXT % ("c", "c"))
    port = serve(tmp_path, {"pre": {"guard": ["broken_guard.py"], "hint": ["broken_hint.py", "ctx.py"]}})
    status, out = post(port, "/pre/guard", bash("ls"))
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert out["hookSpecificOutput"]["permissionDecisionReason"].startswith(
        "hookserver: broken_guard failed: SyntaxError")
    status, out = post(port, "/pre/hint", bash("ls"))
    assert out["hookSpecificOutput"] == {"hookEventName": "PreToolUse", "additionalContext": "ctx c"}
    assert out["systemMessage"].startswith("msg c\nhookserver: broken_hint failed to load; it does not run: SyntaxError")
    assert post(port, "/pre/hint", bash("ls"))[1]["systemMessage"] == "msg c"


def test_changed_helper_module_reloads_the_gate(tmp_path, serve):
    helper = tmp_path / "hookserver_test_helper_x.py"
    helper.write_text("TEXT = 'old'\n")
    write_gate(tmp_path, "uses_helper", '''
import hookserver_test_helper_x

def handle(payload, env):
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": hookserver_test_helper_x.TEXT}}
''')
    sys.path.insert(0, str(tmp_path))
    try:
        port = serve(tmp_path, {"pre": {"g": ["uses_helper.py"]}})
        assert post(port, "/pre/g", bash("ls"))[1]["hookSpecificOutput"]["additionalContext"] == "old"
        helper.write_text("TEXT = 'new'\n")
        bump(str(helper))
        assert post(port, "/pre/g", bash("ls"))[1]["hookSpecificOutput"]["additionalContext"] == "new"
    finally:
        sys.path.remove(str(tmp_path))
        sys.modules.pop("hookserver_test_helper_x", None)


def test_reload_check_waits_for_its_interval(tmp_path, serve):
    path = write_gate(tmp_path, "gate", VERSION % "v1")
    port = serve(tmp_path, {"pre": {"g": ["gate.py"]}}, reload_interval=1.0)
    assert post(port, "/pre/g", bash("ls"))[1]["hookSpecificOutput"]["additionalContext"] == "v1"
    write_gate(tmp_path, "gate", VERSION % "v2")
    bump(path)
    assert post(port, "/pre/g", bash("ls"))[1]["hookSpecificOutput"]["additionalContext"] == "v1"
    time.sleep(1.1)
    assert post(port, "/pre/g", bash("ls"))[1]["hookSpecificOutput"]["additionalContext"] == "v2"


def test_host_and_header_refusal(tmp_path, serve):
    marker = tmp_path / "marker.txt"
    write_gate(tmp_path, "mark", MARK % str(marker), side=True)
    port = serve(tmp_path, {"pre": {"g": ["mark.py"]}})
    good = f"127.0.0.1:{port}"
    assert post(port, "/pre/g", bash("ls"), headers={"Content-Type": "application/json"})[0] == 403
    assert post(port, "/pre/g", bash("ls"), headers={"X-Claude-Hook": "0"})[0] == 403
    assert post(port, "/pre/g", bash("ls"), host=f"localhost:{port}")[0] == 403
    assert post(port, "/pre/g", bash("ls"), host="evil.example:80")[0] == 403
    assert post(port, "/pre/g", bash("ls"), host="127.0.0.1:1")[0] == 403
    assert not marker.exists()
    assert post(port, "/pre/g", bash("ls"), host=good)[0] == 200
    assert marker.read_text() == "ls\n"


def test_unknown_route_and_bad_body(tmp_path, serve):
    write_gate(tmp_path, "ctx", CONTEXT % ("c", "c"))
    port = serve(tmp_path, {"pre": {"g": ["ctx.py"]}, "post": {"p": ["ctx.py"]}})
    assert post(port, "/pre/nope", bash("ls"))[0] == 404
    assert post(port, "/post/g", bash("ls"))[0] == 404
    assert post(port, "/prompt", bash("ls"))[0] == 404
    assert post(port, "/other", bash("ls"))[0] == 404
    assert post(port, "/post/p", ["not", "an", "object"])[0] == 400


def raw_post(port, path, headers, body=b""):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    conn.putrequest("POST", path, skip_host=True, skip_accept_encoding=True)
    for key, value in {"Host": f"127.0.0.1:{port}", "X-Claude-Hook": "1", **headers}.items():
        conn.putheader(key, value)
    conn.endheaders(body)
    response = conn.getresponse()
    data = response.read()
    conn.close()
    return response.status, (json.loads(data) if data else None)


def test_pre_route_denies_a_body_it_cannot_judge(tmp_path, serve):
    marker = tmp_path / "marker.txt"
    write_gate(tmp_path, "mark", MARK % str(marker), side=True)
    port = serve(tmp_path, {"pre": {"g": ["mark.py"]}})
    chunk = json.dumps(bash("cat .env")).encode()
    cases = [
        ({}, b""),
        ({"Content-Length": "0"}, b""),
        ({"Content-Length": "-1"}, b""),
        ({"Transfer-Encoding": "chunked"}, b"%x\r\n%s\r\n0\r\n\r\n" % (len(chunk), chunk)),
        ({"Content-Length": "5"}, b"{not "),
        ({"Content-Length": "2"}, b"[]"),
        ({"Content-Length": "2"}, b"{}"),
    ]
    for headers, body in cases:
        status, out = raw_post(port, "/pre/g", headers, body)
        assert status == 200, headers
        assert out["hookSpecificOutput"]["permissionDecision"] == "deny", headers
        assert out["hookSpecificOutput"]["permissionDecisionReason"].startswith(
            "hookserver: request failed: the body has no tool call, so the server cannot check the call"), headers
    assert len(cases) == 7
    assert not marker.exists()
    assert post(port, "/pre/g", bash("ls"))[0] == 200
    assert marker.read_text() == "ls\n"


ENV_ECHO = '''
import json, os, time

def handle(payload, env):
    time.sleep(0.5)
    with open(os.path.join(env["TMPDIR"], "seen.txt"), "w") as f:
        f.write(payload["session_id"])
    left = env.pop("HOOK_DEADLINE") - time.monotonic()
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": " ".join(
        [payload["session_id"], json.dumps(env, sort_keys=True), str(2 < left < 3)])}}
'''


def test_two_parallel_requests_from_two_sessions(tmp_path, serve):
    write_gate(tmp_path, "env_echo", ENV_ECHO, side=True)
    port = serve(tmp_path, {"pre": {"g": ["env_echo.py"]}})
    dirs = {name: tmp_path / name for name in ("a", "b")}
    for folder in dirs.values():
        folder.mkdir()
    barrier = threading.Barrier(2)
    answers = {}

    def call(name):
        headers = {"X-Claude-Hook": "1", "X-Env-Tmpdir": str(dirs[name]), "X-Env-Project-Dir": "/proj/" + name,
                   "X-Env-Attended": "1", "X-Env-Entrypoint": "cli" if name == "a" else "sdk-cli"}
        barrier.wait()
        answers[name] = post(port, "/pre/g", bash("ls", session="sess-" + name), headers=headers)

    start = time.monotonic()
    threads = [threading.Thread(target=call, args=(name,)) for name in dirs]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert time.monotonic() - start < 0.95
    env_a = {"CLAUDE_CODE_SESSION_ATTENDED": "1", "TMPDIR": str(dirs["a"])}
    env_b = {"CLAUDE_CODE_SESSION_ATTENDED": "0", "TMPDIR": str(dirs["b"])}
    assert answers["a"][1]["hookSpecificOutput"]["additionalContext"] == f"sess-a {json.dumps(env_a, sort_keys=True)} True"
    assert answers["b"][1]["hookSpecificOutput"]["additionalContext"] == f"sess-b {json.dumps(env_b, sort_keys=True)} True"
    assert (dirs["a"] / "seen.txt").read_text() == "sess-a"
    assert (dirs["b"] / "seen.txt").read_text() == "sess-b"


ENV_ONLY = '''
import json

def handle(payload, env):
    env.pop("HOOK_DEADLINE")
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": json.dumps(env, sort_keys=True)}}
'''


# Header values recorded from Claude Code 2.1.335: interactive gives "cli", `claude -p` gives "sdk-cli".
# X-Env-Attended carries the Claude process env, not the hook value, so the server ignores it.
@pytest.mark.parametrize("entrypoint,kind,stale,expected", [
    ("cli", "", "", "1"),
    ("cli", "", "0", "1"),
    ("sdk-cli", "", "1", "0"),
    ("sdk-cli", "", "", "0"),
    ("sdk-ts", "", "", "0"),
    ("cli", "bg", "1", "0"),
    ("cli", "daemon-worker", "", "0"),
    ("claude-vscode", "", "1", None),
    ("", "", "0", None),
])
def test_attended_comes_from_the_entrypoint(tmp_path, serve, entrypoint, kind, stale, expected):
    write_gate(tmp_path, "env_only", ENV_ONLY)
    port = serve(tmp_path, {"pre": {"g": ["env_only.py"]}})
    headers = {"X-Claude-Hook": "1", "X-Env-Entrypoint": entrypoint, "X-Env-Session-Kind": kind,
               "X-Env-Attended": stale, "X-Env-Project-Dir": "/proj"}
    env = json.loads(post(port, "/pre/g", bash("ls"), headers=headers)[1]["hookSpecificOutput"]["additionalContext"])
    assert env == ({} if expected is None else {"CLAUDE_CODE_SESSION_ATTENDED": expected})


SETTINGS_TO_GROUP = {
    ("PreToolUse", "Bash|Edit|Write|MultiEdit|NotebookEdit|Agent|Monitor|mcp__claude-in-chrome__.*"): ("pre", "skill"),
    ("PreToolUse", "Bash"): ("pre", "bash"),
    ("PreToolUse", "Bash|Monitor"): ("pre", "bash-monitor"),
    ("PreToolUse", "AskUserQuestion"): ("pre", "ask"),
    ("PreToolUse", "Agent"): ("pre", "agent"),
    ("PreToolUse", "mcp__linear__save_issue"): ("pre", "linear"),
    ("PreToolUse", "Read|Grep|Monitor"): ("pre", "env"),
    ("PostToolUse", None): ("post", "all"),
    ("PostToolUse", "Skill|Read"): ("post", "skill-read"),
    ("UserPromptSubmit", None): ("prompt", None),
}
STAY_COMMANDS = {"tab_name.py", "sync-config.sh"}


def test_groups_match_the_settings_hooks():
    with open(os.path.join(HERE, "..", "settings.example.json")) as f:
        hooks = json.load(f)["hooks"]
    routed = set()
    for event in ("PreToolUse", "PostToolUse", "UserPromptSubmit"):
        for group in hooks[event]:
            for h in group["hooks"]:
                if h["type"] == "command":
                    assert os.path.basename(h["command"].split()[0]) in STAY_COMMANDS
                    continue
                parts = urllib.parse.urlparse(h["url"]).path.strip("/").split("/")
                key = (parts[0], parts[1] if len(parts) > 1 else None)
                assert key == SETTINGS_TO_GROUP[(event, group.get("matcher"))]
                assert ("onFailure" in h) == (event == "PreToolUse")
                routed.add(key)
    groups = hookserver_groups.GROUPS
    actual = {("pre", g) for g in groups["pre"]} | {("post", g) for g in groups["post"]} | {("prompt", None)}
    assert routed == actual
    assert len(routed) == 10
    bash = groups["pre"]["bash"]
    assert bash.index("push_deps_gate.py") < bash.index("heavy_job_gate.py")


def test_every_group_gate_has_the_contract():
    files = {f for listing in [*hookserver_groups.GROUPS["pre"].values(), *hookserver_groups.GROUPS["post"].values(),
                               hookserver_groups.GROUPS["prompt"]] for f in listing}
    assert len(files) == 18
    server = hookserver.HookServer(("127.0.0.1", 0), hooks_dir=HERE, groups=hookserver_groups.GROUPS)
    try:
        for name in sorted(files):
            module = server.gates.module(name)
            assert module is not None, name
            assert callable(module.handle), name
            assert isinstance(module.SIDE_EFFECTS, bool) and isinstance(module.REWRITES, bool), name
            assert module.FAIL_MODE in ("deny", "open"), name
    finally:
        server.server_close()


def test_real_gates_over_http(tmp_path, serve):
    port = serve(HERE, hookserver_groups.GROUPS)
    sessions = {name: tmp_path / name for name in ("a", "b")}
    for folder in sessions.values():
        folder.mkdir()
    headers = {"X-Claude-Hook": "1", "X-Env-Tmpdir": str(sessions["a"])}
    status, out = post(port, "/pre/bash-monitor", bash("git commit --no-verify -m x"), headers=headers)
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "Git hooks must run." in out["hookSpecificOutput"]["permissionDecisionReason"]
    status, out = post(port, "/pre/bash", bash("cat " + "." + "env"), headers=headers)
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "secret" in out["hookSpecificOutput"]["permissionDecisionReason"]
    barrier = threading.Barrier(2)
    answers = {}

    def edit(name):
        payload = {"cwd": "/tmp", "hook_event_name": "PreToolUse", "permission_mode": "default",
                   "session_id": "real-" + name, "tool_name": "Edit", "tool_use_id": "toolu_1",
                   "tool_input": {"file_path": "/tmp/x.py", "old_string": "a", "new_string": "b"},
                   "transcript_path": os.devnull}
        barrier.wait()
        answers[name] = post(port, "/pre/skill", payload,
                             headers={"X-Claude-Hook": "1", "X-Env-Tmpdir": str(sessions[name])})

    threads = [threading.Thread(target=edit, args=(name,)) for name in sessions]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    for name, folder in sessions.items():
        assert answers[name][1]["hookSpecificOutput"]["permissionDecision"] == "deny"
        stored = [f for f in os.listdir(folder / "claude-skill-gate") if f.endswith(".json")]
        assert stored == [f"real-{name}.json"]


OFF = os.path.join(HERE, "hookserver-off.sh")


def run_off(home, *args, script=OFF):
    env = dict(os.environ, HOME=str(home))
    return subprocess.run(["bash", script, *args], capture_output=True, text=True, env=env)


EVENTS = ("PreToolUse", "PostToolUse", "UserPromptSubmit")


def block_lines(lines, event):
    """Line range of one hooks event block in a settings text with 2-space indent."""
    start = lines.index(f'    "{event}": [')
    end = next(i for i in range(start, len(lines)) if lines[i] in ("    ]", "    ],"))
    return start, end


def switched_text(original):
    """The real settings.json text with the 3 event blocks swapped for the HTTP blocks of the md."""
    with open(os.path.join(HERE, "settings-http-hooks.md")) as f:
        http = [json.loads(b.split("```", 1)[0]) for b in f.read().split("```json\n")[1:]][1]
    lines = original.split("\n")
    for event in sorted(EVENTS, key=lambda e: block_lines(lines, e)[0], reverse=True):
        start, end = block_lines(lines, event)
        body = json.dumps(http[event], indent=2).split("\n")
        comma = "," if lines[end].endswith(",") else ""
        lines[start:end + 1] = [f'    "{event}": ' + body[0], *("    " + b for b in body[1:-1]), "    " + body[-1] + comma]
    return "\n".join(lines)


@pytest.fixture
def home(tmp_path):
    (tmp_path / ".claude").mkdir()
    original = PRE_SWITCH_SETTINGS
    (tmp_path / ".claude" / "settings.json").write_text(original)
    return tmp_path, original


def test_off_script_puts_back_the_command_hooks(home):
    folder, original = home
    settings = folder / ".claude" / "settings.json"
    out = run_off(folder, "--save")
    assert out.returncode == 0, out.stderr
    backup = json.loads((folder / ".claude" / "settings.command-hooks.json").read_text())
    data = json.loads(original)
    assert backup == {e: data["hooks"][e] for e in EVENTS}
    switched = switched_text(original)
    assert sum(h["type"] == "http" for e in EVENTS for g in json.loads(switched)["hooks"][e] for h in g["hooks"]) == 10
    settings.write_text(switched)
    out = run_off(folder)
    assert out.returncode == 0, out.stderr
    text = settings.read_text()
    assert text == original
    after = json.loads(text)
    assert {e: after["hooks"][e] for e in EVENTS} == backup
    lines, before = text.split("\n"), switched.split("\n")
    for event in EVENTS:
        start, end = block_lines(lines, event)
        lines[start:end + 1] = [event]
        start, end = block_lines(before, event)
        before[start:end + 1] = [event]
    assert lines == before
    assert (folder / ".claude" / "settings.before-hookserver-off.json").read_text() == switched
    assert f"To undo: cp {folder}/.claude/settings.before-hookserver-off.json {folder}/.claude/settings.json" in out.stdout
    again = run_off(folder)
    assert again.returncode == 0 and "Nothing to do" in again.stdout
    assert settings.read_text() == original


def test_off_script_runs_when_the_hook_code_is_broken(home, tmp_path_factory):
    folder, original = home
    assert run_off(folder, "--save").returncode == 0
    settings = folder / ".claude" / "settings.json"
    settings.write_text(switched_text(original))
    broken = tmp_path_factory.mktemp("broken")
    script = broken / "hookserver-off.sh"
    script.write_text(open(OFF).read())
    for name in ("hooklib.py", "hookserver.py", "json.py", "os.py"):
        (broken / name).write_text("raise SystemExit('broken module imported')\n")
    env = dict(os.environ, HOME=str(folder), PYTHONPATH=str(broken))
    out = subprocess.run(["bash", str(script)], capture_output=True, text=True, env=env, cwd=str(broken))
    assert out.returncode == 0, out.stderr
    assert settings.read_text() == original


def test_off_script_changes_nothing_on_bad_input(home):
    folder, original = home
    settings = folder / ".claude" / "settings.json"
    switched = switched_text(original)
    settings.write_text(switched)
    out = run_off(folder)
    assert out.returncode != 0 and "nothing changed" in out.stderr and "kickstart" in out.stderr
    assert run_off(folder, "--save").returncode != 0
    assert not (folder / ".claude" / "settings.command-hooks.json").exists()
    settings.write_text(original)
    assert run_off(folder, "--save").returncode == 0
    settings.write_text('{"hooks": \n')
    out = run_off(folder)
    assert out.returncode != 0 and "nothing changed" in out.stderr
    assert settings.read_text() == '{"hooks": \n'
    assert not (folder / ".claude" / "settings.before-hookserver-off.json").exists()


def test_settings_doc_entries_match_the_groups():
    with open(os.path.join(HERE, "settings-http-hooks.md")) as f:
        blocks = [json.loads(b.split("```", 1)[0]) for b in f.read().split("```json\n")[1:]]
    keys, hooks = blocks
    assert keys == {"allowedHttpHookUrls": ["http://127.0.0.1:47800/*"],
                    "httpHookAllowedEnvVars": ["TMPDIR", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_KIND"]}
    routes = {f"/pre/{g}" for g in hookserver_groups.GROUPS["pre"]} | {f"/post/{g}" for g in hookserver_groups.GROUPS["post"]}
    routes.add("/prompt")
    found = set()
    for event, groups in hooks.items():
        for group in groups:
            for entry in group["hooks"]:
                if entry["type"] != "http":
                    assert os.path.basename(entry["command"].split()[0]) in STAY_COMMANDS
                    continue
                found.add(entry["url"].removeprefix("http://127.0.0.1:47800"))
                assert entry["timeout"] == 10
                assert entry["headers"]["X-Claude-Hook"] == "1"
                assert entry["allowedEnvVars"] == ["TMPDIR", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_KIND"]
                assert entry["headers"] == {"X-Claude-Hook": "1", "X-Env-Tmpdir": "$TMPDIR",
                                            "X-Env-Entrypoint": "$CLAUDE_CODE_ENTRYPOINT",
                                            "X-Env-Session-Kind": "$CLAUDE_CODE_SESSION_KIND"}
                assert entry.get("onFailure") == ("block" if event == "PreToolUse" else None)
    assert found == routes
    assert len(found) == 10


LATE = '''
import time
import hooklib
FILE = %r

def handle(payload, env):
    time.sleep(1.0)
    if %s and hooklib.past_deadline(env):
        return None
    open(FILE, "w").write("late")
    return None
'''


def test_timed_out_gate_skips_its_side_effect(tmp_path, serve):
    checked, unchecked = tmp_path / "checked.txt", tmp_path / "unchecked.txt"
    write_gate(tmp_path, "late", LATE % (str(checked), True), side=True, fail="deny")
    write_gate(tmp_path, "late_control", LATE % (str(unchecked), False), side=True, fail="deny")
    port = serve(tmp_path, {"pre": {"g": ["late.py"], "control": ["late_control.py"]}}, gate_timeout=0.4)
    status, out = post(port, "/pre/g", bash("ls"))
    assert out["hookSpecificOutput"]["permissionDecisionReason"] == "hookserver: late failed: timed out after 0.4 s"
    assert not checked.exists()
    assert post(port, "/pre/control", bash("ls"))[1]["hookSpecificOutput"]["permissionDecision"] == "deny"
    time.sleep(1.0)
    assert unchecked.read_text() == "late"
    assert not checked.exists()


def test_time_limit_comes_from_the_gate(tmp_path, serve):
    write_gate(tmp_path, "long", "TIME_LIMIT = 5\n" + SLOW % 4, fail="deny")
    write_gate(tmp_path, "short", SLOW % 4, fail="deny")
    port = serve(tmp_path, {"pre": {"long": ["long.py"], "short": ["short.py"]}})
    assert post(port, "/pre/long", bash("ls"))[1] == {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                                                               "additionalContext": "slow done"}}
    status, out = post(port, "/pre/short", bash("ls"))
    assert out["hookSpecificOutput"]["permissionDecisionReason"] == "hookserver: short failed: timed out after 3 s"


def test_load_message_does_not_change_the_gate_answer(tmp_path, serve):
    write_gate(tmp_path, "constant", '''
ANSWER = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                 "permissionDecisionReason": "constant"}}

def handle(payload, env):
    return ANSWER
''')
    write_gate(tmp_path, "broken", "def handle(payload, env)\n")
    port = serve(tmp_path, {"pre": {"g": ["constant.py", "broken.py"]}})
    expected = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                       "permissionDecisionReason": "constant"}}
    first = post(port, "/pre/g", bash("ls"))[1]
    assert first["systemMessage"].startswith("hookserver: broken failed to load")
    assert post(port, "/pre/g", bash("ls"))[1] == expected


JUST_LATE = '''
import time

def handle(payload, env):
    time.sleep(max(0.0, env["HOOK_DEADLINE"] - time.monotonic()) + 0.02)
    return None
'''


def test_answer_after_the_deadline_counts_as_a_time_out(tmp_path, serve):
    write_gate(tmp_path, "just_late", JUST_LATE, fail="deny")
    write_gate(tmp_path, "just_late_hint", JUST_LATE)
    write_gate(tmp_path, "ctx", CONTEXT % ("c", "c"))
    port = serve(tmp_path, {"pre": {"guard": ["just_late.py"], "hint": ["just_late_hint.py", "ctx.py"]}},
                 gate_timeout=0.3)
    status, out = post(port, "/pre/guard", bash("ls"))
    assert out == {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                          "permissionDecisionReason": "hookserver: just_late failed: timed out after 0.3 s"}}
    assert post(port, "/pre/hint", bash("ls"))[1] == {"systemMessage": "msg c", "hookSpecificOutput": {
        "hookEventName": "PreToolUse", "additionalContext": "ctx c"}}


def test_a_burst_of_48_parallel_requests_all_get_an_answer(tmp_path, serve):
    write_gate(tmp_path, "ctx", CONTEXT % ("c", "c"))
    port = serve(tmp_path, {"pre": {"g": ["ctx.py"]}})
    barrier = threading.Barrier(48)
    results = []

    def call():
        barrier.wait()
        try:
            results.append(post(port, "/pre/g", bash("ls"))[0])
        except OSError as error:
            results.append(type(error).__name__)

    threads = [threading.Thread(target=call) for _ in range(48)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(results) == 48
    assert results == [200] * 48


def test_a_hanging_import_during_reload_does_not_stop_the_routes(tmp_path, serve):
    path = write_gate(tmp_path, "gate", VERSION % "v1")
    write_gate(tmp_path, "other", VERSION % "other")
    port = serve(tmp_path, {"pre": {"a": ["gate.py"], "b": ["other.py"]}})
    assert post(port, "/pre/a", bash("ls"))[1]["hookSpecificOutput"]["additionalContext"] == "v1"
    write_gate(tmp_path, "gate", "import time\ntime.sleep(6)\n" + VERSION % "v2")
    bump(path)
    answers = {}

    def call(name, route):
        start = time.monotonic()
        status, out = post(port, route, bash("ls"))
        answers[name] = (status, out["hookSpecificOutput"]["additionalContext"], time.monotonic() - start)

    first = threading.Thread(target=call, args=("first", "/pre/a"))
    first.start()
    time.sleep(0.2)
    call("other", "/pre/b")
    call("again", "/pre/a")
    first.join()
    assert len(answers) == 3
    for name, (status, text, seconds) in answers.items():
        assert (status, text) == (200, "other" if name == "other" else "v1"), name
        assert seconds < 2, name
