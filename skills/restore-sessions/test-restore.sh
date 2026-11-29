#!/bin/bash
# Tests for claude-snapshot.py and claude-restore.py with a fake osascript first in PATH.
set -u
here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d)
sleep 300 & live2=$!
trap 'kill $live2 2>/dev/null; rm -rf "$work"' EXIT
mkdir -p "$work/bin" "$work/tmp"
cat >"$work/bin/osascript" <<'EOS'
#!/bin/bash
script=$(cat)
if grep -q 'terminals of' <<<"$script"; then
  [ -n "${FAKE_LAYOUT_SLEEP:-}" ] && sleep "$FAKE_LAYOUT_SLEEP"
  [ -n "${FAKE_LAYOUT_FAIL:-}" ] && { echo "boom" >&2; exit 1; }
  if [ -f "$FAKE_DIR/layout" ]; then cat "$FAKE_DIR/layout"; else echo no-ghostty; fi
  exit 0
fi
n=$(ls "$FAKE_DIR" | grep -c '^call-.*\.args$')
printf '%s' "$script" >"$FAKE_DIR/call-$n.script"
printf '%s\n' "$@" >"$FAKE_DIR/call-$n.args"
[ -n "${FAKE_SLEEP:-}" ] && sleep "$FAKE_SLEEP"
[ -n "${FAKE_STDERR:-}" ] && echo "$FAKE_STDERR" >&2
if [ -n "${FAKE_REPLY_FIRST:-}" ] && [ "$n" -eq 0 ]; then echo "$FAKE_REPLY_FIRST"
elif [ -n "${FAKE_FAIL_N:-}" ] && [ "$n" -eq "$FAKE_FAIL_N" ]; then echo ""
else echo "${FAKE_REPLY:-ok}"; fi
EOS
cat >"$work/bin/open" <<'EOS'
#!/bin/bash
echo "$*" >>"$FAKE_DIR/open.log"
EOS
cat >"$work/bin/ps" <<'EOS'
#!/bin/bash
if [ "$1" = -o ] && [ "$3" = -t ]; then cat "$FAKE_DIR/ps-$4" 2>/dev/null; exit 0; fi
exec /bin/ps "$@"
EOS
chmod +x "$work/bin/osascript" "$work/bin/open" "$work/bin/ps"
export FAKE_DIR=$work PATH="$work/bin:$PATH" TMPDIR="$work/tmp"
export CLAUDE_SESSIONS_DIR="$work/sessions" CLAUDE_RESTORE_DIR="$work/restore" CLAUDE_BOOT_ID=CUR CLAUDE_RESTORE_SLEEP=0 CLAUDE_RESTORE_OSA_TIMEOUT=2
snap="$here/claude-snapshot.py" rest="$here/claude-restore.py"
fails=0
check() { if eval "$2"; then echo "ok   $1"; else echo "FAIL $1"; fails=$((fails + 1)); fi; }
reset() { rm -rf "$work"/sessions "$work"/restore "$work"/call-* "$work"/open.log "$work"/tmp/* "$work"/layout "$work"/ps-*; mkdir -p "$work/sessions" "$work/restore"; }
py() { /usr/bin/python3 -I "$@"; }
jstr() { py -c 'import json,sys;print(json.dumps(sys.argv[1]))' "$1"; }
startms() { py -c 'import subprocess,sys,time
out=subprocess.run(["ps","-o","lstart=","-p",sys.argv[1]],capture_output=True,text=True).stdout.strip()
print(int(time.mktime(time.strptime(out,"%a %b %d %H:%M:%S %Y"))*1000) if out else 0)' "$1"; }
session() { # pid id cwd name kind [startedAt]
  printf '{"pid":%s,"sessionId":"%s","cwd":%s,"name":%s,"kind":"%s","startedAt":%s}\n' "$1" "$2" "$(jstr "$3")" "$(jstr "$4")" "$5" "${6:-$(startms "$1")}" >"$work/sessions/$1.json"
}
jq_() { py -c 'import json,sys;d=json.load(open(sys.argv[1]));print(eval(sys.argv[2]))' "$@"; }
ids() { jq_ "$1" '",".join(s["sessionId"] for s in d["sessions"])'; }
boot() { # boot id, then "id:cwd:name" entries -> boot-<id>.json
  local id=$1; shift
  py - "$work/restore/boot-$id.json" "$id" "$@" <<'EOP'
import json, sys
path, bid, *ents = sys.argv[1:]
ss = []
for i, e in enumerate(ents):
    sid, cwd, name = e.split("|")
    ss.append({"sessionId": sid, "cwd": cwd, "name": name, "startedAt": 1700000000000 + i * 100000})
json.dump({"boot": bid, "taken_at": "2026-01-0%dT00:00:00.%06d+00:00" % (1 + ord(bid[-1]) % 8, 0), "sessions": ss}, open(path, "w"))
EOP
}
true & dead=$!; wait $dead
live=$$
mkdir -p "$work/d1" "$work/d2" "$work/d3" "$work/it's a dir"

echo "== snapshot"
reset
session $live live-1 "$work/d1" n1 interactive
session $dead dead-1 "$work/d1" n2 interactive
session $live2 bg-1 "$work/d1" n3 background
echo '{broken' >"$work/sessions/999.json"
printf 'SECRET' >"$work/sessions/$live.abc.key"
py "$snap"; code=$?
check "snapshot exits 0 with a broken file" '[ $code -eq 0 ]'
check "dead pid and non-interactive skipped" '[ "$(ids "$work/restore/snapshot.json")" = "live-1" ]'
check "snapshot holds the boot id" '[ "$(jq_ "$work/restore/snapshot.json" "d[\"boot\"]")" = CUR ]'
check "snapshot holds taken_at" '[ "$(jq_ "$work/restore/snapshot.json" "\"taken_at\" in d")" = True ]'
check "snapshot holds name" '[ "$(jq_ "$work/restore/snapshot.json" "d[\"sessions\"][0][\"name\"]")" = n1 ]'
check "snapshot leaves no temp file" '[ -z "$(ls -a "$work/restore" | grep "\.tmp$")" ]'
check "snapshot never copies key files" '! grep -rq SECRET "$work/restore"'
check "same boot does not rotate" '[ -z "$(ls "$work/restore" | grep "^boot-")" ]'
check "last-nonempty written" '[ "$(ids "$work/restore/last-nonempty.json")" = "live-1" ]'
CLAUDE_BOOT_ID=NEXT py "$snap"
check "boot change rotates to boot-<id>.json" '[ "$(ids "$work/restore/boot-CUR.json")" = "live-1" ]'
check "new snapshot has new boot" '[ "$(jq_ "$work/restore/snapshot.json" "d[\"boot\"]")" = NEXT ]'

echo "== finding 1: two reboots keep both boots"
reset
session $live s-A "$work/d1" A interactive
CLAUDE_BOOT_ID=B1 py "$snap"
rm "$work/sessions/$live.json"; session $live2 s-B "$work/d1" B interactive
CLAUDE_BOOT_ID=B2 py "$snap"
CLAUDE_BOOT_ID=B3 py "$snap"
check "unrestored boot kept after a second reboot" '[ "$(ids "$work/restore/boot-B1.json")" = "s-A" ]'
check "second boot kept as well" '[ "$(ids "$work/restore/boot-B2.json")" = "s-B" ]'

echo "== finding 2: empty snapshot on the same boot"
reset
session $live s-A "$work/d1" A interactive
py "$snap"; rm "$work/sessions/$live.json"; py "$snap"
check "snapshot.json is empty now" '[ "$(jq_ "$work/restore/snapshot.json" "len(d[\"sessions\"])")" = 0 ]'
check "last-nonempty keeps the sessions" '[ "$(ids "$work/restore/last-nonempty.json")" = "s-A" ]'
CLAUDE_BOOT_ID=NEXT py "$snap"
check "boot change rotates the last non-empty list" '[ "$(ids "$work/restore/boot-CUR.json")" = "s-A" ]'
CLAUDE_BOOT_ID=NEXT2 py "$snap"
check "an empty boot does not rotate" '[ ! -e "$work/restore/boot-NEXT.json" ]'

echo "== finding 3: pid reuse"
reset
session $live reused "$work/d1" n interactive 1700000000000
py "$snap"
check "live pid with a different start time is not recorded" '[ "$(ids "$work/restore/snapshot.json")" = "" ]'
session $live s-ok "$work/d1" n interactive
py "$snap"
check "live pid with matching start time is recorded" '[ "$(ids "$work/restore/snapshot.json")" = "s-ok" ]'
boot OLD "reused|$work/d1|n"
session $live reused "$work/d1" n interactive 1700000000000
out=$(py "$rest" 2>&1)
check "restore does not call a reused pid live" '! printf "%s" "$out" | grep -q "already running" && [ "$(ls "$work"/call-*.args | wc -l)" -ge 1 ]'

echo "== restore"
reset
boot OLD "s1|$work/d1|one" "s2|$work/d2|" "s3|$work/d3|three"
ncalls() { ls "$work" | grep -c '^call-.*\.args$'; }
opened() { cat "$work"/call-*.args 2>/dev/null | grep -c '^/bin/zsh -li '; }
out=$(py "$rest" --dry-run 2>&1); code=$?
check "dry-run exits 0" '[ $code -eq 0 ]'
check "dry-run opens nothing" '[ "$(ncalls)" = 0 ]'
check "dry-run prints command" 'printf "%s" "$out" | grep -qF "claude -r s2"'
check "dry-run keeps the file" '[ -e "$work/restore/boot-OLD.json" ]'

rmdir "$work/d3"
session $live s1 "$work/d1" one interactive
out=$(py "$rest" 2>&1); code=$?
check "live session skipped with reason" 'printf "%s" "$out" | grep -q "skip one: already running"'
check "missing cwd skipped with reason" 'printf "%s" "$out" | grep -q "skip three: folder .* no longer exists"'
check "only one tab opened" '[ "$(ncalls)" = 1 ]'
check "file renamed after restore" '[ ! -e "$work/restore/boot-OLD.json" ] && ls "$work/restore" | grep -qE "^boot-OLD\.restored-[0-9]{8}-[0-9]{6}\.json$"'
check "final count printed" 'printf "%s" "$out" | grep -qF "1 of 1 sessions opened"'
out=$(py "$rest" 2>&1); code=$?
check "second run has no source: exit 1" '[ $code -eq 1 ] && [ -n "$out" ]'

echo "== pick"
mkdir -p "$work/d3"
fresh() { reset; mkdir -p "$work/d3"; boot OLD "s1|$work/d1|one" "s2|$work/d2|" "s3|$work/d3|three"; }
fresh; out=$(echo "1 3" | py "$rest" --pick 2>&1)
check "pick lists unnamed" 'printf "%s" "$out" | grep -qF "(unnamed)"'
check "pick 1 3 opens 2" '[ "$(opened)" = 2 ]'
fresh; echo "2-3" | py "$rest" --pick >/dev/null 2>&1
check "pick 2-3 opens 2" '[ "$(opened)" = 2 ]'
fresh; echo "a" | py "$rest" --pick >/dev/null 2>&1
check "pick a opens 3" '[ "$(opened)" = 3 ]'
fresh; echo "" | py "$rest" --pick >/dev/null 2>&1
check "pick empty opens none" '[ "$(opened)" = 0 ]'
check "pick empty keeps file" '[ -e "$work/restore/boot-OLD.json" ]'

echo "== finding 1 and 7: boots, --list, --boot, newest default, keep 5"
fresh; boot NEWER "n1|$work/d1|newer-one"
py - "$work/restore/boot-OLD.json" <<'EOP'
import json, sys
d = json.load(open(sys.argv[1])); d["taken_at"] = "2025-01-01T00:00:00.000000+00:00"; json.dump(d, open(sys.argv[1], "w"))
EOP
out=$(py "$rest" --list 2>&1)
check "--list shows both boots" 'printf "%s" "$out" | grep -q OLD && printf "%s" "$out" | grep -q NEWER'
py "$rest" >/dev/null 2>&1
check "default restores the newest boot" 'grep -qF "claude -r n1" <(cat "$work"/call-*.args "$work"/tmp/* 2>/dev/null) || [ "$(ls "$work/restore" | grep -c "^boot-NEWER\.restored")" = 1 ]'
check "default leaves the older boot" '[ -e "$work/restore/boot-OLD.json" ]'
fresh; boot NEWER "n1|$work/d1|newer-one"
py "$rest" --boot OLD >/dev/null 2>&1
check "--boot restores the chosen one" '[ "$(opened)" = 3 ] && [ -e "$work/restore/boot-NEWER.json" ]'
out=$(py "$rest" --boot NOPE 2>&1); code=$?
check "--boot with an unknown id fails" '[ $code -eq 1 ]'
reset
for i in 1 2 3 4 5 6 7; do
  session $live "s-$i" "$work/d1" n interactive; CLAUDE_BOOT_ID=PB$i py "$snap"
  py - "$work/restore/last-nonempty.json" "$i" <<'EOP'
import json, sys
d = json.load(open(sys.argv[1])); d["taken_at"] = "2026-02-0%s" % sys.argv[2] + "T00:00:00.000000+00:00"; json.dump(d, open(sys.argv[1], "w"))
EOP
done
CLAUDE_BOOT_ID=PB8 py "$snap"
check "only the 5 newest boots stay" '[ "$(ls "$work/restore" | grep -c "^boot-")" = 5 ] && [ ! -e "$work/restore/boot-PB1.json" ] && [ -e "$work/restore/boot-PB7.json" ]'

echo "== finding 4: fallback before the agent ran"
reset
printf '{"boot":"PREV","taken_at":"2026-01-01T00:00:00.000000+00:00","sessions":[{"sessionId":"f1","cwd":"%s","name":"fb","startedAt":1}]}' "$work/d1" >"$work/restore/snapshot.json"
out=$(py "$rest" --dry-run 2>&1); code=$?
check "snapshot.json of another boot is used" '[ $code -eq 0 ] && printf "%s" "$out" | grep -qF "claude -r f1"'
reset
printf '{"boot":"CUR","taken_at":"2026-01-01T00:00:00.000000+00:00","sessions":[{"sessionId":"f1","cwd":"%s","name":"fb","startedAt":1}]}' "$work/d1" >"$work/restore/snapshot.json"
out=$(py "$rest" --dry-run 2>&1); code=$?
check "snapshot.json of this boot is not a source" '[ $code -eq 1 ]'

echo "== --current"
reset
printf '{"boot":"CUR","taken_at":"2026-01-01T00:00:00.000000+00:00","sessions":[]}' >"$work/restore/snapshot.json"
printf '{"boot":"CUR","taken_at":"2026-01-01T00:00:00.000000+00:00","sessions":[{"sessionId":"c1","cwd":"%s","name":"cur","startedAt":1}]}' "$work/d1" >"$work/restore/last-nonempty.json"
py "$rest" --current >/dev/null 2>&1
check "--current reads last-nonempty.json" '[ "$(opened)" = 1 ]'
check "--current does not rename it" '[ -e "$work/restore/last-nonempty.json" ]'
reset
echo '{"boot":"OLD","taken_at":"x","sessions":[]}' >"$work/restore/boot-OLD.json"
py "$rest" >/dev/null 2>&1; code=$?
check "no sessions: exit 1" '[ $code -eq 1 ]'

echo "== finding 5: failures, stderr, timeout, remaining"
reset; boot OLD "s1|$work/d1|one" "s2|$work/d2|two" "s3|$work/d1|three"
out=$(FAKE_FAIL_N=1 FAKE_STDERR="not authorised (-1743)" py "$rest" 2>&1); code=$?
check "partial failure exits 1" '[ $code -eq 1 ]'
check "osascript stderr is shown" 'printf "%s" "$out" | grep -qF "not authorised (-1743)"'
check "partial failure keeps the source" '[ -e "$work/restore/boot-OLD.json" ]'
check "remaining file holds only the failed session" '[ "$(ids "$work/restore/boot-OLD.json.remaining.json")" = "s2" ]'
check "remaining path printed" 'printf "%s" "$out" | grep -qF "boot-OLD.json.remaining.json"'
check "other sessions still opened" 'printf "%s" "$out" | grep -qF "2 of 3 sessions opened"'
check "failed open leaves no launcher" '[ $(ls "$work/tmp" | grep -c "^claude-restore\.") -eq 2 ]'
rm -f "$work"/call-*
py "$rest" --file "$work/restore/boot-OLD.json.remaining.json" >/dev/null 2>&1
check "--file restores the remaining file" '[ "$(opened)" = 1 ]'
reset; boot OLD "s1|$work/d1|one"
start=$(date +%s)
out=$(FAKE_SLEEP=20 py "$rest" 2>&1); code=$?
check "osascript hang is cut by the timeout" '[ $(( $(date +%s) - start )) -lt 10 ] && printf "%s" "$out" | grep -qi "timed out"'

echo "== finding 6: malformed files"
reset
echo '[1,2]' >"$work/restore/boot-BAD.json"
out=$(py "$rest" 2>&1); code=$?
check "a JSON list does not crash" '! printf "%s" "$out" | grep -q Traceback && [ $code -eq 1 ]'
reset
printf '{"boot":"BAD","taken_at":"x","sessions":[{"cwd":"%s"},{"sessionId":"g1","cwd":"%s","name":"ok","startedAt":"soon"},"x"]}' "$work/d1" "$work/d1" >"$work/restore/boot-BAD.json"
out=$(echo a | py "$rest" --pick 2>&1); code=$?
check "bad entries and a string startedAt do not crash" '! printf "%s" "$out" | grep -q Traceback && [ "$(opened)" = 1 ]'
check "bad entries are reported" 'printf "%s" "$out" | grep -qi "malformed"'

echo "== launcher and AppleScript safety"
reset
weird="$work/it's a dir"
printf '{"boot":"OLD","taken_at":"x","sessions":[{"sessionId":"s9","cwd":%s,"name":"a b\\"c","startedAt":1}]}' "$(jstr "$weird")" >"$work/restore/boot-OLD.json"
out=$(py "$rest" 2>&1)
start=$(grep '^/bin/zsh -li ' "$work"/call-0.args)
launcher=${start#/bin/zsh -li }
check "start command is zsh -li on a launcher" '[ -f "$launcher" ]'
mkdir -p "$work/fakeclaude"
printf '#!/bin/bash\nprintf "%%s\\n" "$PWD" "$@" >"%s/ran"\n' "$work" >"$work/fakeclaude/claude"
chmod +x "$work/fakeclaude/claude"
check "launcher ends with a login shell" '[ "$(tail -1 "$launcher")" = "exec \"\${SHELL:-/bin/zsh}\" -l" ]'
(PATH="$work/fakeclaude:$PATH" SHELL=/usr/bin/true zsh -f "$launcher")
check "launcher deletes itself" '[ ! -e "$launcher" ]'
check "cwd with space and quote survives" '[ "$(sed -n 1p "$work/ran")" = "$weird" ]'
check "claude gets -r and id" '[ "$(sed -n 2,3p "$work/ran" | tr "\n" " ")" = "-r s9 " ]'
check "no value in the AppleScript source" '! grep -qF -e "s9" -e "a dir" -e "a b" "$work/call-0.script"'
check "no keystrokes typed" '! grep -q "write text\|keystroke" "$work/call-0.script"'
check "script uses new tab" 'grep -q "new tab in" "$work/call-0.script"'
check "old format: front-window tab marker" '[ "$(grep -xE "F|T|W" "$work/call-0.args" | tr "\n" ,)" = "F," ]'
check "launcher path is not in the script" '! grep -qF "$launcher" "$work/call-0.script"'
reset; mkdir -p "$work/tmp/with space"; boot OLD "s1|$work/d1|one"
out=$(TMPDIR="$work/tmp/with space" py "$rest" 2>&1)
start=$(grep '^/bin/zsh -li ' "$work"/call-0.args)
check "a launcher path with a space is quoted" 'eval "set -- $start"; [ $# -eq 3 ] && [ -f "$3" ]'

echo "== finding 10: control characters"
reset
printf '{"boot":"OLD","taken_at":"x","sessions":[{"sessionId":"e1","cwd":"%s","name":"evil\\u001b[31mred","startedAt":1}]}' "$work/d1" >"$work/restore/boot-OLD.json"
out=$(py "$rest" --dry-run 2>&1; echo a | py "$rest" --pick --dry-run 2>&1)
check "no escape character reaches the terminal" '! printf "%s" "$out" | grep -q "$(printf "\033")"'

echo "== ghostty not running"
reset; boot OLD "s1|$work/d1|n"
out=$(FAKE_REPLY_FIRST=no-ghostty py "$rest" 2>&1)
check "open -a Ghostty runs" 'grep -q "^-a Ghostty" "$work/open.log"'
check "retried and opened" '[ "$(ncalls)" -ge 2 ] && [ "$(opened)" -ge 1 ]'

echo "== round 2: layout in the snapshot"
FS=$(printf '\037'); RS=$(printf '\036')
glayout() { : >"$work/layout"; }
gterm() { printf '%s\037%s\037%s\037%s\037%s\036' "$1" "$2" "$3" "$4" "$5" >>"$work/layout"; } # win tab tty wd name
reset; glayout
session $live c1 "$work/d1" claude-one interactive
printf '%s S+ claude\n' $live >"$work/ps-ttys001"
printf '1 S+ -zsh\n' >"$work/ps-ttys002"
printf '1 S+ -zsh\n' >"$work/ps-ttys003"
gterm 1 1 /dev/ttys001 "$work/d1" ""
gterm 1 1 /dev/ttys002 "$work/d2" "my shell"
gterm 2 1 /dev/ttys003 "$work/d3" ""
py "$snap" >"$work/snap.out" 2>&1; code=$?
lay() { jq_ "$work/restore/snapshot.json" "$1"; }
check "snapshot exits 0 with a layout" '[ $code -eq 0 ]'
check "layout has two windows" '[ "$(lay "len(d[\"layout\"])")" = 2 ]'
check "layout window 1 has one tab with two panes" '[ "$(lay "len(d[\"layout\"][0][\"tabs\"][0][\"panes\"])")" = 2 ]'
check "a claude pane is mapped by tty to its session" '[ "$(lay "d[\"layout\"][0][\"tabs\"][0][\"panes\"][0][\"kind\"]+\":\"+d[\"layout\"][0][\"tabs\"][0][\"panes\"][0][\"sessionId\"]")" = "claude:c1" ]'
check "a claude pane holds the session name" '[ "$(lay "d[\"layout\"][0][\"tabs\"][0][\"panes\"][0][\"name\"]")" = claude-one ]'
check "a shell pane keeps cwd and name" '[ "$(lay "d[\"layout\"][0][\"tabs\"][0][\"panes\"][1][\"kind\"]+\"|\"+d[\"layout\"][0][\"tabs\"][0][\"panes\"][1][\"cwd\"]+\"|\"+d[\"layout\"][0][\"tabs\"][0][\"panes\"][1][\"name\"]")" = "shell|$work/d2|my shell" ]'
check "layout keeps the window order" '[ "$(lay "d[\"layout\"][1][\"tabs\"][0][\"panes\"][0][\"cwd\"]")" = "$work/d3" ]'
check "last-nonempty carries the layout" '[ "$(jq_ "$work/restore/last-nonempty.json" "len(d[\"layout\"])")" = 2 ]'
rm "$work/layout"; py "$snap" >"$work/snap.out" 2>&1; code=$?
check "ghostty not running: exit 0" '[ $code -eq 0 ]'
check "ghostty not running: the last layout is kept" '[ "$(lay "len(d[\"layout\"])")" = 2 ]'
check "ghostty not running: one log line" '[ "$(wc -l <"$work/snap.out" | tr -d " ")" = 1 ]'
glayout; FAKE_LAYOUT_FAIL=1 py "$snap" >"$work/snap.out" 2>&1; code=$?
check "osascript failure: exit 0, layout kept, one line" '[ $code -eq 0 ] && [ "$(lay "len(d[\"layout\"])")" = 2 ] && [ "$(wc -l <"$work/snap.out" | tr -d " ")" = 1 ]'
glayout; start=$(date +%s)
FAKE_LAYOUT_SLEEP=20 CLAUDE_SNAPSHOT_OSA_TIMEOUT=1 py "$snap" >"$work/snap.out" 2>&1; code=$?
check "osascript hang: cut by the timeout, layout kept" '[ $code -eq 0 ] && [ $(( $(date +%s) - start )) -lt 10 ] && [ "$(lay "len(d[\"layout\"])")" = 2 ]'
glayout; CLAUDE_BOOT_ID=NEWBOOT FAKE_LAYOUT_FAIL=1 py "$snap" >/dev/null 2>&1
check "a layout of another boot is not carried over" '[ "$(lay "len(d[\"layout\"])")" = 0 ]'
check "the old boot keeps its layout" '[ "$(jq_ "$work/restore/boot-CUR.json" "len(d[\"layout\"])")" = 2 ]'

echo "== round 2: restore rebuilds the layout"
mkdir -p "$work/d4"
lboot() { cat >"$work/restore/boot-OLD.json"; }
layout_fixture() {
  reset
  lboot <<JSON
{"boot":"OLD","taken_at":"2026-01-01T00:00:00.000000+00:00",
 "sessions":[{"sessionId":"c1","cwd":"$work/d1","name":"one","startedAt":1700000000000},
             {"sessionId":"c2","cwd":"$work/d2","name":"two","startedAt":1700000100000},
             {"sessionId":"c3","cwd":"$work/d3","name":"three","startedAt":1700000200000},
             {"sessionId":"x9","cwd":"$work/d4","name":"extra","startedAt":1700000300000}],
 "layout":[
  {"tabs":[{"panes":[{"kind":"claude","sessionId":"c1","cwd":"$work/d1","name":"one"},
                     {"kind":"shell","cwd":"$work/d4","name":"my shell"}]},
           {"panes":[{"kind":"claude","sessionId":"c2","cwd":"$work/d2","name":"two"}]}]},
  {"tabs":[{"panes":[{"kind":"claude","sessionId":"c3","cwd":"$work/d3","name":"three"}]}]}]}
JSON
}
markers() { grep -xE "W|T|F" "$work/call-${1:-0}.args" | tr "\n" ,; }
pairs() { grep -A1 "^/bin/zsh -li " "$work/call-${1:-0}.args" | grep -vE "^/bin/zsh|^--" | tr "\n" "|"; }
layout_fixture
out=$(py "$rest" 2>&1); code=$?
check "layout restore exits 0" '[ $code -eq 0 ]'
check "one call per window, extras last" '[ "$(ncalls)" = 3 ]'
check "window 1: W then T, in order" '[ "$(markers 0)" = "W,T," ] && [ "$(markers 1)" = "W," ]'
check "pane names: session name, saved shell name" '[ "$(pairs 0)" = "one|my shell|two|" ] && [ "$(pairs 1)" = "three|" ]'
check "script sets name override, splits right, equalizes" 'grep -q "name override" "$work/call-0.script" && grep -q "direction right" "$work/call-0.script" && grep -q "equalize_splits" "$work/call-0.script"'
check "no value in the layout script" '! grep -qF -e "c1" -e "my shell" -e "$work" "$work/call-0.script"'
check "layout restore renames the source" 'ls "$work/restore" | grep -qE "^boot-OLD\.restored-" && [ ! -e "$work/restore/boot-OLD.json" ]'
check "layout restore counts panes" 'printf "%s" "$out" | grep -qF "5 of 5"'
check "a session outside the layout opens in a last window" '[ "$(pairs 2)" = "extra|" ] && [ "$(markers 2)" = "W," ]'
launchers=$(ls "$work/tmp")
shell_l=$(grep '^/bin/zsh -li ' "$work/call-0.args" | sed -n 2p); shell_l=${shell_l#/bin/zsh -li }
claude_l=$(grep '^/bin/zsh -li ' "$work/call-0.args" | sed -n 1p); claude_l=${claude_l#/bin/zsh -li }
check "claude pane launcher runs claude -r" 'grep -qF "claude -r c1" "$claude_l"'
check "shell pane launcher runs no claude" '! grep -q claude "$shell_l" && grep -q "cd " "$shell_l"'

layout_fixture; rmdir "$work/d3"; session $live c1 "$work/d1" one interactive
out=$(py "$rest" --dry-run 2>&1)
check "layout: live session skipped" 'printf "%s" "$out" | grep -q "skip one: already running"'
check "layout: missing cwd skipped" 'printf "%s" "$out" | grep -q "skip three: folder"'
out=$(py "$rest" 2>&1)
check "layout: the empty window is dropped" '[ "$(ncalls)" = 2 ] && [ "$(pairs 0)" = "my shell|two|" ] && [ "$(pairs 1)" = "extra|" ]'
mkdir -p "$work/d3"

layout_fixture; out=$(echo "1 3" | py "$rest" --pick 2>&1)
check "layout pick lists shell panes" 'printf "%s" "$out" | grep -q "my shell"'
check "layout pick 1 3 keeps the tabs" '[ "$(ncalls)" = 1 ] && [ "$(markers 0)" = "W,T," ] && [ "$(pairs 0)" = "one|two|" ]'
layout_fixture; echo "4" | py "$rest" --pick >/dev/null 2>&1
check "layout pick of one pane" '[ "$(ncalls)" = 1 ] && [ "$(pairs 0)" = "three|" ]'
layout_fixture; echo "" | py "$rest" --pick >/dev/null 2>&1
check "layout pick empty opens nothing" '[ "$(ncalls)" = 0 ]'

layout_fixture; out=$(FAKE_FAIL_N=1 FAKE_STDERR=nope py "$rest" 2>&1); code=$?
check "layout: a failed window fails the run, source kept" '[ $code -eq 1 ] && [ -e "$work/restore/boot-OLD.json" ]'
check "layout: remaining file holds only the failed window" '[ "$(jq_ "$work/restore/boot-OLD.json.remaining.json" "len(d[\"layout\"])")" = 1 ] && [ "$(ids "$work/restore/boot-OLD.json.remaining.json")" = "c3" ]'
rm -f "$work"/call-*
out=$(py "$rest" --file "$work/restore/boot-OLD.json.remaining.json" 2>&1); code=$?
check "retry of the remaining file succeeds" '[ $code -eq 0 ] && [ "$(pairs 0)" = "three|" ]'
check "retry marks the original source restored" '[ ! -e "$work/restore/boot-OLD.json" ] && ls "$work/restore" | grep -qE "^boot-OLD\.restored-"'
rm -f "$work"/call-*
out=$(py "$rest" 2>&1); code=$?
check "a later default run offers nothing" '[ $code -eq 1 ] && [ "$(ncalls)" = 0 ]'

reset; boot OLD "s1|$work/d1|one" "s2|$work/d2|two" "s3|$work/d1|three"
FAKE_FAIL_N=1 py "$rest" >/dev/null 2>&1
rm -f "$work"/call-*
py "$rest" --file "$work/restore/boot-OLD.json.remaining.json" >/dev/null 2>&1
check "old format: retry marks the original restored too" '[ ! -e "$work/restore/boot-OLD.json" ]'

echo "$fails failed"
[ $fails -eq 0 ]
