#!/bin/bash
# Usage: restart.sh [prompt]
# Stops this Claude session with SIGTERM, then types `claude --resume <id> <prompt>` into the same iTerm2 or Ghostty pane.
set -u
default_prompt="You were restarted with /restart. Continue the work you were doing before the restart. Background agents and shell jobs that had not finished were stopped: check which ones, and run them again if they are still needed."

if [ "${1:-}" = "--watch" ]; then
  pid=$2 app=$3 target=$4 cmd=$5
  sleep "${RESTART_DELAY:-2}"
  kill -TERM "$pid" 2>/dev/null
  for _ in $(seq $((${RESTART_WAIT:-20} * 10))); do
    kill -0 "$pid" 2>/dev/null || break
    sleep 0.1
  done
  kill -0 "$pid" 2>/dev/null && exit 1
  sleep 0.5
  # The id and the command go in as argv, so no value is ever spliced into AppleScript source.
  if [ "$app" = Ghostty ]; then
    osascript - "$target" "$cmd" <<'APPLESCRIPT' >/dev/null
on run argv
  set ttyPath to item 1 of argv
  set theCommand to item 2 of argv
  if application "Ghostty" is not running then return "no-ghostty"
  tell application "Ghostty"
    set matches to every terminal whose tty is ttyPath
    if (count of matches) is 0 then return "no-session"
    set t to item 1 of matches
    input text theCommand to t
    send key "enter" to t
  end tell
  return "ok"
end run
APPLESCRIPT
    exit 0
  fi
  osascript - "$target" "$cmd" <<'APPLESCRIPT' >/dev/null
on run argv
  set targetId to item 1 of argv
  set theCommand to item 2 of argv
  if application "iTerm2" is not running then return "no-iterm"
  tell application "iTerm2"
    repeat with w in windows
      repeat with t in tabs of w
        repeat with s in sessions of t
          if id of s is targetId then
            tell s to write text theCommand
            return "ok"
          end if
        end repeat
      end repeat
    end repeat
  end tell
  return "no-session"
end run
APPLESCRIPT
  exit 0
fi

prompt=${1:-$default_prompt}
quote() { printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"; }
pid=${CLAUDE_PID:-}
sid=${CLAUDE_CODE_SESSION_ID:-}
dir=$( [ -n "$pid" ] && lsof -a -p "$pid" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p' )
[ -n "$dir" ] || dir=$PWD
cmd="cd $(quote "$dir") && claude --resume $(quote "$sid") $(quote "$prompt")"

fail() {
  echo "$1. Restart by hand: run /exit, then:" >&2
  echo "$cmd"
  exit 1
}
[ -n "$pid" ] || fail "CLAUDE_PID is not set"
[ -n "$sid" ] || fail "CLAUDE_CODE_SESSION_ID is not set"
if [ "${TERM_PROGRAM:-}" = ghostty ]; then
  app=Ghostty
  t=$(ps -o tty= -p "$pid" | tr -d ' ')
  case $t in "" | "??") fail "No tty found for the claude process" ;; esac
  target=/dev/$t
else
  app=iTerm2
  target=${ITERM_SESSION_ID#*:}
  [ -n "${ITERM_SESSION_ID:-}" ] && [ -n "$target" ] || fail "ITERM_SESSION_ID is not set"
fi

nohup "$0" --watch "$pid" "$app" "$target" "$cmd" >/dev/null 2>&1 &
echo "Restarting in ${RESTART_DELAY:-2} s: this session stops, then the same pane runs claude --resume $sid."
