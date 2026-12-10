#!/bin/bash
# Usage: close-previous.sh <handover-file> [--worktree <path>]... [--wait <seconds>] [--wait-only] [--dry-run]
# Run by the new session of a handover: stops the old claude session and closes its pane once nothing can be lost.
# Exit: 2 usage, 4 no handover link (a worker or split session), 5 old session busy, 6 worktree not clean or
# not pushed, 7 process did not stop, 8 nothing stopped and pane left open, 9 the pane is the new session's own,
# 10 old session stopped but the pane close failed, 11 the link is not for the new session's pane,
# 12 the link lookup failed.
set -u
usage="usage: close-previous.sh <handover-file> [--worktree <path>]... [--wait <seconds>] [--wait-only] [--dry-run]"
bad() { echo "$usage" >&2; exit 2; }
handover= wait=600 dry=0 wait_only=0 worktrees=()
while [ $# -gt 0 ]; do
  case $1 in
    --worktree) [ $# -ge 2 ] && [ -n "$2" ] || bad; worktrees+=("$2"); shift 2 ;;
    --wait) [ $# -ge 2 ] || bad; case $2 in "" | *[!0-9]*) bad ;; esac; wait=$2; shift 2 ;;
    --wait-only) wait_only=1; shift ;;
    --dry-run) dry=1; shift ;;
    -*) bad ;;
    *) [ -z "$handover" ] && [ -n "$1" ] || bad; handover=$1; shift ;;
  esac
done
[ -n "$handover" ] || bad
case $handover in "~/"*) handover=$HOME${handover#"~"} ;; esac
state=${SESSION_STATE_DIR:-$HOME/.claude/session-state}
sessions=${CLAUDE_SESSIONS_DIR:-$HOME/.claude/sessions}
sep=$'\x1f'

# The newest handover link to this file names the old session.
link=$(python3 -I - "$state/links" "$handover" <<'PY'
import glob, json, os, sys
d, handover = sys.argv[1:3]
want = {os.path.abspath(handover), os.path.realpath(handover)}
best = None
for p in glob.glob(os.path.join(d, "*.json")):
    try:
        links = json.load(open(p))
    except Exception:
        continue
    if not isinstance(links, list):
        continue
    for e in links:
        if not isinstance(e, dict) or e.get("kind") != "handover":
            continue
        at = e.get("at")
        if isinstance(at, bool) or not isinstance(at, (int, float)):
            continue
        hp = e.get("handoverPath")
        if not isinstance(hp, str) or (hp not in want and os.path.realpath(hp) not in want):
            continue
        if best is None or at > best[1]["at"]:
            best = (os.path.basename(p)[:-5], e)
if best:
    s, e = best
    pid = e.get("fromPid")
    pid = str(pid) if isinstance(pid, int) and not isinstance(pid, bool) else ""
    f = lambda k: e.get(k) if isinstance(e.get(k), str) else ""
    print("\x1f".join([s, repr(float(e["at"])), pid, f("fromTty"), f("fromApp"), f("fromItermId"),
                       f("fromTerminalId"), f("toTerminalId")]))
PY
)
lookup=$?
if [ $lookup -ne 0 ]; then
  echo "the link lookup for $handover failed (exit $lookup): nothing stopped, pane left open" >&2
  exit 12
fi
if [ -z "$link" ]; then
  echo "no handover link points at $handover (a worker or split session): nothing to close" >&2
  exit 4
fi
IFS=$sep read -r sid at pid tty app iterm_id term_id to_id <<<"$link"
need() { echo "the link of session $sid has no $1: nothing stopped, pane left open; close the old session by hand" >&2; exit 8; }
[ -n "$pid" ] || need fromPid
[ -n "$tty" ] || need fromTty
case $app in
  Ghostty) ;;
  iTerm2) [ -n "$iterm_id" ] || need fromItermId ;;
  *) need "known fromApp" ;;
esac

# Same walk as calling_proc() in open-pane.sh.
own_tty() {
  local p=$PPID t
  while [ -n "$p" ] && [ "$p" -gt 1 ]; do
    t=$(ps -o tty= -p "$p" | tr -d ' ')
    case $t in "" | "??") ;; *) echo "/dev/$t"; return 0 ;; esac
    p=$(ps -o ppid= -p "$p" | tr -d ' ')
  done
  return 1
}
mine=$(own_tty)
own_iterm=${ITERM_SESSION_ID:-}
own_iterm=${own_iterm#*:}
if [ "$mine" = "$tty" ] || { [ $app = iTerm2 ] && [ "$own_iterm" = "$iterm_id" ]; }; then
  echo "refusing to close pane $tty: it is the new session's own pane" >&2
  exit 9
fi

# An app dialog can block osascript; the alarm survives exec and ends it (macOS has no timeout command).
osa() { perl -e 'alarm shift; exec @ARGV or exit 127' "${CLOSE_PREVIOUS_OSA_TIMEOUT:-20}" osascript - "$@"; }

# The link must point at the pane of the new session; the ids go in as argv, never into AppleScript source.
if [ $app = Ghostty ]; then
  to_tty=
  [ -n "$mine" ] && to_tty=$(osa "$to_id" <<'APPLESCRIPT'
on run argv
  set termId to item 1 of argv
  if application "Ghostty" is not running then return ""
  tell application "Ghostty"
    set matches to every terminal whose id is termId
    if (count of matches) is 0 then return ""
    return tty of (item 1 of matches)
  end tell
end run
APPLESCRIPT
  )
  ok_to=0; [ -n "$mine" ] && [ "$to_tty" = "$mine" ] && ok_to=1
else
  ok_to=0; [ -n "$own_iterm" ] && [ "$own_iterm" = "$to_id" ] && ok_to=1
fi
if [ $ok_to = 0 ]; then
  echo "the newest link to $handover opened pane $to_id, not the pane of the new session: nothing stopped, pane left open" >&2
  exit 11
fi

# Prints each reason the old session is not idle; any error also counts as busy.
blockers() {
  python3 -I - "$state/$sid.json" "$at" "$sessions/$pid.json" "$sid" <<'PY'
import json, sys
p, at, sp, sid = sys.argv[1], float(sys.argv[2]), sys.argv[3], sys.argv[4]
num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
out = []
try:
    r = json.load(open(p))
    if not isinstance(r, dict):
        raise ValueError("not an object")
except Exception as e:
    out.append("session record %s unreadable: %s" % (p, e))
    r = None
if r is not None:
    stop, prompt = r.get("stopAt"), r.get("promptAt", 0)
    if not num(stop) or not num(prompt):
        out.append("session record has no numeric stopAt/promptAt")
    elif not (stop >= prompt and stop > at):
        out.append("turn still running")
    bg = r.get("background") or []
    if not isinstance(bg, list):
        out.append("session record background is not a list")
        bg = []
    for b in bg:
        if not isinstance(b, dict):
            out.append("session record background has a malformed entry")
            continue
        if b.get("status") != "running":
            continue
        desc = str(b.get("description", ""))
        if b.get("type") == "monitor" and ("auto-armed on publish" in desc or "re-armed on session resume" in desc):
            continue
        out.append("running task: %s '%s'" % (b.get("type"), desc))
    if r.get("crons"):
        out.append("recurring cron jobs: %d" % len(r["crons"]))
    if r.get("question") is True:
        out.append("the last turn ended on a question to the user")
try:
    s = json.load(open(sp))
    if not isinstance(s, dict):
        raise ValueError("not an object")
    if s.get("sessionId") != sid:
        out.append("the process now runs session %s" % s.get("sessionId"))
    elif s.get("status") != "idle":
        out.append("process status %s" % s.get("status"))
except Exception as e:
    out.append("process record %s unreadable: %s" % (sp, e))
print("\n".join(out))
sys.exit(1 if out else 0)
PY
}
busy_exit() {
  echo "session $sid is not idle$1:" >&2
  printf '%s\n' "$busy" | sed 's/^/  /' >&2
  exit 5
}
# Claude Code removes sessions/<pid>.json when the process exits, so a dead pid must not wait as "busy".
old_alive() {
  local ptty pcmd
  read -r ptty pcmd <<<"$(ps -o tty=,command= -p "$pid" 2>/dev/null)"
  pcmd=${pcmd%% *}
  [ -n "$ptty" ] && [ "/dev/$ptty" = "$tty" ] && [ "${pcmd##*/}" = claude ]
}
ended() { echo "old session $sid already ended; pane left open" >&2; exit 8; }
deadline=$((SECONDS + wait))
while :; do
  old_alive || ended
  busy=$(blockers 2>&1) && break
  [ -n "$busy" ] || busy="idle check failed"
  left=$((deadline - SECONDS))
  [ $left -le 0 ] && busy_exit " after ${wait}s"
  step=${CLOSE_PREVIOUS_POLL:-5}
  [ $left -lt $step ] && step=$left
  sleep "$step"
done

if [ $wait_only = 1 ]; then
  echo "old session: $sid"
  transcript=$(ls "$HOME"/.claude/projects/*/"$sid".jsonl 2>/dev/null | head -n 1)
  echo "transcript: ${transcript:-not found}"
  exit 0
fi

# Each worktree is clean and its HEAD is on a remote branch.
for wt in ${worktrees[@]+"${worktrees[@]}"}; do
  if ! st=$(git -C "$wt" status --porcelain 2>&1); then
    echo "worktree $wt: git status failed: $st" >&2; exit 6
  fi
  [ -z "$st" ] || { echo "worktree $wt: uncommitted changes" >&2; exit 6; }
  remote=$(git -C "$wt" branch -r --contains HEAD 2>/dev/null)
  [ -n "$remote" ] || { echo "worktree $wt: unpushed commits (HEAD is on no remote branch)" >&2; exit 6; }
done

# The pid still runs claude on the old tty (guards against pid reuse).
old_alive || ended

# A prompt can arrive during the checks above, so check once more right before the stop.
busy=$(blockers 2>&1) || { [ -n "$busy" ] || busy="idle check failed"; busy_exit " any more"; }

# A link written before open-pane.sh recorded fromTerminalId: the old claude still holds fromTty, so find the pane by it.
if [ $app = Ghostty ] && [ -z "$term_id" ]; then
  term_id=$(osa "$tty" <<'APPLESCRIPT'
on run argv
  set ttyPath to item 1 of argv
  if application "Ghostty" is not running then return ""
  tell application "Ghostty"
    set matches to every terminal whose tty is ttyPath
    if (count of matches) is not 1 then return ""
    return id of (item 1 of matches)
  end tell
end run
APPLESCRIPT
  )
  case $term_id in "" | *$'\n'*)
    echo "the link of session $sid has no fromTerminalId and no single Ghostty pane has fromTty $tty: nothing stopped, pane left open" >&2
    exit 8 ;;
  esac
fi

if [ $dry = 1 ]; then
  echo "would stop pid $pid (session $sid), then close $app pane $tty"
  exit 0
fi

kill -TERM "$pid" 2>/dev/null
end=$((SECONDS + ${CLOSE_PREVIOUS_KILL_WAIT:-15}))
while kill -0 "$pid" 2>/dev/null; do
  if [ $SECONDS -ge $end ]; then
    echo "pid $pid (session $sid) did not stop after SIGTERM: pane $tty left open" >&2
    exit 7
  fi
  sleep 0.5
done

if [ $app = iTerm2 ]; then
  reply=$(osa "$iterm_id" "$tty" <<'APPLESCRIPT'
on run argv
  set targetId to item 1 of argv
  set ttyPath to item 2 of argv
  if application "iTerm2" is not running then return "no-iterm"
  tell application "iTerm2"
    repeat with w in windows
      repeat with t in tabs of w
        repeat with s in sessions of t
          if id of s is targetId then
            if tty of s is not ttyPath then return "tty-mismatch"
            close s
            return "ok"
          end if
        end repeat
      end repeat
    end repeat
  end tell
  return "no-terminal"
end run
APPLESCRIPT
  )
else
  reply=$(osa "$term_id" "$tty" <<'APPLESCRIPT'
on run argv
  set termId to item 1 of argv
  set ttyPath to item 2 of argv
  if application "Ghostty" is not running then return "no-ghostty"
  tell application "Ghostty"
    set matches to every terminal whose id is termId
    if (count of matches) is 0 then return "no-terminal"
    set t to item 1 of matches
    if tty of t is not ttyPath then return "tty-mismatch"
    close t
  end tell
  return "ok"
end run
APPLESCRIPT
  )
fi

if [ "$reply" = ok ]; then
  echo "closed session $sid and pane $tty"
else
  echo "old session $sid stopped, but pane $tty was not closed ($app reply: ${reply:-none})" >&2
  exit 10
fi
