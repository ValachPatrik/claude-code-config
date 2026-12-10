#!/bin/bash
# Tests for close-previous.sh with a fake osascript, ps and git first in PATH, and real dummy processes.
set -u
here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d)
pids=()
cleanup() { for p in ${pids[@]+"${pids[@]}"}; do kill -9 "$p" 2>/dev/null; done; rm -rf "$work"; }
trap cleanup EXIT
mkdir -p "$work/bin" "$work/pbin"
# Fake osascript: a script with "close " is the pane close (script, args); any other script is the
# query for the tty of the new session's terminal (qscript, qargs).
cat >"$work/bin/osascript" <<'EOF'
#!/bin/bash
script=$(cat)
# FAKE_OSA_HANG=close|query: that call hangs; exec keeps the pid, so the alarm reaches it.
call=query; printf '%s' "$script" | grep -q 'close ' && call=close
if [ "${FAKE_OSA_HANG:-}" = $call ]; then touch "$FAKE_DIR/hung-$call"; exec /bin/sleep 30; fi
if printf '%s' "$script" | grep -q 'whose tty is'; then
  printf '%s\n' "$script" >"$FAKE_DIR/lscript"; printf '%s\n' "$@" >"$FAKE_DIR/largs"; echo "${FAKE_LOOKUP_REPLY-G-OLD}"
elif printf '%s' "$script" | grep -q 'close '; then
  printf '%s\n' "$script" >"$FAKE_DIR/script"; printf '%s\n' "$@" >"$FAKE_DIR/args"; echo "${FAKE_REPLY:-ok}"
else
  printf '%s\n' "$script" >"$FAKE_DIR/qscript"; printf '%s\n' "$@" >"$FAKE_DIR/qargs"; echo "${FAKE_QUERY_REPLY-/dev/ttys500}"
fi
EOF
# Fake ps: a -p lookup with command= is the real ps with the tty column set to $FAKE_PROC_TTY;
# the tty walk of the new session sees $FAKE_OWN_TTY or none.
cat >"$work/bin/ps" <<'EOF'
#!/bin/bash
case "$*" in
  *command=*) out=$(/bin/ps "$@") || exit 1; printf '%s\n' "$out" | awk -v t="${FAKE_PROC_TTY:-??}" '{ $1 = t; print }' ;;
  *tty=*) echo "${FAKE_OWN_TTY:-??}" ;;
  *ppid=*) echo 1 ;;
esac
EOF
# Fake git: with FAKE_GIT_FLIP set, "status" first marks the old session busy (a prompt arrives during the checks).
cat >"$work/bin/git" <<'EOF'
#!/bin/bash
if [ -n "${FAKE_GIT_FLIP:-}" ] && [[ " $* " == *" status "* ]]; then printf '%s' "$FAKE_GIT_FLIP" >"$FAKE_GIT_FLIP_FILE"; fi
exec /usr/bin/git "$@"
EOF
chmod +x "$work/bin/osascript" "$work/bin/ps" "$work/bin/git"
ln -s /bin/sleep "$work/pbin/claude"
real_links_sum() { find "$HOME/.claude/session-state/links" -type f -exec shasum {} + 2>/dev/null | sort | shasum; }
real_sessions_sum() { find "$HOME/.claude/sessions" -name '*.json' -exec shasum {} + 2>/dev/null | sort | shasum; }
real_before=$(real_links_sum)
# Fake python3 for the script only: with FAKE_PY_FAIL set, every run crashes.
mkdir -p "$work/pybin"
printf '#!/bin/bash\n[ -n "${FAKE_PY_FAIL:-}" ] && { echo "Traceback: fake crash" >&2; exit 1; }\nexec %s "$@"\n' "$(command -v python3)" >"$work/pybin/python3"
chmod +x "$work/pybin/python3"
export FAKE_DIR=$work PATH="$work/bin:$PATH" SESSION_STATE_DIR=$work/state CLAUDE_SESSIONS_DIR=$work/sessions
export FAKE_OWN_TTY=ttys500 FAKE_PROC_TTY=ttys777
unset TERM_PROGRAM ITERM_SESSION_ID FAKE_REPLY FAKE_QUERY_REPLY FAKE_LOOKUP_REPLY FAKE_GIT_FLIP
fails=0
check() { if eval "$2"; then echo "ok   $1"; else echo "FAIL $1 [code=$code out=$out]"; fails=$((fails + 1)); fi; }

# Detached through a subshell, so launchd reaps the process and no zombie stays alive for kill -0.
start() { ( "$@" >/dev/null 2>&1 & echo $! >"$work/pid" ); pid=$(cat "$work/pid"); pids+=("$pid"); }
alive() { kill -0 "$1" 2>/dev/null; }

sid=11111111-2222-3333-4444-555555555555
handover="$work/hand it's.md"
printf '# Handover\n' >"$handover"
now=$(python3 -c 'import time; print(time.time())')
at=$(python3 -c "print($now - 100)")

# mklink key=value...: pid, tty (default /dev/ttys777), app (Ghostty), iterm, term (G-OLD), to (T-NEW),
# kind (handover), path, sid, rawat (JSON for "at"). An empty value leaves the field out.
mklink() {
  mkdir -p "$SESSION_STATE_DIR/links"
  python3 -I - "$SESSION_STATE_DIR/links" "$sid" "$handover" "$at" "$@" <<'PY'
import json, os, sys
d, s, path, at = sys.argv[1:5]
kv = dict(a.split("=", 1) for a in sys.argv[5:])
s = kv.get("sid", s)
e = {"kind": kv.get("kind", "handover"), "toTerminalId": kv.get("to", "T-NEW"), "toName": "next",
     "at": json.loads(kv["rawat"]) if "rawat" in kv else float(at), "handoverPath": kv.get("path", path),
     "fromApp": kv.get("app", "Ghostty")}
for k, name, dflt in (("pid", "fromPid", ""), ("tty", "fromTty", "/dev/ttys777"), ("iterm", "fromItermId", ""),
                      ("term", "fromTerminalId", "G-OLD")):
    v = kv.get(k, dflt)
    if v:
        e[name] = int(v) if k == "pid" else v
p = os.path.join(d, s + ".json")
links = json.load(open(p)) if os.path.exists(p) else []
links.append(e)
json.dump(links, open(p, "w"))
PY
}
# mkstate <stopAt offset from now> <promptAt offset> [background json] [extra fields json]
mkstate() {
  mkdir -p "$SESSION_STATE_DIR"
  python3 -I - "$SESSION_STATE_DIR/$sid.json" "$now" "$1" "$2" "${3:-[]}" "${4:-null}" <<'PY'
import json, sys
p, now, so, po, bg, extra = sys.argv[1:7]
r = {"stopAt": float(now) + float(so), "promptAt": float(now) + float(po), "background": json.loads(bg)}
r.update(json.loads(extra) or {})
json.dump(r, open(p, "w"))
PY
}
# mksess <pid> <session id> <status>: the record Claude Code keeps in ~/.claude/sessions/<pid>.json
mksess() {
  mkdir -p "$CLAUDE_SESSIONS_DIR"
  printf '{"pid": %s, "sessionId": "%s", "procStart": "Sun Nov 29 10:00:00 2026", "status": "%s"}' "$1" "$2" "$3" >"$CLAUDE_SESSIONS_DIR/$1.json"
}
reset() { rm -rf "$SESSION_STATE_DIR" "$CLAUDE_SESSIONS_DIR" "$work/args" "$work/script" "$work/qargs" "$work/qscript" "$work/largs" "$work/lscript"; }
# ready [mklink args]: an idle old session whose link points at the claude process $cpid.
ready() { reset; mkstate -10 -50; mksess "$cpid" "$sid" idle; mklink pid="$cpid" "$@"; }
run() { out=$("$here/close-previous.sh" "$@" 2>&1); code=$?; }
start "$work/pbin/claude" 300; cpid=$pid

# Link lookup
reset; mkstate -10 -50
run "$handover" --wait 0
check "no link: exit 4" '[ $code -eq 4 ]'
check "no link: names the handover file" 'printf "%s" "$out" | grep -qF "hand it'"'"'s.md"'
ready kind=worker
run "$handover" --wait 0
check "a worker link does not count: exit 4" '[ $code -eq 4 ]'
ready kind=split
run "$handover" --wait 0
check "a split link does not count: exit 4" '[ $code -eq 4 ]'
ready path="$work/other.md"
run "$handover" --wait 0
check "a link to another file does not count: exit 4" '[ $code -eq 4 ]'
ready
mklink pid="$cpid" sid=22222222-2222-3333-4444-555555555555 rawat='"9999999999"'
mklink pid="$cpid" sid=33333333-2222-3333-4444-555555555555 rawat=null
run "$handover" --wait 0 --dry-run
check "links with a non-numeric at are skipped, the valid link is used" '[ $code -eq 0 ] && printf "%s" "$out" | grep -qF "$sid"'

n=0
for args in '' '--wait' '"$handover" --wait x' '"$handover" --worktree' '"$handover" --bogus' '"$handover" "$handover"'; do
  reset; n=$((n + 1))
  out=$(eval "\"$here/close-previous.sh\" $args" 2>&1); code=$?
  check "bad arguments ($args) exit 2" '[ $code -eq 2 ] && printf "%s" "$out" | grep -q "^usage:"'
done
check "bad-argument loop ran 6 items" '[ $n -eq 6 ]'

# Malformed links (empty fields must not shift the others)
ready pid=
run "$handover" --wait 0
check "link without fromPid: exit 8 names fromPid, nothing closed" '[ $code -eq 8 ] && printf "%s" "$out" | grep -q fromPid && [ ! -e "$work/args" ] && alive $cpid'
ready tty=
run "$handover" --wait 0
check "link without fromTty: exit 8, nothing closed" '[ $code -eq 8 ] && printf "%s" "$out" | grep -q fromTty && [ ! -e "$work/args" ]'
ready term=
FAKE_LOOKUP_REPLY= run "$handover" --wait 0
check "Ghostty link without fromTerminalId, no terminal on fromTty: exit 8, nothing stopped or closed" '[ $code -eq 8 ] && printf "%s" "$out" | grep -q fromTty && [ ! -e "$work/args" ] && alive $cpid'
ready term=
FAKE_LOOKUP_REPLY=$'G-A\nG-B' run "$handover" --wait 0
check "Ghostty link without fromTerminalId, two terminals on fromTty: exit 8, nothing stopped" '[ $code -eq 8 ] && [ ! -e "$work/args" ] && alive $cpid'
ready app=iTerm2 term= iterm= to=SESS-NEW
ITERM_SESSION_ID=w0t0p1:SESS-NEW run "$handover" --wait 0
check "iTerm2 link without fromItermId: exit 8, nothing closed" '[ $code -eq 8 ] && printf "%s" "$out" | grep -q fromItermId && [ ! -e "$work/args" ]'

# Own pane (9) and link for another terminal (11)
ready
FAKE_OWN_TTY=ttys777 FAKE_QUERY_REPLY=/dev/ttys777 run "$handover" --wait 0
check "own Ghostty pane refused: exit 9, nothing stopped or closed" '[ $code -eq 9 ] && alive $cpid && [ ! -e "$work/args" ]'
ready app=iTerm2 term= iterm=SESS-OLD to=SESS-OLD
ITERM_SESSION_ID=w0t0p1:SESS-OLD run "$handover" --wait 0
check "own iTerm2 session refused: exit 9" '[ $code -eq 9 ] && alive $cpid && [ ! -e "$work/args" ]'
ready
FAKE_QUERY_REPLY=/dev/ttys600 run "$handover" --wait 0
check "Ghostty: link toTerminalId is not the new session terminal: exit 11" '[ $code -eq 11 ] && alive $cpid && [ ! -e "$work/args" ]'
check "Ghostty: the query gets toTerminalId as argv, not spliced" '[ "$(sed -n 2p "$work/qargs")" = T-NEW ] && ! grep -q T-NEW "$work/qscript"'
ready
FAKE_OWN_TTY= run "$handover" --wait 0
check "Ghostty: no tty for the new session: exit 11" '[ $code -eq 11 ] && alive $cpid'
ready app=iTerm2 term= iterm=SESS-OLD to=SESS-NEW
ITERM_SESSION_ID=w0t0p1:SESS-OTHER run "$handover" --wait 0
check "iTerm2: link toTerminalId is not the new session: exit 11" '[ $code -eq 11 ] && alive $cpid && [ ! -e "$work/args" ]'

# Idle wait (5)
ready; mkstate -50 -10
run "$handover" --wait 0
check "turn still running: exit 5" '[ $code -eq 5 ] && printf "%s" "$out" | grep -q "turn still running"'
check "turn still running: process alive, no osascript" 'alive $cpid && [ ! -e "$work/args" ]'
ready; mkstate -150 -200
run "$handover" --wait 0
check "turn ended before the pane opened: exit 5" '[ $code -eq 5 ] && printf "%s" "$out" | grep -q "turn still running"'
ready; mkstate -10 -50 '[{"type":"shell","status":"running","id":"b1","description":"make test"},{"type":"shell","status":"completed","id":"b2","description":"old job"}]'
run "$handover" --wait 0
check "running shell task: exit 5 names it" '[ $code -eq 5 ] && printf "%s" "$out" | grep -q "shell.*make test"'
check "running shell task: a completed task is not named" '! printf "%s" "$out" | grep -q "old job"'
ready; mkstate -10 -50 '[{"type":"monitor","status":"running","id":"m1","description":"live updates for artifact X (auto-armed on publish)"}]'
run "$handover" --wait 0 --dry-run
check "auto-armed artifact monitor is ignored" '[ $code -eq 0 ]'
ready; mkstate -10 -50 '[{"type":"monitor","status":"running","id":"m3","description":"live updates for artifact X (re-armed on session resume)"}]'
run "$handover" --wait 0 --dry-run
check "re-armed artifact monitor is ignored" '[ $code -eq 0 ]'
ready; mkstate -10 -50 '[{"type":"shell","status":"running","id":"s3","description":"echo auto-armed on publish"}]'
run "$handover" --wait 0
check "a shell task that quotes auto-armed on publish blocks" '[ $code -eq 5 ]'
ready; mkstate -10 -50 '[{"type":"monitor","status":"running","id":"m2","description":"watch CI"}]'
run "$handover" --wait 0
check "another running monitor blocks: exit 5" '[ $code -eq 5 ] && printf "%s" "$out" | grep -q "watch CI"'
ready; rm "$SESSION_STATE_DIR/$sid.json"
run "$handover" --wait 0
check "no session record: exit 5" '[ $code -eq 5 ] && printf "%s" "$out" | grep -qi "record"'
ready; mkstate -10 -50 '[]' '{"stopAt": "x"}'
run "$handover" --wait 0
check "stopAt not a number: exit 5 (fails closed)" '[ $code -eq 5 ] && printf "%s" "$out" | grep -q stopAt'
ready; mkstate -10 -50 '5'
run "$handover" --wait 0
check "background not a list: exit 5 (fails closed)" '[ $code -eq 5 ] && printf "%s" "$out" | grep -q background'
ready; printf '[1, 2]' >"$SESSION_STATE_DIR/$sid.json"
run "$handover" --wait 0
check "session record not a dict: exit 5" '[ $code -eq 5 ]'
ready; printf '{not json' >"$SESSION_STATE_DIR/$sid.json"
run "$handover" --wait 0 --dry-run
check "session record not JSON: exit 5" '[ $code -eq 5 ]'
ready; mkstate -10 -50 '[]' '{"crons": [{"id": "c1", "cron": "7 */3 * * *"}]}'
run "$handover" --wait 0
check "a recurring cron blocks: exit 5" '[ $code -eq 5 ] && printf "%s" "$out" | grep -qi cron'
ready; mkstate -10 -50 '[]' '{"crons": []}'
run "$handover" --wait 0 --dry-run
check "an empty cron list does not block" '[ $code -eq 0 ]'
ready; mkstate -10 -50 '[]' '{"question": true}'
run "$handover" --wait 0
check "a turn that ended on a question blocks: exit 5" '[ $code -eq 5 ] && printf "%s" "$out" | grep -qi question'

# The process record (~/.claude/sessions/<pid>.json)
ready; mksess "$cpid" 99999999-0000-0000-0000-000000000000 idle
run "$handover" --wait 0
check "process runs another session (/clear or /resume): exit 5, not stopped" '[ $code -eq 5 ] && printf "%s" "$out" | grep -q "runs session 99999999" && alive $cpid'
n=0
for st in busy waiting shell; do
  n=$((n + 1)); ready; mksess "$cpid" "$sid" $st
  run "$handover" --wait 0
  check "process status $st: exit 5" '[ $code -eq 5 ] && printf "%s" "$out" | grep -q "status $st"'
done
check "status loop ran 3 items" '[ $n -eq 3 ]'
ready; rm "$CLAUDE_SESSIONS_DIR/$cpid.json"
run "$handover" --wait 0
check "no process record: exit 5" '[ $code -eq 5 ]'
ready; printf 'garbage' >"$CLAUDE_SESSIONS_DIR/$cpid.json"
run "$handover" --wait 0
check "process record not JSON: exit 5" '[ $code -eq 5 ]'
ready; mksess "$cpid" "$sid" busy
( sleep 1.5; mksess "$cpid" "$sid" idle ) &
writer=$!
CLOSE_PREVIOUS_POLL=1 run "$handover" --wait 10 --dry-run
wait $writer
check "waits until the old session is idle (polls)" '[ $code -eq 0 ]'

# --wait-only
mkdir -p "$work/home/.claude/projects/-Users-x-repo"
touch "$work/home/.claude/projects/-Users-x-repo/$sid.jsonl"
ready
out=$(HOME=$work/home "$here/close-previous.sh" "$handover" --wait-only --wait 0 2>&1); code=$?
check "--wait-only: exit 0, stops nothing, closes nothing" '[ $code -eq 0 ] && alive $cpid && [ ! -e "$work/args" ]'
check "--wait-only: prints the old session id and transcript" 'printf "%s" "$out" | grep -qF "$sid" && printf "%s" "$out" | grep -qF "$work/home/.claude/projects/-Users-x-repo/$sid.jsonl"'
ready; mksess "$cpid" "$sid" busy
out=$(HOME=$work/home "$here/close-previous.sh" "$handover" --wait-only --wait 0 2>&1); code=$?
check "--wait-only: a busy old session gives exit 5" '[ $code -eq 5 ]'

# Worktrees (6)
git init -q --bare "$work/remote.git"
git clone -q "$work/remote.git" "$work/wt" 2>/dev/null
git -C "$work/wt" -c user.email=t@t -c user.name=t commit -q --allow-empty -m init
git -C "$work/wt" push -q -u origin HEAD 2>/dev/null
ready
run "$handover" --wait 0 --dry-run --worktree "$work/wt"
check "clean pushed worktree passes" '[ $code -eq 0 ]'
echo x >"$work/wt/dirty.txt"
run "$handover" --wait 0 --dry-run --worktree "$work/wt"
check "dirty worktree: exit 6 names the path" '[ $code -eq 6 ] && printf "%s" "$out" | grep -qF "$work/wt" && printf "%s" "$out" | grep -qi "uncommitted"'
rm "$work/wt/dirty.txt"
git -C "$work/wt" -c user.email=t@t -c user.name=t commit -q --allow-empty -m local
run "$handover" --wait 0 --dry-run --worktree "$work/wt"
check "HEAD on no remote branch: exit 6" '[ $code -eq 6 ] && printf "%s" "$out" | grep -qi "unpushed"'
git -C "$work/wt" push -q 2>/dev/null
main=$(git -C "$work/wt" rev-parse --abbrev-ref HEAD)
git -C "$work/wt" checkout -q -b feature --track "origin/$main"
git -C "$work/wt" -c user.email=t@t -c user.name=t commit -q --allow-empty -m feature
git -C "$work/wt" push -q origin feature 2>/dev/null
run "$handover" --wait 0 --dry-run --worktree "$work/wt"
check "upstream origin/main, HEAD pushed to origin/feature: passes" '[ $code -eq 0 ]'
run "$handover" --wait 0 --dry-run --worktree "$work/missing"
check "missing worktree: exit 6" '[ $code -eq 6 ]'
run "$handover" --wait 0 --dry-run --worktree "$work/wt" --worktree "$work/missing"
check "every worktree is checked (second one fails)" '[ $code -eq 6 ] && printf "%s" "$out" | grep -qF "$work/missing"'

# The old session gets busy during the checks: checked again right before SIGTERM.
ready
FAKE_GIT_FLIP="{\"pid\": $cpid, \"sessionId\": \"$sid\", \"status\": \"busy\"}" FAKE_GIT_FLIP_FILE=$CLAUDE_SESSIONS_DIR/$cpid.json run "$handover" --wait 0 --worktree "$work/wt"
check "busy again before SIGTERM: exit 5, not stopped, pane kept" '[ $code -eq 5 ] && alive $cpid && [ ! -e "$work/args" ]'

# Dry run
ready
run "$handover" --wait 0 --dry-run
check "dry run: exit 0, stops nothing, closes nothing" '[ $code -eq 0 ] && alive $cpid && [ ! -e "$work/args" ]'
check "dry run: says what it would do" 'printf "%s" "$out" | grep -q "would" && printf "%s" "$out" | grep -qF "$cpid" && printf "%s" "$out" | grep -qF /dev/ttys777'

# Pid guard (8): the old pid no longer runs the old claude
start /bin/sleep 300; other=$pid
reset; mkstate -10 -50; mksess "$other" "$sid" idle; mklink pid="$other"
run "$handover" --wait 0
check "pid reused by a non-claude process: not stopped, pane left open, exit 8" '[ $code -eq 8 ] && alive $other && [ ! -e "$work/args" ] && printf "%s" "$out" | grep -q "already ended; pane left open"'
ready
FAKE_PROC_TTY=ttys123 run "$handover" --wait 0
check "claude pid on another tty: not stopped, exit 8" '[ $code -eq 8 ] && alive $cpid && [ ! -e "$work/args" ]'

# The old process ended: Claude Code removed its sessions file. Exit 8 at once, no wait.
start /bin/sleep 300; dead=$pid; kill -9 "$dead"; sleep 0.3
reset; mkstate -10 -50; mklink pid="$dead"
t0=$SECONDS; run "$handover" --wait 30
check "dead pid and no sessions file: exit 8 at once" '[ $code -eq 8 ] && [ $((SECONDS - t0)) -lt 5 ] && printf "%s" "$out" | grep -q "already ended; pane left open" && [ ! -e "$work/args" ]'
t0=$SECONDS; out=$(HOME=$work/home "$here/close-previous.sh" "$handover" --wait-only --wait 30 2>&1); code=$?
check "--wait-only with a dead pid: exit 8 at once" '[ $code -eq 8 ] && [ $((SECONDS - t0)) -lt 5 ]'
start "$work/pbin/claude" 300; dying=$pid
reset; mkstate -10 -50; mksess "$dying" "$sid" busy; mklink pid="$dying"
( sleep 1.5; kill -9 "$dying"; rm -f "$CLAUDE_SESSIONS_DIR/$dying.json" ) &
killer=$!
t0=$SECONDS; CLOSE_PREVIOUS_POLL=1 run "$handover" --wait 30
wait $killer
check "old process ends during the wait: exit 8 before the wait ends" '[ $code -eq 8 ] && [ $((SECONDS - t0)) -lt 10 ]'

# A crash in the link lookup is exit 12, not 4.
ready
PATH="$work/pybin:$PATH" FAKE_PY_FAIL=1 run "$handover" --wait 0
check "link lookup crash: exit 12 with the error" '[ $code -eq 12 ] && printf "%s" "$out" | grep -q "fake crash" && alive $cpid'

# osascript gets 20 s at most (CLOSE_PREVIOUS_OSA_TIMEOUT in tests).
ready
t0=$SECONDS; FAKE_OSA_HANG=query CLOSE_PREVIOUS_OSA_TIMEOUT=1 run "$handover" --wait 0
check "hung query: exit 11 after the limit, nothing stopped" '[ $code -eq 11 ] && [ -e "$work/hung-query" ] && [ $((SECONDS - t0)) -lt 8 ] && alive $cpid'

# SIGTERM ignored (7)
start bash -c 'trap "" TERM; exec -a claude /bin/sleep 300'; stubborn=$pid
reset; mkstate -10 -50; mksess "$stubborn" "$sid" idle; mklink pid="$stubborn"
CLOSE_PREVIOUS_KILL_WAIT=1 run "$handover" --wait 0
check "process survives SIGTERM: exit 7, still alive (no SIGKILL), pane kept" '[ $code -eq 7 ] && alive $stubborn && [ ! -e "$work/args" ]'

# Success
ready
run "$handover" --wait 0
check "Ghostty success: exit 0" '[ $code -eq 0 ]'
check "Ghostty success: the claude process is gone" '! alive $cpid'
check "Ghostty success: terminal id and tty passed as argv" '[ "$(sed -n 2p "$work/args")" = G-OLD ] && [ "$(sed -n 3p "$work/args")" = /dev/ttys777 ]'
check "Ghostty success: closes the terminal with that id after a tty check" 'grep -q "whose id is termId" "$work/script" && grep -q "tty of" "$work/script" && grep -q "close " "$work/script"'
check "Ghostty success: no value spliced into the script" '! grep -q -e ttys777 -e G-OLD "$work/script"'
check "Ghostty success: one report line" '[ "$out" = "closed session $sid and pane /dev/ttys777" ]'

# A Ghostty link from before open-pane.sh wrote fromTerminalId: the terminal is found by fromTty.
start "$work/pbin/claude" 300; cpid=$pid
ready term=
run "$handover" --wait 0
check "Ghostty link without fromTerminalId: exit 0, process gone" '[ $code -eq 0 ] && ! alive $cpid'
check "Ghostty link without fromTerminalId: the lookup gets fromTty as argv, not spliced" '[ "$(sed -n 2p "$work/largs")" = /dev/ttys777 ] && ! grep -q ttys777 "$work/lscript"'
check "Ghostty link without fromTerminalId: closes the terminal found" '[ "$(sed -n 2p "$work/args")" = G-OLD ] && [ "$(sed -n 3p "$work/args")" = /dev/ttys777 ]'

start "$work/pbin/claude" 300; cpid=$pid
ready app=iTerm2 term= iterm=SESS-OLD to=SESS-NEW
ITERM_SESSION_ID=w0t0p1:SESS-NEW run "$handover" --wait 0
check "iTerm2 success: exit 0, process gone" '[ $code -eq 0 ] && ! alive $cpid'
check "iTerm2 success: session id and tty passed as argv" '[ "$(sed -n 2p "$work/args")" = SESS-OLD ] && [ "$(sed -n 3p "$work/args")" = /dev/ttys777 ]'
check "iTerm2 success: closes the session with that id" 'grep -q "id of s is targetId" "$work/script" && grep -q "close s" "$work/script"'
check "iTerm2 success: no value spliced into the script" '! grep -q -e SESS-OLD -e ttys777 "$work/script"'
check "iTerm2 success: one report line" '[ "$out" = "closed session $sid and pane /dev/ttys777" ]'

n=0
for reply in no-ghostty no-terminal tty-mismatch; do
  n=$((n + 1))
  start "$work/pbin/claude" 300; cpid=$pid
  ready
  FAKE_REPLY=$reply run "$handover" --wait 0
  check "pane close reply $reply after the stop: exit 10" '[ $code -eq 10 ] && ! alive $cpid && printf "%s" "$out" | grep -q stopped'
done
check "close-failure loop ran 3 items" '[ $n -eq 3 ]'
start "$work/pbin/claude" 300; cpid=$pid
ready
t0=$SECONDS; FAKE_OSA_HANG=close CLOSE_PREVIOUS_OSA_TIMEOUT=1 run "$handover" --wait 0
check "hung pane close after the stop: exit 10 after the limit" '[ $code -eq 10 ] && [ -e "$work/hung-close" ] && [ $((SECONDS - t0)) -lt 8 ] && ! alive $cpid'
check "the default osascript limit is 20 s" 'grep -q "CLOSE_PREVIOUS_OSA_TIMEOUT:-20" "$here/close-previous.sh"'

# The newest link wins when two sessions handed over with the same file.
start "$work/pbin/claude" 300; cpid=$pid
ready
at=$(python3 -c "print($now - 300)"); mklink pid=1 sid=99999999-2222-3333-4444-555555555555
run "$handover" --wait 0 --dry-run
check "newest link wins" '[ $code -eq 0 ] && printf "%s" "$out" | grep -qF "$sid"'

check "close-previous.sh line 1 is the bash shebang" '[ "$(head -n 1 "$here/close-previous.sh")" = "#!/bin/bash" ]'
check "the real links directory is unchanged" '[ "$(real_links_sum)" = "$real_before" ]'

echo "$fails failed checks"
[ $fails -eq 0 ]
