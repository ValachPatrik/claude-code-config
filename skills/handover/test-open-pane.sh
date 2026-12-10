#!/bin/bash
# Tests for open-pane.sh with a fake osascript first in PATH.
set -u
here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/bin"
cat >"$work/bin/osascript" <<'EOF'
#!/bin/bash
cat >"$FAKE_DIR/script"
printf '%s\n' "$@" >"$FAKE_DIR/args"
echo "${FAKE_REPLY:-ok 6F1D2BA0-a26a-4ce8-9899-537227ae879a}"
EOF
chmod +x "$work/bin/osascript"
# Fake ps: the first ancestor has no tty ("??"), the next one has $FAKE_TTY; with no FAKE_TTY none has one.
cat >"$work/bin/ps" <<'EOF'
#!/bin/bash
case "$*" in
  *tty=*)
    if [ -e "$FAKE_DIR/ps-seen" ] && [ -n "${FAKE_TTY:-}" ]; then echo "$FAKE_TTY"; else echo "??"; fi
    touch "$FAKE_DIR/ps-seen" ;;
  *ppid=*) if [ -n "${FAKE_TTY:-}" ]; then echo 999; else echo 1; fi ;;
esac
EOF
chmod +x "$work/bin/ps"
real_links_sum() { find "$HOME/.claude/session-state/links" -type f -exec shasum {} + 2>/dev/null | sort | shasum; }
real_before=$(real_links_sum)
export FAKE_DIR=$work PATH="$work/bin:$PATH" SESSION_STATE_DIR=$work/isolated-state
unset TERM_PROGRAM CLAUDE_CODE_SESSION_ID OPEN_PANE_FORCE
export OPEN_PANE_STATUS_CMD='echo 1 8192'
newid=6F1D2BA0-a26a-4ce8-9899-537227ae879a
fails=0
check() { if eval "$2"; then echo "ok   $1"; else echo "FAIL $1"; fails=$((fails + 1)); fi; }

dir="$work/it's a dir"
mkdir -p "$dir"
handover="$work/hand it's.md"
printf '# Handover\n' >"$handover"

out=$(ITERM_SESSION_ID="w0t1p0:ABC-123" "$here/open-pane.sh" "$dir" "$handover" "my-slug" 2>&1); code=$?
check "targets the right UUID" '[ "$(sed -n 2p "$work/args")" = "ABC-123" ]'
check "exits 0 on success" '[ $code -eq 0 ]'
check "script splits vertically" 'grep -q "split vertically with same profile" "$work/script"'
check "no keystrokes typed into the new pane" '! grep -q "write text" "$work/script"'
check "split starts the command itself" 'grep -q "split vertically with same profile command" "$work/script"'
check "focus goes back to the calling pane" 'grep -q "tell s to select" "$work/script"'
start=$(sed -n 3p "$work/args")
launcher=${start#/bin/zsh -li }
check "start command is zsh -li on a launcher" '[ "$start" != "$launcher" ] && [ -f "$launcher" ]'
check "launcher path has no space" '[ "$launcher" = "${launcher%% *}" ]'
mkdir -p "$work/fakeclaude"
printf '#!/bin/bash\nprintf "%%s\\n" "$PWD" "$@" >"%s/ran"\n' "$work" >"$work/fakeclaude/claude"
chmod +x "$work/fakeclaude/claude"
(PATH="$work/fakeclaude:$PATH" SHELL=/usr/bin/true zsh -f "$launcher")
check "launcher deletes itself" '[ ! -e "$launcher" ]'
check "dir with space and quote survives" '[ "$(sed -n 1p "$work/ran")" = "$dir" ]'
check "slug passed to -n" '[ "$(sed -n 2,3p "$work/ran" | tr "\n" " ")" = "-n my-slug " ]'
check "handover path survives in prompt" '[ "$(sed -n 4p "$work/ran")" = "Read $handover, then continue from its next step." ]'

rm -f "$work/args"
out=$(ITERM_SESSION_ID="w0t1p0:ABC-123" "$here/open-pane.sh" "$dir" "$work/missing.md" "my-slug" 2>&1); code=$?
check "a missing handover file fails" '[ $code -ne 0 ]'
check "a missing handover file names the file" 'printf "%s" "$out" | grep -qF "missing.md"'
check "a missing handover file opens no pane" '[ ! -e "$work/args" ]'

rm -f "$work/args"
out=$(env -u ITERM_SESSION_ID "$here/open-pane.sh" "$dir" "$handover" "my-slug" 2>&1); code=$?
check "no ITERM_SESSION_ID fails" '[ $code -ne 0 ]'
check "no ITERM_SESSION_ID prints the command" 'printf "%s" "$out" | grep -qF "claude -n"'
check "no ITERM_SESSION_ID skips osascript" '[ ! -e "$work/args" ]'

out=$(env -u ITERM_SESSION_ID TERM_PROGRAM=none "$here/open-pane.sh" "$dir" "$handover" "my-slug" handover 2>&1); code=$?
check "a handover pane is told to close the old session first" 'printf "%s" "$out" | grep -qF "First do section 7 of the handover skill"'
check "a split pane is not told to close anything" '! printf "%s" "$(env -u ITERM_SESSION_ID "$here/open-pane.sh" "$dir" "$handover" "my-slug" split 2>&1)" | grep -qF "section 7"'

out=$(FAKE_REPLY=no-iterm ITERM_SESSION_ID="w0t1p0:ABC-123" "$here/open-pane.sh" "$dir" "$handover" "my-slug" 2>&1); code=$?
check "iTerm not running fails" '[ $code -ne 0 ]'
check "iTerm not running prints the command" 'printf "%s" "$out" | grep -qF "claude -n"'

out=$(FAKE_REPLY=no-session ITERM_SESSION_ID="w0t1p0:ABC-123" "$here/open-pane.sh" "$dir" "$handover" "my-slug" 2>&1); code=$?
check "unknown session fails" '[ $code -ne 0 ]'

mkdir -p "$work/tmp"
out=$(TMPDIR="$work/tmp" FAKE_REPLY=no-session ITERM_SESSION_ID="w0t1p0:ABC-123" "$here/open-pane.sh" "$dir" "$handover" "my-slug" 2>&1)
check "a failed open leaves no launcher" '[ -z "$(ls "$work/tmp")" ]'

rm -f "$work/args"
home=$work/home
mkdir -p "$home/notes" && printf '# Handover\n' >"$home/notes/h.md"
out=$(HOME=$home ITERM_SESSION_ID="w0t1p0:ABC-123" "$here/open-pane.sh" "~/work" "~/notes/h.md" "s" 2>&1); code=$?
launcher=$(sed -n 3p "$work/args"); launcher=${launcher#/bin/zsh -li }
cmd=$(cat "$launcher"); rm -f "$launcher"
check "leading ~ in dir expands to HOME" 'printf "%s" "$cmd" | grep -qF "cd \"$home/work\"" || printf "%s" "$cmd" | grep -qF "cd '"'"'$home/work'"'"'"'
check "leading ~ in handover path expands to HOME" 'printf "%s" "$cmd" | grep -qF "Read $home/notes/h.md,"'
check "tilde not left in command" '! printf "%s" "$cmd" | grep -qF "~"'

for args in '"" "$handover" s' '"$dir" "" s' '"$dir" "$handover" ""' '"$dir" "$handover"'; do
  rm -f "$work/args"
  out=$(eval "ITERM_SESSION_ID=w0t1p0:ABC-123 \"$here/open-pane.sh\" $args" 2>&1); code=$?
  check "bad arguments ($args) exit 2" '[ $code -eq 2 ]'
  check "bad arguments ($args) print usage" 'printf "%s" "$out" | grep -q "^usage:"'
  check "bad arguments ($args) skip osascript" '[ ! -e "$work/args" ]'
done

ghostty() { rm -f "$work/args" "$work/script" "$work/ps-seen"; out=$(TERM_PROGRAM=ghostty ITERM_SESSION_ID= "$@" 2>&1); code=$?; }

ghostty env FAKE_TTY=ttys042 "$here/open-pane.sh" "$dir" "$handover" "my-slug"
check "ghostty: targets the calling tty past a tty-less parent" '[ "$(sed -n 2p "$work/args")" = "/dev/ttys042" ]'
check "ghostty: exits 0 on success" '[ $code -eq 0 ]'
check "ghostty: says Ghostty" 'printf "%s" "$out" | grep -q "in Ghostty"'
check "ghostty: finds the terminal by tty" 'grep -q "every terminal whose tty is" "$work/script"'
check "ghostty: splits to the right with a configuration" 'grep -q "direction right with configuration" "$work/script"'
check "ghostty: split starts the command itself" 'grep -q "set command of cfg to theCommand" "$work/script"'
check "ghostty: no keystrokes typed into the new pane" '! grep -q -e "input text" -e "send key" "$work/script"'
check "ghostty: does not focus the calling pane" '! grep -qE "focus t$" "$work/script"'
check "ghostty: records the pane the user is in before the split" 'grep -q "set prevTerm to focused terminal of selected tab of front window" "$work/script"'
check "ghostty: equalizes the splits after the new pane opens" 'grep -q "perform action \"equalize_splits\" on newTerm" "$work/script"'
check "ghostty: focus goes back to the pane the user was in" 'grep -q "focus prevTerm" "$work/script"'
check "ghostty: records the frontmost app before the split" 'grep -q "set prevApp to path to frontmost application" "$work/script"'
check "ghostty: gives the front back to another app" 'grep -q "activate application prevApp" "$work/script"'
check "ghostty: a failed refocus does not fail the open (sits in try)" '[ "$(awk "/^ *try\$/{t=1} /^ *end try\$/{t=0} /activate application prevApp/{print t}" "$work/script")" = 1 ]'
start=$(sed -n 3p "$work/args"); launcher=${start#/bin/zsh -li }
check "ghostty: start command is zsh -li on a launcher" '[ "$start" != "$launcher" ] && [ -f "$launcher" ]'
rm -f "$launcher"

ghostty "$here/open-pane.sh" "$dir" "$handover" "my-slug"
check "ghostty: no tty fails" '[ $code -ne 0 ]'
check "ghostty: no tty prints the command" 'printf "%s" "$out" | grep -qF "claude -n"'
check "ghostty: no tty skips osascript" '[ ! -e "$work/args" ]'

ghostty env FAKE_TTY=ttys042 FAKE_REPLY=no-ghostty "$here/open-pane.sh" "$dir" "$handover" "my-slug"
check "ghostty: not running fails" '[ $code -ne 0 ]'
check "ghostty: not running prints the command" 'printf "%s" "$out" | grep -qF "claude -n"'

rm -rf "$work/tmp"; mkdir -p "$work/tmp"
ghostty env TMPDIR="$work/tmp" FAKE_TTY=ttys042 FAKE_REPLY=no-session "$here/open-pane.sh" "$dir" "$handover" "my-slug"
check "ghostty: unknown terminal fails" '[ $code -ne 0 ]'
check "ghostty: a failed open leaves no launcher" '[ -z "$(ls "$work/tmp")" ]'

ghostty env FAKE_TTY=ttys042 SESSION_STATE_DIR="$work/tabstate" "$here/open-pane.sh" "$dir" "$handover" "my-slug"
check "ghostty: pane limit defaults to 5" '[ "$(sed -n 4p "$work/args")" = 5 ]'
check "ghostty: no closable names by default" '[ -z "$(sed -n 5p "$work/args")" ]'
check "ghostty: no overflow tab yet" '[ -z "$(sed -n 6p "$work/args")" ]'
check "ghostty: counts panes not named as closable" 'grep -q "name of x is not in closable" "$work/script"'
check "ghostty: opens a new tab when every tab is full" 'grep -q "new tab in w with configuration cfg" "$work/script"'
ghostty env FAKE_TTY=ttys042 PANE_LIMIT=3 CLOSABLE_PANES="old-a,old-b" "$here/open-pane.sh" "$dir" "$handover" "my-slug"
check "ghostty: PANE_LIMIT and CLOSABLE_PANES reach the script" '[ "$(sed -n 4p "$work/args")" = 3 ] && [ "$(sed -n 5p "$work/args")" = "old-a,old-b" ]'
check "ghostty: the calling tab is a candidate by default" '[ "$(sed -n 7p "$work/args")" = 0 ]'
ghostty env FAKE_TTY=ttys042 SKIP_CALLING_TAB=1 "$here/open-pane.sh" "$dir" "$handover" "my-slug"
check "ghostty: SKIP_CALLING_TAB reaches the script" '[ "$(sed -n 7p "$work/args")" = 1 ]'
check "ghostty: SKIP_CALLING_TAB keeps the calling tab out of the candidates" 'grep -q "skipCalling is \"0\"" "$work/script"'
ghostty env FAKE_TTY=ttys042 SESSION_STATE_DIR="$work/tabstate" FAKE_REPLY="ok T-NEW tab TAB-9" "$here/open-pane.sh" "$dir" "$handover" "my-slug"
check "ghostty: a new tab reports the pane id" '[ $code -eq 0 ] && printf "%s" "$out" | grep -q "Opened pane T-NEW in Ghostty (new tab)"'
check "ghostty: the new tab id is kept for the calling pane" '[ "$(cat "$work/tabstate/pane-tabs/ttys042")" = TAB-9 ]'
ghostty env FAKE_TTY=ttys042 SESSION_STATE_DIR="$work/tabstate" "$here/open-pane.sh" "$dir" "$handover" "my-slug"
check "ghostty: the next open tries the kept tab" '[ "$(sed -n 6p "$work/args")" = TAB-9 ]'

sse=$work/state
run_link() { rm -rf "$sse"; CLAUDE_CODE_SESSION_ID=sess-1 SESSION_STATE_DIR=$sse ITERM_SESSION_ID="w0t1p0:ABC-123" "$here/open-pane.sh" "$dir" "$handover" "my-slug" "$@" 2>&1; }
linkfile=$sse/links/sess-1.json
jfield() { python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); print(eval(sys.argv[2]))' "$linkfile" "$1"; }

out=$(run_link worker); code=$?
check "link written with kind worker" '[ $code -eq 0 ] && [ "$(jfield "len(d)")" = 1 ] && [ "$(jfield "d[0][\"kind\"]")" = worker ] && [ "$(jfield "d[0][\"toTerminalId\"]")" = $newid ] && [ "$(jfield "d[0][\"toName\"]")" = my-slug ] && [ "$(jfield "\",\".join(sorted(d[0]))")" = "at,handoverPath,kind,toName,toTerminalId" ] && [ "$(jfield "type(d[0][\"at\"]).__name__ in (\"int\",\"float\")")" = True ]'
check "link write keeps the output" '[ "$out" = "Opened pane $newid in iTerm2." ]'

out=$(run_link); code=$?
check "default kind is split (a default never closes the old session)" '[ "$(jfield "d[0][\"kind\"]")" = split ] && [ "$(jfield "\"fromPid\" in d[0] or \"fromApp\" in d[0]")" = False ]'
out=$(run_link handover); code=$?
check "link holds the handover path" '[ "$(jfield "d[0][\"handoverPath\"]")" = "$handover" ]'
check "iTerm2 handover without a tty: fromApp and fromItermId, no fromPid or fromTty" '[ "$(jfield "d[0][\"fromApp\"]")" = iTerm2 ] && [ "$(jfield "d[0][\"fromItermId\"]")" = ABC-123 ] && [ "$(jfield "\"fromPid\" in d[0] or \"fromTty\" in d[0]")" = False ]'

rm -rf "$sse" "$work/ps-seen"
out=$(FAKE_TTY=ttys042 CLAUDE_CODE_SESSION_ID=sess-1 SESSION_STATE_DIR=$sse ITERM_SESSION_ID="w0t1p0:ABC-123" "$here/open-pane.sh" "$dir" "$handover" "my-slug" handover 2>&1); code=$?
check "iTerm2 handover: fromPid and fromTty of the calling claude process" '[ $code -eq 0 ] && [ "$(jfield "d[0][\"fromPid\"]")" = 999 ] && [ "$(jfield "type(d[0][\"fromPid\"]).__name__")" = int ] && [ "$(jfield "d[0][\"fromTty\"]")" = /dev/ttys042 ] && [ "$(jfield "d[0][\"fromItermId\"]")" = ABC-123 ]'

rm -rf "$sse" "$work/ps-seen"
out=$(FAKE_REPLY="ok $newid src G-OLD" TERM_PROGRAM=ghostty ITERM_SESSION_ID= FAKE_TTY=ttys042 CLAUDE_CODE_SESSION_ID=sess-1 SESSION_STATE_DIR=$sse "$here/open-pane.sh" "$dir" "$handover" "my-slug" handover 2>&1); code=$?
check "ghostty handover: one walk gives the target tty and fromPid" '[ $code -eq 0 ] && [ "$(sed -n 2p "$work/args")" = /dev/ttys042 ] && [ "$(jfield "d[0][\"fromPid\"]")" = 999 ]'
check "ghostty handover: fromTty and fromApp, no fromItermId" '[ "$(jfield "d[0][\"fromTty\"]")" = /dev/ttys042 ] && [ "$(jfield "d[0][\"fromApp\"]")" = Ghostty ] && [ "$(jfield "\"fromItermId\" in d[0]")" = False ]'
check "ghostty handover: fromTerminalId is the id of the old terminal" '[ "$(jfield "d[0][\"fromTerminalId\"]")" = G-OLD ] && [ "$out" = "Opened pane $newid in Ghostty." ]'
check "ghostty: the script returns the id of the calling terminal" 'grep -q "\" src \" & (id of t)" "$work/script"'
rm -rf "$sse" "$work/ps-seen"
out=$(FAKE_REPLY="ok $newid tab TAB-7 src G-OLD" TERM_PROGRAM=ghostty ITERM_SESSION_ID= FAKE_TTY=ttys042 CLAUDE_CODE_SESSION_ID=sess-1 SESSION_STATE_DIR=$sse "$here/open-pane.sh" "$dir" "$handover" "my-slug" handover 2>&1); code=$?
check "ghostty handover in a new tab: pane id, tab id and fromTerminalId parsed" '[ "$out" = "Opened pane $newid in Ghostty (new tab)." ] && [ "$(jfield "d[0][\"toTerminalId\"]")" = $newid ] && [ "$(jfield "d[0][\"fromTerminalId\"]")" = G-OLD ] && [ "$(cat "$sse/pane-tabs/ttys042")" = TAB-7 ]'

rm -rf "$sse" "$work/ps-seen"
out=$(TERM_PROGRAM=ghostty ITERM_SESSION_ID= FAKE_TTY=ttys042 CLAUDE_CODE_SESSION_ID=sess-1 SESSION_STATE_DIR=$sse "$here/open-pane.sh" "$dir" "$handover" "my-slug" worker 2>&1); code=$?
check "ghostty worker: no from fields" '[ $code -eq 0 ] && [ "$(jfield "\",\".join(sorted(d[0]))")" = "at,handoverPath,kind,toName,toTerminalId" ]'

rm -rf "$sse"
out=$(cd "$work" && CLAUDE_CODE_SESSION_ID=sess-1 SESSION_STATE_DIR=$sse ITERM_SESSION_ID="w0t1p0:ABC-123" "$here/open-pane.sh" "$dir" "hand it's.md" "my-slug" 2>&1); code=$?
check "a relative handover path is stored absolute" '[ $code -eq 0 ] && [ "$(jfield "d[0][\"handoverPath\"]")" = "$(cd "$work" && pwd -P)/hand it'"'"'s.md" ]'

rm -rf "$sse"; rm -f "$work/args"
out=$(env -u CLAUDE_CODE_SESSION_ID SESSION_STATE_DIR=$sse ITERM_SESSION_ID="w0t1p0:ABC-123" "$here/open-pane.sh" "$dir" "$handover" "my-slug" 2>&1); code=$?
check "no CLAUDE_CODE_SESSION_ID: pane opens" '[ $code -eq 0 ] && [ -e "$work/args" ]'
check "no CLAUDE_CODE_SESSION_ID: no link file" '[ ! -e "$sse" ]'

run_link worker >/dev/null
CLAUDE_CODE_SESSION_ID=sess-1 SESSION_STATE_DIR=$sse ITERM_SESSION_ID="w0t1p0:ABC-123" "$here/open-pane.sh" "$dir" "$handover" "second" split >/dev/null 2>&1
check "second call appends, first entry kept" '[ "$(jfield "len(d)")" = 2 ] && [ "$(jfield "d[0][\"kind\"]")" = worker ] && [ "$(jfield "d[1][\"toName\"]")" = second ] && [ "$(jfield "d[1][\"kind\"]")" = split ]'

rm -f "$work/args"
out=$(run_link bogus); code=$?
check "bad kind: exit 2" '[ $code -eq 2 ]'
check "bad kind: usage error" 'printf "%s" "$out" | grep -q "^usage:"'
check "bad kind: no pane, no link" '[ ! -e "$work/args" ] && [ ! -e "$linkfile" ]'

rm -rf "$sse"; mkdir -p "$sse/links/sess-1.json"; rm -f "$work/args"
out=$(CLAUDE_CODE_SESSION_ID=sess-1 SESSION_STATE_DIR=$sse ITERM_SESSION_ID="w0t1p0:ABC-123" "$here/open-pane.sh" "$dir" "$handover" "my-slug" 2>&1); code=$?
check "failed link write: pane opened, exit 0, output kept" '[ $code -eq 0 ] && [ -e "$work/args" ] && [ "$out" = "Opened pane $newid in iTerm2." ]'
check "failed link write leaves no temp file" '[ -z "$(find "$sse/links" -maxdepth 1 -name "*.tmp")" ]'

for badid in "../evil" "." ".." "a/b"; do
  rm -rf "$sse"; mkdir -p "$sse/links"; rm -f "$work/args"
  out=$(CLAUDE_CODE_SESSION_ID=$badid SESSION_STATE_DIR=$sse ITERM_SESSION_ID="w0t1p0:ABC-123" "$here/open-pane.sh" "$dir" "$handover" "my-slug" 2>&1); code=$?
  check "session id '$badid': pane opens" '[ $code -eq 0 ] && [ -e "$work/args" ]'
  check "session id '$badid': nothing written" '[ -z "$(find "$sse" -type f)" ]'
done

rm -rf "$sse"; rm -f "$work/args"
out=$(FAKE_REPLY="ok NEW-UUID" run_link); code=$?
check "non-UUID reply: pane opens, output kept" '[ $code -eq 0 ] && [ -e "$work/args" ] && [ "$out" = "Opened pane NEW-UUID in iTerm2." ]'
check "non-UUID reply: no link file" '[ -z "$(find "$sse" -type f 2>/dev/null)" ]'

out=$(FAKE_REPLY="ok 0a1b2c3d-4e5f-6A7B-8c9d-0E1F2A3B4C5D" run_link); code=$?
check "UUID reply: one link entry" '[ $code -eq 0 ] && [ "$(jfield "len(d)")" = 1 ] && [ "$(jfield "d[0][\"toTerminalId\"]")" = 0a1b2c3d-4e5f-6A7B-8c9d-0E1F2A3B4C5D ]'

rm -rf "$sse"; rm -f "$work/args"
out=$(CLAUDE_CODE_SESSION_ID=sess-1 SESSION_STATE_DIR=$sse ITERM_SESSION_ID="w0t1p0:ABC-123" "$here/open-pane.sh" --cmd "$dir" "tp" "echo it's ok" 2>&1); code=$?
check "--cmd: opens a pane without a handover file" '[ $code -eq 0 ] && [ -e "$work/args" ]'
launcher=$(sed -n 3p "$work/args"); launcher=${launcher#/bin/zsh -li }
check "--cmd: launcher runs cd <dir> && <command>" '[ "$(sed -n 2p "$launcher")" = "cd '"'"'$work/it'"'"'\\'"'"''"'"'s a dir'"'"' && echo it'"'"'s ok" ]'
rm -f "$launcher"
check "--cmd: writes no link file" '[ ! -e "$sse" ]'

for args in '--cmd' '--cmd "$dir"' '--cmd "$dir" tp' '--cmd "" tp c' '--cmd "$dir" "" c' '--cmd "$dir" tp ""'; do
  rm -f "$work/args"
  out=$(eval "ITERM_SESSION_ID=w0t1p0:ABC-123 \"$here/open-pane.sh\" $args" 2>&1); code=$?
  check "--cmd bad arguments ($args) exit 2" '[ $code -eq 2 ]'
  check "--cmd bad arguments ($args) name both forms" 'printf "%s" "$out" | grep -q "^usage:.*--cmd"'
  check "--cmd bad arguments ($args) skip osascript" '[ ! -e "$work/args" ]'
done

rm -f "$work/args"
out=$(ITERM_SESSION_ID="w0t1p0:ABC-123" "$here/open-pane.sh" "$dir" "$work/missing.md" tp 2>&1); code=$?
check "old form after --cmd still needs the handover file" '[ $code -eq 2 ] && [ ! -e "$work/args" ]'

gate() {
  rm -f "$work/args"
  out=$(env OPEN_PANE_STATUS_CMD="$1" OPEN_PANE_FORCE="${2:-}" ITERM_SESSION_ID="w0t1p0:ABC-123" "$here/open-pane.sh" "$dir" "$handover" tp "${3:-worker}" 2>&1); code=$?
}
gate 'echo 2 8192'
check "pressure 2 refuses" '[ $code -eq 3 ] && [ ! -e "$work/args" ]'
check "refusal names the close rule" 'printf "%s" "$out" | grep -q "close a finished or idle session"'
check "refusal names the override" 'printf "%s" "$out" | grep -q "OPEN_PANE_FORCE=1"'
gate 'echo 1 2500'
check "under 3 GB available refuses" '[ $code -eq 3 ] && [ ! -e "$work/args" ]'
gate 'echo 1 3072'
check "exactly 3 GB available opens" '[ $code -eq 0 ] && [ -e "$work/args" ]'
gate 'echo 4 100' 1
check "OPEN_PANE_FORCE=1 opens" '[ $code -eq 0 ] && [ -e "$work/args" ]'
gate 'echo 1 -500'
check "negative free memory refuses" '[ $code -eq 3 ] && [ ! -e "$work/args" ]'
gate 'exit 7'
check "a failing probe opens with a warning" '[ $code -eq 0 ] && printf "%s" "$out" | grep -qi "memory check failed"'
gate 'echo garbage'
check "an unparsable probe opens with a warning" '[ $code -eq 0 ] && printf "%s" "$out" | grep -qi "memory check failed"'
gate 'echo 4 100' '' handover
check "handover skips the memory check (it replaces the caller)" '[ $code -eq 0 ] && [ -e "$work/args" ]'
gate 'echo 4 100' '' split
check "split at pressure 4 refuses" '[ $code -eq 3 ] && [ ! -e "$work/args" ]'
rm -f "$work/args"
out=$(OPEN_PANE_STATUS_CMD='echo 4 100' ITERM_SESSION_ID="w0t1p0:ABC-123" "$here/open-pane.sh" "$dir" "$handover" tp 2>&1); code=$?
check "default kind keeps the memory check" '[ $code -eq 3 ] && [ ! -e "$work/args" ]'
rm -f "$work/args"
out=$(OPEN_PANE_STATUS_CMD='echo 4 100' ITERM_SESSION_ID="w0t1p0:ABC-123" "$here/open-pane.sh" --cmd "$dir" tp "echo hi" 2>&1); code=$?
check "--cmd skips the memory check" '[ $code -eq 0 ] && [ -e "$work/args" ]'

check "open-pane.sh line 1 is the bash shebang" '[ "$(head -n 1 "$here/open-pane.sh")" = "#!/bin/bash" ]'
check "the real links directory is unchanged" '[ "$(real_links_sum)" = "$real_before" ]'

echo "$fails failed checks"
[ $fails -eq 0 ]
