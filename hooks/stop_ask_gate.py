#!/usr/bin/env python3
"""Stop hook: block a turn that ends by asking leave for a routine step inside the task.
PreToolUse on AskUserQuestion: deny an ask whose every recommended option is a routine mechanics default."""
import json
import os
import re
import time

import hooklib

SIDE_EFFECTS = True
REWRITES = False
FAIL_MODE = "open"

ASK = re.compile(r"\b(shall i|should i|do you want me to|want me to|would you like me to|ok(ay)? to|"
                 r"may i|can i go ahead|ready for me to)\b", re.I)
REAL_DECISION = re.compile(r"\b(production|prod|delete|remove|drop|force|merge|migrat\w*|send|post|upload|"
                           r"submit|e-?mail|publish|design|which|rotate|revert|staging|approv\w*|"
                           r"do you know)\b|, or\b|\bor (is|are|do|does|should|would|will)\b", re.I)
REASON = ("Your last message ends by asking leave for a step inside the agreed task. Do the step now, "
          "then report it. If it needs the user (a design decision, a production write, a delete, a push "
          "to a shared branch, or a send for the user), end the turn again with one line that says why.")
GAP = re.compile(r"\b(accept\w*|skip\w*|defer\w*|later|park\w*|duplicate|intended|clos(e|ing)|label\w*|"
                 r"text|wording|icon|rename|layout|ux|behaviou?r|scope|leave|instead|chang\w*|default|hide|"
                 r"show)\b", re.I)
RECOMMEND = re.compile(r"\b(i recommend|i suggest|i'd suggest|my recommendation|i propose)\b", re.I)
ROUTINE_STEP = re.compile(r"\b(fix(ing)? (it |this |them )?(now|here|in this pr)|fil(e|ing) (a |an |the )?"
                          r"(linear )?issues?|keep(ing)? the test|run(ning)? the (tests?|suite|checks?|stress tests)|"
                          r"wait(ing)? for (the |a )?(heavy[- ]queue |queue )?(slot|queue|gate|lock)|"
                          r"next queued (task|job))\b", re.I)
ASK_REASON = ("Every recommended option in this ask is a routine mechanics default (a wait for the heavy "
              "queue, the next queued job, a Linear issue for a finding, a staging or sandbox test). "
              "Do not ask: do the step and list it under My decisions in the report.")
DESTRUCTIVE = (r"import\w*|sync\w*|env[- ]?(set|var\w*)|(re)?seed\w*|reset\w*|wip(e|ing)|truncat\w*|"
               r"overwrit\w*|purg\w*|clean\w*")
NOT_ROUTINE = re.compile(r"\b(accept\w*|skip\w*|defer\w*|later|park\w*|duplicate|intended|clos(e|ing)|"
                         r"drop\w*|delet\w*|remove|revert\w*|merge|push\w*|force|publish|send|upload|post|"
                         r"production|prod|live|deployed|label\w*|text|wording|icon|rename|layout|design|"
                         r"approv\w*|migrat\w*|decision|principle|password|secret|no|not|don't|"
                         r"separate|follow-?up|next pr|assign\w*|" + DESTRUCTIVE + r")\b", re.I)
ASK_NOT_ROUTINE = re.compile(r"\b(drop|delet\w*|merge|push\w*|force|send|upload|migrat\w*|production|prod|"
                             r"design|approv\w*|decision|principle|password|secret|deploy\w*|restart\w*|rotat\w*|"
                             r"stop|kill\w*|config\w*|bill\w*|cost\w*|customer\w*|client\w*|" + DESTRUCTIVE + r")\b",
                             re.I)
TEST_WORK = re.compile(r"\b(agent (run|check)s?|screenshots?)\b|"
                       r"\brun\b.{0,40}\b(tests?|checks?|stress tests)\b|\btake\b.{0,20}\bshots\b", re.I)
AGENT_SUBJECT = re.compile(r"\b(I|me|my|an agent|you want me)\b|(^|[.?!]\s+)(run|take)\b", re.I)
SHARED = re.compile(r"\b(another session|other sessions?|teammate)\b", re.I)
SAFE_PLACE = re.compile(r"\b(staging|sandbox|local)\b", re.I)
UNSAFE_PLACE = re.compile(r"\b(live|deployed|production|prod)\b", re.I)


def routine_question(item):
    if not isinstance(item, dict) or not isinstance(item.get("options"), list):
        return False
    text = item.get("question")
    recommended = [o for o in item["options"] if isinstance(o, dict)
                   and str(o.get("label", "")).rstrip().endswith("(Recommended)")]
    if len(recommended) != 1 or not isinstance(text, str):
        return False
    label = recommended[0]["label"].rstrip()[:-len("(Recommended)")].strip()
    if NOT_ROUTINE.search(f"{label} {recommended[0].get('description') or ''}") or ASK_NOT_ROUTINE.search(text):
        return False
    if re.match(r"\s*should\b", text, re.I):
        return False
    if re.match(r"(keep )?wait", label, re.I):
        return bool(re.search(r"\b(heavy|gate|slot|queue|lock)\b", text, re.I))
    if re.search(r"\b(next|queued)\b.*\b(job|task)\b", text, re.I) and re.search(r"\b(which|pick)\b", text, re.I):
        return True
    if re.search(r"\bissues?\b", label, re.I):
        return bool(re.search(r"\b(gaps?|findings?|audit|file)\b", text, re.I)) and "only" not in label.lower()
    if re.match(r"(yes|run|local|sandbox)\b", label, re.I) and TEST_WORK.search(text) and AGENT_SUBJECT.search(text) \
            and not SHARED.search(text):
        return bool(SAFE_PLACE.search(label)) or (bool(SAFE_PLACE.search(text)) and not UNSAFE_PLACE.search(text))
    return False


def ask_question(payload, env):
    if payload.get("tool_name") != "AskUserQuestion":
        return None
    questions = (payload.get("tool_input") or {}).get("questions")
    if not isinstance(questions, list) or not questions or not all(routine_question(q) for q in questions):
        log("ask", "allow", env)
        return None
    log("ask", "deny", env)
    return {"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": ASK_REASON}}


def last_text(payload):
    msg = payload.get("last_assistant_message")
    if isinstance(msg, str) and msg.strip():
        return msg, "payload"
    path = payload.get("transcript_path")
    if not path or not os.path.exists(path):
        return None, None
    text = None
    with open(path, errors="ignore") as f:
        for line in f:
            if '"assistant"' not in line:
                continue
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if r.get("type") != "assistant" or r.get("isSidechain"):
                continue
            parts = [b.get("text", "") for b in r.get("message", {}).get("content") or []
                     if isinstance(b, dict) and b.get("type") == "text" and b.get("text", "").strip()]
            if parts:
                text = parts[-1]
    return text, "transcript"


def log(source, verdict, env):
    if hooklib.past_deadline(env):
        return
    try:
        d = os.path.join(env.get("TMPDIR", "/tmp"), "claude-stop-ask")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "log"), "a") as f:
            f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {source} {verdict}\n")
    except OSError:
        pass


def handle(payload, env):
    if not isinstance(payload, dict):
        return None
    if payload.get("hook_event_name") == "PreToolUse":
        return ask_question(payload, env)
    if payload.get("stop_hook_active") or env.get("CLAUDE_CODE_SESSION_ATTENDED") == "0":
        return None
    text, source = last_text(payload)
    if not text:
        return None
    paragraph = text.strip().split("\n\n")[-1].strip()
    lines = [x for x in paragraph.splitlines() if x.strip()]
    if not lines or not lines[-1].rstrip().endswith("?"):
        log(source, "pass", env)
        return None
    asks = ASK.search(paragraph) or (RECOMMEND.search(paragraph) and ROUTINE_STEP.search(paragraph))
    if not asks or REAL_DECISION.search(paragraph) or GAP.search(paragraph):
        log(source, "pass", env)
        return None
    log(source, "block", env)
    return {"decision": "block", "reason": REASON}


def main():
    hooklib.run(handle)


if __name__ == "__main__":
    main()
