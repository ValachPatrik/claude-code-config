#!/usr/bin/env bash
# Emergency stop for the hook server: put the command-hook blocks back into ~/.claude/settings.json.
# --save (a step of the switch) writes those blocks to the backup file before the switch.
# Uses no hook module, so it runs also when the server code is broken.
set -u
mode=restore
if [ "${1:-}" = "--save" ]; then mode=save; fi
dir="$HOME/.claude"
/usr/bin/python3 -I - "$mode" "$dir/settings.json" "$dir/settings.command-hooks.json" \
  "$dir/settings.before-hookserver-off.json" <<'EOF' || exit 1
import json, os, sys

mode, settings, backup, before = sys.argv[1:5]
EVENTS = ("PreToolUse", "PostToolUse", "UserPromptSubmit")
DECODER = json.JSONDecoder()


def skip(text, i):
    while i < len(text) and text[i] in " \t\r\n":
        i += 1
    return i


def members(text, start):
    """Spans (start, end) of the member values of the JSON object that starts at text[start]."""
    if text[start] != "{":
        raise ValueError(f"no object at {start}")
    spans, i = {}, skip(text, start + 1)
    if text[i] == "}":
        return spans
    while True:
        key, i = DECODER.raw_decode(text, i)
        i = skip(text, i)
        if text[i] != ":":
            raise ValueError(f"no ':' at {i}")
        i = skip(text, i + 1)
        end = DECODER.raw_decode(text, i)[1]
        spans[key] = (i, end)
        i = skip(text, end)
        if text[i] == "}":
            return spans
        if text[i] != ",":
            raise ValueError(f"no ',' at {i}")
        i = skip(text, i + 1)


def event_spans(text):
    hooks = members(text, skip(text, 0)).get("hooks")
    if hooks is None:
        raise ValueError('no "hooks" key')
    spans = members(text, hooks[0])
    missing = [e for e in EVENTS if e not in spans]
    if missing:
        raise ValueError(f"no {', '.join(missing)} block")
    return {e: spans[e] for e in EVENTS}


def http_entries(blocks):
    return [e for e in EVENTS for group in blocks[e] for h in group.get("hooks", []) if h.get("type") == "http"]


def write(path, text):
    with open(path + ".tmp", "w") as f:
        f.write(text)
    os.replace(path + ".tmp", path)


def fail(text):
    sys.exit(f"hookserver-off: {text}; nothing changed.")


try:
    text = open(settings).read()
    data = json.loads(text)
    spans = event_spans(text)
except (OSError, ValueError) as error:
    fail(f"cannot read the hook blocks of {settings} ({error})")

if mode == "save":
    if http_entries(data["hooks"]):
        fail(f"{settings} already has HTTP hooks in {', '.join(sorted(set(http_entries(data['hooks']))))}")
    saved = "{\n" + ",\n".join(f'  "{e}": {text[slice(*spans[e])]}' for e in EVENTS) + "\n}\n"
    if json.loads(saved) != {e: data["hooks"][e] for e in EVENTS}:
        fail("the backup text does not give the same blocks")
    write(backup, saved)
    print(f"hookserver-off: saved the {', '.join(EVENTS)} command hooks of {settings} to {backup}.")
    sys.exit(0)

try:
    saved = open(backup).read()
    blocks = json.loads(saved)
    saved_spans = members(saved, skip(saved, 0))
except (OSError, ValueError) as error:
    fail(f"cannot read the backup {backup} ({error}). "
         "To restart the server instead: launchctl kickstart -k gui/$(id -u)/com.claude.hookserver")
if any(e not in saved_spans for e in EVENTS) or http_entries(blocks):
    fail(f"{backup} does not hold the {', '.join(EVENTS)} command-hook blocks")
if all(data["hooks"][e] == blocks[e] for e in EVENTS):
    print(f"hookserver-off: {settings} already has the command hooks. Nothing to do.")
    sys.exit(0)
new = text
for event in sorted(EVENTS, key=lambda e: spans[e][0], reverse=True):
    start, end = spans[event]
    new = new[:start] + saved[slice(*saved_spans[event])] + new[end:]
try:
    result = json.loads(new)
except ValueError as error:
    fail(f"the edited text is not valid JSON ({error})")
others = lambda d: ({k: v for k, v in d.items() if k != "hooks"},
                    {k: v for k, v in d["hooks"].items() if k not in EVENTS})
if any(result["hooks"][e] != blocks[e] for e in EVENTS) or others(result) != others(data):
    fail("the edited text changed more than the hook blocks")
write(before, text)
write(settings, new)
print(f"hookserver-off: {settings} has the command hooks again, from {backup}.")
print(f"To undo: cp {before} {settings}")
EOF
