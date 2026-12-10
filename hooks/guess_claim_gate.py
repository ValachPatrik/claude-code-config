#!/usr/bin/env python3
"""Stop hook: block once when the last message states a guess ("probably", "I think") as a finding."""
import json
import re
import sys

GUESS = re.compile(r"\b(probably|most likely|likely|presumably|i (think|believe|assume|guess|suspect)|"
                   r"should (be|work|still|now)|seems? to|appears? to|my guess|must be)\b", re.I)
HIDDEN = re.compile(r"```.*?```|`[^`\n]*`|\"[^\"\n]*\"|“[^”\n]*”|„[^“\n]*“", re.S)
LABEL = re.compile(r"\b(not checked|unverified)\b", re.I)
REASON = ("Your last message states a guess as a finding: \"{word}\". Check it now against the code, the "
          "data or a real run, and rewrite the line with that evidence. If no check is possible in this "
          "turn, start the line with \"Not checked:\" and name the check that would settle it.")


def main():
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError:
        return
    if not isinstance(payload, dict) or payload.get("stop_hook_active"):
        return
    text = payload.get("last_assistant_message")
    if not isinstance(text, str):
        return
    for line in HIDDEN.sub("", text).splitlines():
        m = GUESS.search(line)
        if m and not LABEL.search(line):
            print(json.dumps({"decision": "block", "reason": REASON.format(word=m.group(0))}))
            return


if __name__ == "__main__":
    main()
