#!/bin/bash
# Tests for restart.sh with a fake osascript and a fake claude process (sleep).
set -u
here=$(cd "$(dirname "$0")" && pwd)
work=$(cd "$(mktemp -d)" && pwd -P)
trap 'kill $(jobs -p) 2>/dev/null; rm -rf "$work"' EXIT
mkdir -p "$work/bin" "$work/fakeclaude"
cat >"$work/bin/osascript" <<'EOF'
#!/bin/bash
cat >"$FAKE_DIR/script"
printf '%s\n' "$@" >"$FAKE_DIR/args"
echo "${FAKE_REPLY:-ok}"
EOF
chmod +x "$work/bin/osascript"
printf '#!/bin/bash\nprintf "%%s\\n" "$PWD" "$@" >"%s/ran"\n' "$work" >"$work/fakeclaude/claude"
chmod +x "$work/fakeclaude/claude"
export FAKE_DIR=$work PATH="$work/bin:$PATH" RESTART_DELAY=0 RESTART_WAIT=3
unset TERM_PROGRAM
fails=0
check() { if eval "$2"; then echo "ok   $1"; else echo "FAIL $1"; fails=$((fails + 1)); fi; }
wait_for() { for _ in $(seq 50); do [ -e "$1" ] && return 0; sleep 0.1; done; return 1; }

proj="$work/it's a project"
mkdir -p "$proj"
(cd "$proj" && exec sleep 60) &
victim=$!
sleep 0.2

out=$(CLAUDE_PID=$victim CLAUDE_CODE_SESSION_ID=sess-123 ITERM_SESSION_ID="w0t1p0:ABC-123" "$here/restart.sh" 2>&1); code=$?
check "exits 0 when it schedules the restart" '[ $code -eq 0 ]'
wait_for "$work/args"
check "stops the claude process" '! kill -0 $victim 2>/dev/null'
check "types into the same pane" '[ "$(sed -n 2p "$work/args")" = "ABC-123" ]'
check "writes text, does not split" 'grep -q "write text" "$work/script" && ! grep -q "split" "$work/script"'
cmd=$(sed -n 3p "$work/args")
(PATH="$work/fakeclaude:$PATH"; eval "$cmd")
check "resumes in the claude process cwd" '[ "$(sed -n 1p "$work/ran")" = "$proj" ]'
check "resumes the same session id" '[ "$(sed -n 2,3p "$work/ran" | tr "\n" " ")" = "--resume sess-123 " ]'
check "sends the default continue prompt" 'sed -n 4p "$work/ran" | grep -q "^You were restarted with /restart"'

rm -f "$work/args" "$work/ran"
(cd "$proj" && exec sleep 60) &
victim=$!
sleep 0.2
CLAUDE_PID=$victim CLAUDE_CODE_SESSION_ID=sess-123 ITERM_SESSION_ID="w0t1p0:ABC-123" "$here/restart.sh" "go on with 'task' 2" >/dev/null 2>&1
wait_for "$work/args"
(PATH="$work/fakeclaude:$PATH"; eval "$(sed -n 3p "$work/args")")
check "custom prompt with quotes survives" '[ "$(sed -n 4p "$work/ran")" = "go on with '"'"'task'"'"' 2" ]'

rm -f "$work/args"
bash -c 'trap "" TERM; while :; do sleep 0.1; done' &
stubborn=$!
sleep 0.2
CLAUDE_PID=$stubborn CLAUDE_CODE_SESSION_ID=sess-123 ITERM_SESSION_ID="w0t1p0:ABC-123" "$here/restart.sh" >/dev/null 2>&1
# Wait for the watcher to give up; a slow machine needs more than RESTART_WAIT.
for _ in $(seq 150); do pgrep -f "restart.sh --watch $stubborn" >/dev/null || break; sleep 0.1; done
check "the watcher gave up on the stubborn process" '! pgrep -f "restart.sh --watch $stubborn" >/dev/null'
check "a process that ignores TERM is not killed hard" 'kill -0 $stubborn 2>/dev/null'
check "a process that does not exit gets no typed command" '[ ! -e "$work/args" ]'
kill -9 $stubborn 2>/dev/null

for missing in CLAUDE_PID CLAUDE_CODE_SESSION_ID ITERM_SESSION_ID; do
  (cd "$proj" && exec sleep 60) &
  victim=$!
  sleep 0.2
  rm -f "$work/args"
  out=$(env CLAUDE_PID=$victim CLAUDE_CODE_SESSION_ID=sess-123 ITERM_SESSION_ID="w0t1p0:ABC-123" -u $missing "$here/restart.sh" 2>&1); code=$?
  sleep 0.5
  check "no $missing fails" '[ $code -ne 0 ]'
  check "no $missing leaves claude running" 'kill -0 $victim 2>/dev/null'
  check "no $missing calls no osascript" '[ ! -e "$work/args" ]'
  kill $victim 2>/dev/null
done
out=$(env -u ITERM_SESSION_ID CLAUDE_PID=1 CLAUDE_CODE_SESSION_ID=sess-123 "$here/restart.sh" 2>&1)
check "no pane prints the manual command" 'printf "%s" "$out" | grep -qF "claude --resume"'

mkdir -p "$work/psbin"
printf '#!/bin/bash\necho "${FAKE_TTY:-??}"\n' >"$work/psbin/ps"
chmod +x "$work/psbin/ps"
rm -f "$work/args" "$work/script" "$work/ran"
(cd "$proj" && exec sleep 60) &
victim=$!
sleep 0.2
out=$(env -u ITERM_SESSION_ID PATH="$work/psbin:$PATH" TERM_PROGRAM=ghostty FAKE_TTY=ttys042 CLAUDE_PID=$victim CLAUDE_CODE_SESSION_ID=sess-123 "$here/restart.sh" 2>&1); code=$?
check "ghostty: exits 0 when it schedules the restart" '[ $code -eq 0 ]'
wait_for "$work/args"
check "ghostty: stops the claude process" '! kill -0 $victim 2>/dev/null'
check "ghostty: targets the claude process tty" '[ "$(sed -n 2p "$work/args")" = "/dev/ttys042" ]'
check "ghostty: finds the terminal by tty" 'grep -q "every terminal whose tty is" "$work/script"'
check "ghostty: types the command and presses enter" 'grep -q "input text theCommand to t" "$work/script" && grep -q "send key \"enter\" to t" "$work/script"'
check "ghostty: does not split" '! grep -q "split" "$work/script"'
(PATH="$work/fakeclaude:$PATH"; eval "$(sed -n 3p "$work/args")")
check "ghostty: resumes the same session id" '[ "$(sed -n 2,3p "$work/ran" | tr "\n" " ")" = "--resume sess-123 " ]'

rm -f "$work/args"
(cd "$proj" && exec sleep 60) &
victim=$!
sleep 0.2
out=$(env -u ITERM_SESSION_ID -u FAKE_TTY PATH="$work/psbin:$PATH" TERM_PROGRAM=ghostty CLAUDE_PID=$victim CLAUDE_CODE_SESSION_ID=sess-123 "$here/restart.sh" 2>&1); code=$?
sleep 0.5
check "ghostty: no tty fails" '[ $code -ne 0 ]'
check "ghostty: no tty prints the manual command" 'printf "%s" "$out" | grep -qF "claude --resume"'
check "ghostty: no tty leaves claude running" 'kill -0 $victim 2>/dev/null'
check "ghostty: no tty calls no osascript" '[ ! -e "$work/args" ]'
kill $victim 2>/dev/null

echo "$fails failed checks"
[ $fails -eq 0 ]
