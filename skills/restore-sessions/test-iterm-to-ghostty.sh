#!/bin/bash
# Tests for iterm-to-ghostty.py with fake osascript, ps and lsof first in PATH. Only test processes get signals.
set -u
here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d)
pids=()
trap 'for p in "${pids[@]}"; do kill -9 "$p" 2>/dev/null; done; rm -rf "$work"' EXIT
mkdir -p "$work/bin" "$work/tmp" "$work/sessions" "$work/restore" "$work/fake"
cat >"$work/bin/osascript" <<'EOS'
#!/bin/bash
script=$(cat)
if grep -q 'application "iTerm2"' <<<"$script"; then cat "$FAKE_DIR/layout"; exit 0; fi
n=$(ls "$FAKE_DIR" | grep -c '^call-.*\.args$')
printf '%s' "$script" >"$FAKE_DIR/call-$n.script"
printf '%s\n' "$@" >"$FAKE_DIR/call-$n.args"
for a in "$@"; do case $a in /bin/zsh*) cp "${a#/bin/zsh -li }" "$FAKE_DIR/launcher-$(ls "$FAKE_DIR" | grep -c '^launcher-')" ;; esac; done
echo "${FAKE_REPLY:-ok 1}"
EOS
cat >"$work/bin/ps" <<'EOS'
#!/bin/bash
if [ "$1" = -o ] && [ "$3" = -t ]; then cat "$FAKE_DIR/ps-$4" 2>/dev/null; exit 0; fi
if [ "$1" = -o ] && [ "$3" = -p ] && [ -f "$FAKE_DIR/comm-$4" ]; then
  st=$(/bin/ps -o stat= -p "$4") || exit 1
  echo "$st claude"; exit 0
fi
exec /bin/ps "$@"
EOS
cat >"$work/bin/lsof" <<'EOS'
#!/bin/bash
printf 'p%s\nfcwd\nn%s\n' "$3" "$(cat "$FAKE_DIR/cwd-$3")"
EOS
cat >"$work/bin/open" <<'EOS'
#!/bin/bash
echo "$*" >>"$FAKE_DIR/open.log"
EOS
cat >"$work/fake/claude" <<'EOS'
#!/bin/bash
printf '%s\n' "$PWD" "$@" >"$FAKE_DIR/claude-ran"
EOS
chmod +x "$work/bin/"* "$work/fake/claude"
export FAKE_DIR=$work PATH="$work/bin:$PATH" TMPDIR="$work/tmp"
export CLAUDE_SESSIONS_DIR="$work/sessions" CLAUDE_RESTORE_DIR="$work/restore" ITG_POLL=0.2 ITG_TERM_WAIT=1
itg="$here/iterm-to-ghostty.py"
fails=0
check() { if eval "$2"; then echo "ok   $1"; else echo "FAIL $1"; fails=$((fails + 1)); fi; }
py() { /usr/bin/python3 -I "$@"; }
jstr() { py -c 'import json,sys;print(json.dumps(sys.argv[1]))' "$1"; }
reset() {
  rm -rf "$work"/sessions/* "$work"/restore/* "$work"/call-* "$work"/launcher-* "$work"/ps-* "$work"/comm-* "$work"/cwd-* "$work"/claude-ran "$work"/tmp/*
  : >"$work/layout"
}
pane() { printf '%s\037%s\037/dev/%s\037%s\037%s\037%s\036' "$1" "$2" "$3" "${5:-80}" "${6:-40}" "$4" >>"$work/layout"; }
fake_claude() { # tty pid sessionId cwd name status
  printf '%s Ss -zsh\n%s S+ claude\n' 1 "$2" >"$work/ps-$1"
  : >"$work/comm-$2"
  printf '{"pid":%s,"sessionId":"%s","cwd":%s,"name":%s,"kind":"interactive","status":"%s"}\n' "$2" "$3" "$(jstr "$4")" "$(jstr "$5")" "$6" >"$work/sessions/$2.json"
  printf 'SECRET-KEY' >"$work/sessions/$2.abc123.key"
}
set_status() { py -c 'import json,sys;p=sys.argv[1];d=json.load(open(p));d["status"]=sys.argv[2];open(p,"w").write(json.dumps(d))' "$work/sessions/$1.json" "$2"; }
fake_shell() { printf '%s S+ -zsh\n' "$2" >"$work/ps-$1"; printf '%s' "$3" >"$work/cwd-$2"; }
spawn() { sleep 300 & pids+=($!); }
alive() { kill -0 "$1" 2>/dev/null && [ "$(/bin/ps -o stat= -p "$1" | cut -c1)" != Z ]; }
loop_done() { local i; for i in $(seq 1 ${2:-60}); do grep -q "$1" "$work/restore/migrate.log" 2>/dev/null && return 0; sleep 0.2; done; return 1; }
launchers() { cat "$work"/launcher-* 2>/dev/null; }
odd="$work/it's a dir"
mkdir -p "$work/d1" "$work/d2" "$work/d3" "$odd"

echo "== dry run: order, two windows, a shell pane"
reset
spawn; c1=$!; spawn; c2=$!; spawn; c3=$!
fake_claude ttys001 $c1 sid-one "$work/d1" alpha idle
fake_shell ttys002 7002 "$work/d2"
fake_claude ttys003 $c2 sid-two "$work/d3" beta busy
fake_claude ttys004 $c3 sid-three "$odd" "it's \"q\" name" waiting
pane 1 1 ttys001 iterm-a
pane 1 1 ttys002 iterm-b
pane 1 2 ttys003 iterm-c
pane 2 1 ttys004 iterm-d
out=$(py "$itg" --dry-run 2>&1); code=$?
check "dry run exits 0" '[ $code -eq 0 ]'
check "dry run opens nothing" '[ -z "$(ls "$work" | grep "^call-")" ]'
check "dry run starts no stop loop" '[ ! -e "$work/restore/migrate.log" ]'
check "plan keeps pane and tab order" '[ "$(grep -oE "alpha|shell|beta|q\" name" <<<"$out" | tr "\n" ,)" = "alpha,shell,beta,q\" name," ]'
check "plan shows two windows" '[ "$(grep -c "^Window" <<<"$out")" -eq 2 ]'
check "plan shows the status" 'grep -q "alpha (idle)" <<<"$out" && grep -q "beta (busy)" <<<"$out"'
check "plan shows the shell cwd" 'grep -q "shell $work/d2" <<<"$out"'
check "plan never prints a key file" '! grep -q SECRET <<<"$out"'
kill -9 $c1 $c2 $c3

echo "== a tab with different rows prints a warning"
reset
fake_shell ttys001 7001 "$work/d1"
fake_shell ttys002 7002 "$work/d2"
pane 1 1 ttys001 a 80 40
pane 1 1 ttys002 b 80 20
out=$(py "$itg" --dry-run 2>&1)
check "warning for panes not side by side" 'grep -qi "not side by side" <<<"$out"'
fake_shell ttys002 7002 "$work/d2"
: >"$work/layout"; pane 1 1 ttys001 a; pane 1 1 ttys002 b
out=$(py "$itg" --dry-run 2>&1)
check "no warning when rows match" '! grep -qi "not side by side" <<<"$out"'

echo "== build the Ghostty layout"
reset
spawn; c1=$!; spawn; c2=$!
fake_claude ttys001 $c1 sid-one "$odd" "it's \"q\" name" busy
fake_shell ttys002 7002 "$work/d2"
fake_claude ttys003 $c2 sid-two "$work/d3" beta busy
fake_shell ttys004 7004 "$work/d1"
pane 1 1 ttys001 a
pane 1 1 ttys002 a21
pane 1 2 ttys003 c
pane 2 1 ttys004 "sh 'x' \"y\""
out=$(py "$itg" --timeout 0.1 2>&1); code=$?
loop_pid=$(grep -oE "background \(pid [0-9]+" <<<"$out" | grep -oE "[0-9]+$")
check "move exits 0" '[ $code -eq 0 ]'
check "returns while the stop loop still runs" '[ -n "$loop_pid" ] && alive $loop_pid && ! grep -q "not moved" "$work/restore/migrate.log"'
check "stop loop has its own process group" '[ "$(/bin/ps -o pgid= -p $loop_pid | tr -d " ")" = "$loop_pid" ]'
check "a second move refuses while the loop runs" '! py "$itg" >/dev/null 2>&1'
check "prints the log path" 'grep -q "$work/restore/migrate.log" <<<"$out"'
check "one Ghostty call" '[ "$(ls "$work" | grep -c "^call-.*\.args$")" -eq 1 ]'
check "W T structure keeps windows and tabs" '[ "$(grep -xE "W|T" "$work/call-0.args" | tr "\n" ,)" = "W,T,W," ]'
names=$(grep -A1 "^/bin/zsh -li " "$work/call-0.args" | grep -vE "^/bin/zsh|^--" | tr "\n" "|")
check "claude pane gets its session name, shell pane its iTerm2 name" '[ "$names" = "it'"'"'s \"q\" name|a21|beta|sh '"'"'x'"'"' \"y\"|" ]'
check "script sets name override" 'grep -q "name override" "$work/call-0.script"'
check "four panes, in order" '[ "$(grep -c "^/bin/zsh -li " "$work/call-0.args")" -eq 4 ]'
order=$(for f in $(ls "$work"/launcher-* | sort -t- -k2 -n); do grep -oE "sid-one|sid-two|cd .*d2|cd .*d1" "$f" | head -1; done | tr "\n" ,)
check "launchers in pane order" '[[ "$order" == sid-one,*d2*,sid-two,*d1*, ]]'
check "script uses split right and equalize_splits" 'grep -q "direction right" "$work/call-0.script" && grep -q equalize_splits "$work/call-0.script"'
check "no value spliced into AppleScript" '! grep -qE "sid-|/bin/zsh|it.s|a21|beta|$work" "$work/call-0.script"'
check "launcher waits for the iTerm2 pid" 'grep -q "kill -0 $c1" "$work/launcher-0"'
check "launcher resumes with claude -r" 'grep -q "claude -r sid-one" "$work/launcher-0"'
check "shell launcher does not run claude" '! grep -q claude "$work/launcher-1"'
check "launchers never hold a key" '! grep -q SECRET "$work"/launcher-*'
loop_done "not moved" 40
check "timeout leaves busy sessions running" 'alive $c1 && alive $c2'
check "timeout lists the sessions not moved" 'grep -q "q\" name" "$work/restore/migrate.log" && grep -q beta "$work/restore/migrate.log"'
check "log never holds a key" '! grep -q SECRET "$work/restore/migrate.log"'

echo "== launcher: waits for the pid, then claude -r in the cwd"
rm -f "$work/claude-ran"
(cd "$work" && PATH="$work/fake:$PATH" SHELL=/usr/bin/true /bin/zsh -f "$work/launcher-0" >"$work/launch.out" 2>&1) &
lp=$!
sleep 1.5
check "launcher waits while the pid lives" '[ ! -e "$work/claude-ran" ]'
check "launcher prints one waiting line" '[ "$(grep -c "waiting for it'"'"'s \"q\" name to finish in iTerm2" "$work/launch.out")" -eq 1 ]'
kill -9 $c1
wait $lp
check "claude ran after the pid exited" '[ -e "$work/claude-ran" ]'
check "claude ran in the cwd with a space and a quote" '[ "$(sed -n 1p "$work/claude-ran")" = "$odd" ]'
check "claude ran with -r sessionId" '[ "$(sed -n 2,3p "$work/claude-ran" | tr "\n" " ")" = "-r sid-one " ]'
rm -f "$work/claude-ran"
(cd "$work" && PATH="$work/fake:$PATH" SHELL=/usr/bin/true /bin/zsh -f "$work/launcher-1" >"$work/launch.out" 2>&1)
check "shell launcher ends in the cwd" '[ ! -e "$work/claude-ran" ]'
kill -9 $c2

echo "== stop loop: idle stops, busy waits until idle"
reset
spawn; c1=$!; spawn; c2=$!
fake_claude ttys001 $c1 sid-one "$work/d1" idler idle
fake_claude ttys002 $c2 sid-two "$work/d2" worker busy
pane 1 1 ttys001 a
pane 1 2 ttys002 b
py "$itg" --timeout 1 >/dev/null 2>&1
loop_done "stopped idler" 30
check "idle session stopped" '! alive $c1'
sleep 1
check "busy session not stopped" 'alive $c2'
set_status $c2 waiting
sleep 1
check "waiting session not stopped" 'alive $c2'
set_status $c2 idle
loop_done "all sessions moved" 30
check "busy session stopped once idle" '! alive $c2'

echo "== stop loop: SIGKILL after the wait"
reset
/usr/bin/python3 -I -c 'import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(300)' & c1=$!; pids+=($c1)
sleep 0.3
fake_claude ttys001 $c1 sid-one "$work/d1" stubborn idle
pane 1 1 ttys001 a
py "$itg" --timeout 1 >/dev/null 2>&1
loop_done "all sessions moved" 40
check "a session that ignores SIGTERM gets SIGKILL" '! alive $c1 && grep -q SIGKILL "$work/restore/migrate.log"'

echo "== a claude process without a session file stays a shell pane"
reset
spawn; c1=$!
printf '1 Ss -zsh\n%s S+ claude\n' $c1 >"$work/ps-ttys001"; : >"$work/comm-$c1"; printf '%s' "$work/d1" >"$work/cwd-$c1"
pane 1 1 ttys001 a
out=$(py "$itg" --timeout 0.02 2>&1)
check "warns about the missing session file" 'grep -qi "no session file" <<<"$out"'
check "no claude -r for it" '! grep -q "claude -r" "$work"/launcher-*'
sleep 1.5
check "it is never stopped" 'alive $c1'
kill -9 $c1

echo "$fails failed"
[ $fails -eq 0 ]
