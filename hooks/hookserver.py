#!/usr/bin/env python3
"""One resident HTTP server for the tool-call and prompt gates: POST /pre/<group>, /post/<group>, /prompt."""
import copy
import importlib.util
import json
import os
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOOKS_DIR = os.path.dirname(os.path.abspath(__file__))
if HOOKS_DIR not in sys.path:
    sys.path.insert(0, HOOKS_DIR)
import hooklib  # noqa: E402

PORT = 47800
GATE_TIMEOUT = 3.0
ROUTE_BUDGET = 8.0
RELOAD_INTERVAL = 1.0
RELOAD_WAIT = 1.0
LATE_GRACE = 0.05
ENV_HEADERS = {"X-Env-Tmpdir": "TMPDIR"}
HEADLESS_KINDS = ("bg", "daemon", "daemon-worker")
DECISION_RANK = {"allow": 0, "ask": 1, "defer": 2, "deny": 3}
FAIL_MODE_LINE = re.compile(r"""^FAIL_MODE\s*=\s*["'](deny|open)["']""", re.M)


def log(text):
    sys.stderr.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}\n")
    sys.stderr.flush()


def watched_files(hooks_dir):
    names = [n for n in os.listdir(hooks_dir) if n.endswith(".py") and not n.startswith("test_") and n != "conftest.py"]
    stamps = {}
    for name in names:
        try:
            stamps[name] = os.stat(os.path.join(hooks_dir, name)).st_mtime_ns
        except OSError:
            pass
    return stamps


def file_fail_mode(path):
    try:
        with open(path) as f:
            found = FAIL_MODE_LINE.search(f.read())
    except OSError:
        found = None
    return found.group(1) if found else "deny"


class Gates:
    """Gate modules by file name. A reload makes new modules; a gate that fails to load keeps its last good one."""

    def __init__(self, hooks_dir, names, reload_interval):
        self.hooks_dir = hooks_dir
        self.names = sorted(set(names))
        self.reload_interval = reload_interval
        self.lock = threading.Lock()
        self.messages_lock = threading.Lock()
        self.modules = {}
        self.errors = {}
        self.unsent = {}
        self.loads = 0
        self.checked = time.monotonic()
        self.stamps = watched_files(hooks_dir)
        self.load_all()

    def load_all(self):
        self.loads += 1
        for name in list(sys.modules) if self.loads > 1 else []:
            path = getattr(sys.modules.get(name), "__file__", None) or ""
            if os.path.dirname(os.path.abspath(path)) == self.hooks_dir and name != __name__:
                sys.modules.pop(name, None)
        modules = dict(self.modules)
        for name in self.names:
            path = os.path.join(self.hooks_dir, name)
            try:
                spec = importlib.util.spec_from_file_location(f"hookserver_gate_{self.loads}_{name[:-3]}", path)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
            except BaseException as error:
                text = f"{type(error).__name__}: {error}"
                with self.messages_lock:
                    if self.errors.get(name) != text:
                        self.unsent[name] = text
                        log(f"{name} failed to load: {text}")
                    self.errors[name] = text
                continue
            modules[name] = module
            with self.messages_lock:
                self.errors.pop(name, None)
                self.unsent.pop(name, None)
        self.modules = modules

    def maybe_reload(self):
        """A changed file loads in a thread; while a load takes longer than RELOAD_WAIT, the old modules answer."""
        if time.monotonic() - self.checked < self.reload_interval or not self.lock.acquire(blocking=False):
            return
        try:
            self.checked = time.monotonic()
            stamps = watched_files(self.hooks_dir)
            changed = stamps != self.stamps
            self.stamps = stamps
        except BaseException:
            self.lock.release()
            raise
        if not changed:
            self.lock.release()
            return
        loader = threading.Thread(target=self.load_and_release, daemon=True)
        loader.start()
        loader.join(RELOAD_WAIT)

    def load_and_release(self):
        try:
            self.load_all()
        finally:
            self.lock.release()

    def module(self, name):
        return self.modules.get(name)

    def take_load_messages(self, names):
        with self.messages_lock:
            sent = [n for n in names if n in self.unsent]
            return [f"hookserver: {n[:-3]} failed to load; "
                    f"{'the last good version stays' if n in self.modules else 'it does not run'}: {self.unsent.pop(n)}"
                    for n in sent]


def attended(entrypoint, kind):
    """CLAUDE_CODE_SESSION_ATTENDED as a command hook gets it, from the Claude process values; None if not known."""
    if kind in HEADLESS_KINDS or entrypoint.startswith("sdk-"):
        return "0"
    return "1" if entrypoint == "cli" else None


def is_deny(out):
    special = out.get("hookSpecificOutput")
    return (isinstance(special, dict) and special.get("permissionDecision") == "deny") or out.get("decision") == "block"


def failure_answer(gate, error):
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": f"hookserver: {gate} failed: {error}"}}


def call_with_limit(function, payload, env, limit, deadline):
    box = {}

    def target():
        try:
            box["out"] = function(payload, env)
        except BaseException as error:
            box["error"] = error
        box["done"] = time.monotonic()

    if limit <= 0:
        return None, f"timed out after {limit:g} s"
    worker = threading.Thread(target=target, daemon=True)
    worker.start()
    worker.join(max(0.0, deadline - time.monotonic()) + LATE_GRACE)
    if worker.is_alive() or box.get("done", deadline + 1) > deadline:
        return None, f"timed out after {limit:g} s"
    if "error" in box:
        error = box["error"]
        return None, f"{type(error).__name__}: {error}"
    out = box.get("out")
    if out is not None and not isinstance(out, dict):
        return None, f"handle() gave {type(out).__name__}"
    return out, None


def merge(outs, tool_input, rewrote):
    answer, special = {}, {}
    contexts, messages = [], []
    for out in outs:
        for key, value in out.items():
            if key == "systemMessage":
                messages.append(value)
            elif key == "hookSpecificOutput" and isinstance(value, dict):
                for inner, item in value.items():
                    if inner == "additionalContext":
                        contexts.append(item)
                    elif inner == "updatedInput":
                        continue
                    elif inner == "permissionDecision":
                        if DECISION_RANK.get(item, -1) > DECISION_RANK.get(special.get(inner), -1):
                            special[inner] = item
                            special.pop("permissionDecisionReason", None)
                            if "permissionDecisionReason" in value:
                                special["permissionDecisionReason"] = value["permissionDecisionReason"]
                    elif inner == "permissionDecisionReason":
                        continue
                    else:
                        special.setdefault(inner, item)
            else:
                answer.setdefault(key, value)
    contexts = [c for c in contexts if c]
    if contexts:
        special["additionalContext"] = "\n".join(contexts)
    if rewrote:
        special["updatedInput"] = tool_input
    if special:
        answer["hookSpecificOutput"] = special
    if messages:
        answer["systemMessage"] = "\n".join(m for m in messages if m)
    return answer


class HookServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128

    def __init__(self, address, hooks_dir=HOOKS_DIR, groups=None, gate_timeout=GATE_TIMEOUT,
                 route_budget=ROUTE_BUDGET, reload_interval=RELOAD_INTERVAL):
        if groups is None:
            import hookserver_groups
            groups = hookserver_groups.GROUPS
        self.hooks_dir = os.path.abspath(hooks_dir)
        self.groups = {"pre": groups.get("pre", {}), "post": groups.get("post", {}), "prompt": groups.get("prompt")}
        self.gate_timeout = gate_timeout
        self.route_budget = route_budget
        names = [n for kind in ("pre", "post") for files in self.groups[kind].values() for n in files]
        names += self.groups["prompt"] or []
        self.gates = Gates(self.hooks_dir, names, reload_interval)
        super().__init__(address, Handler)

    def files(self, kind, group):
        if kind == "prompt":
            return self.groups["prompt"] if group is None else None
        return self.groups[kind].get(group) if group else None

    def run_route(self, kind, files, payload, env):
        self.gates.maybe_reload()
        deadline = time.monotonic() + self.route_budget
        gates = [(name, self.gates.module(name)) for name in files]
        first = [g for g in gates
                 if g[1] is None or not (getattr(g[1], "SIDE_EFFECTS", True) or getattr(g[1], "REWRITES", True))]
        later = [g for g in gates if g not in first]
        outs = {}
        tool_input = payload.get("tool_input")
        rewrote = False
        for phase in (first, later):
            for name, module in phase:
                gate = name[:-3]
                if module is None:
                    error = self.gates.errors.get(name, "not loaded")
                    if kind == "pre" and file_fail_mode(os.path.join(self.hooks_dir, name)) == "deny":
                        return failure_answer(gate, error)
                    continue
                request = copy.deepcopy(payload)
                if tool_input is not None:
                    request["tool_input"] = copy.deepcopy(tool_input)
                limit = round(min(getattr(module, "TIME_LIMIT", self.gate_timeout), deadline - time.monotonic()), 3)
                call_deadline = time.monotonic() + limit
                call_env = dict(env, **{hooklib.DEADLINE: call_deadline})
                out, error = call_with_limit(module.handle, request, call_env, limit, call_deadline)
                if error is not None:
                    log(f"{gate} failed: {error}")
                    if kind == "pre" and getattr(module, "FAIL_MODE", "deny") == "deny":
                        return failure_answer(gate, error)
                    continue
                if not out:
                    continue
                if is_deny(out):
                    return out
                updated = (out.get("hookSpecificOutput") or {}).get("updatedInput")
                if isinstance(updated, dict):
                    tool_input, rewrote = updated, True
                outs[name] = out
        return merge([outs[name] for name, _ in gates if name in outs], tool_input, rewrote)


class Handler(BaseHTTPRequestHandler):
    timeout = 10

    def log_message(self, *args):
        pass

    def answer(self, status, body=None):
        data = json.dumps(body).encode() if body is not None else b""
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        server = self.server
        port = server.server_address[1]
        if self.headers.get("Host") != f"127.0.0.1:{port}" or self.headers.get("X-Claude-Hook") != "1":
            return self.answer(403)
        parts = self.path.split("?")[0].strip("/").split("/")
        kind, group = parts[0], (parts[1] if len(parts) == 2 else None)
        files = server.files(kind, group) if kind in ("pre", "post", "prompt") and len(parts) <= 2 else None
        if files is None:
            return self.answer(404)
        try:
            length = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(length)) if length > 0 else None
        except ValueError:
            payload = None
        if kind == "pre" and not (isinstance(payload, dict) and isinstance(payload.get("tool_name"), str)):
            reason = "the body has no tool call, so the server cannot check the call"
            return self.answer(200, failure_answer("request", reason))
        if not isinstance(payload, dict):
            return self.answer(400)
        env = {key: self.headers[header] for header, key in ENV_HEADERS.items() if self.headers.get(header)}
        value = attended(self.headers.get("X-Env-Entrypoint", ""), self.headers.get("X-Env-Session-Kind", ""))
        if value is not None:
            env["CLAUDE_CODE_SESSION_ATTENDED"] = value
        try:
            out = server.run_route(kind, files, payload, env)
        except Exception as error:
            log(f"{self.path} failed: {type(error).__name__}: {error}")
            out = failure_answer("route", f"{type(error).__name__}: {error}") if kind == "pre" else {}
        texts = server.gates.take_load_messages(files)
        if texts:
            out = dict(out)
            out["systemMessage"] = "\n".join(filter(None, [out.get("systemMessage"), *texts]))
        self.answer(200, out)


def main():
    port = int(os.environ.get("HOOKSERVER_PORT") or PORT)
    server = HookServer(("127.0.0.1", port))
    log(f"hookserver listens on 127.0.0.1:{port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
