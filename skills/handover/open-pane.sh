#!/bin/bash
# Usage: open-pane.sh <dir> <handover-file> <name> [handover|worker|split]   (default split; only handover lets the new session close this one)
#        open-pane.sh --cmd <dir> <name> <command>
# Splits the calling Ghostty or iTerm2 pane vertically and starts claude (or the command) in the new pane.
set -u
usage="usage: open-pane.sh <dir> <handover-file> <name> [handover|worker|split (default)] | open-pane.sh --cmd <dir> <name> <command>"
quote() { printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"; }
if [ "${1:-}" = "--cmd" ]; then
  if [ $# -ne 4 ] || [ -z "$2" ] || [ -z "$3" ] || [ -z "$4" ]; then
    echo "$usage" >&2
    exit 2
  fi
  dir=$2 slug=$3 kind=cmd handover=
  case $dir in "~" | "~/"*) dir=$HOME${dir#"~"} ;; esac
  cmd="cd $(quote "$dir") && $4"
else
if [ $# -lt 3 ] || [ $# -gt 4 ] || [ -z "$1" ] || [ -z "$2" ] || [ -z "$3" ]; then
  echo "$usage" >&2
  exit 2
fi
dir=$1 handover=$2 slug=$3 kind=${4:-split}
case $kind in handover | worker | split) ;; *) echo "$usage" >&2; exit 2 ;; esac
case $dir in "~" | "~/"*) dir=$HOME${dir#"~"} ;; esac
case $handover in "~/"*) handover=$HOME${handover#"~"} ;; esac
if [ ! -s "$handover" ]; then
  echo "no handover file at $handover: write it first, then open the pane" >&2
  exit 2
fi
prompt="Read $handover, then continue from its next step."
# A handover pane replaces the old session: it must close it, and no other rule makes it.
[ "$kind" = handover ] && prompt="Read $handover. First do section 7 of the handover skill (close the previous session), then continue from its next step."
cmd="cd $(quote "$dir") && claude -n $(quote "$slug") $(quote "$prompt")"
fi

# Admission: a new claude session needs calm memory. The probe prints "<pressure level> <available MB>".
probe() {
  if [ -n "${OPEN_PANE_STATUS_CMD:-}" ]; then bash -c "$OPEN_PANE_STATUS_CMD"; return; fi
  python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); import heavy_queue as h; r = h.pane_check(); print(r[0], int(r[1]))' "$HOME/.claude/hooks"
}
admit() {
  [ "$kind" = cmd ] && return 0
  # A handover replaces the calling session, so the session count does not grow.
  [ "$kind" = handover ] && return 0
  [ "${OPEN_PANE_FORCE:-}" = 1 ] && return 0
  local reading level free
  reading=$(probe 2>/dev/null)
  read -r level free <<<"$reading"
  case ${level#-}${free#-} in *[!0-9]* | "") echo "memory check failed: opening the pane without it" >&2; return 0 ;; esac
  [ -n "$level" ] && [ -n "$free" ] || { echo "memory check failed: opening the pane without it" >&2; return 0; }
  [ "$level" -lt 2 ] && [ "$free" -ge 3072 ] && return 0
  echo "Not opening a pane: memory pressure level $level, $((free / 1024)) GB available (opens only at level 1 with 3 GB or more available)." >&2
  echo "Rule: close a finished or idle session (task done, PR merged, or waiting on the user for over 1 h with a handover saved), then retry." >&2
  echo "Claude sessions by memory (close from the top):" >&2
  ps -axo rss=,tty=,command= 2>/dev/null | awk '$3 ~ /claude/ && $2 != "??" {printf "  %d MB  %s\n", $1/1024, $2}' | sort -rn | head -8 >&2
  echo "To open anyway: OPEN_PANE_FORCE=1 open-pane.sh ..." >&2
  exit 3
}
admit

fallback() {
  rm -f "${launcher:-}"
  echo "$1. Run this in a new terminal:" >&2
  echo "$cmd"
  exit 1
}

# The Bash tool's shell has no tty; the claude process above it has the pane's tty. Prints "<pid> <tty>".
calling_proc() {
  local pid=$PPID t
  while [ -n "$pid" ] && [ "$pid" -gt 1 ]; do
    t=$(ps -o tty= -p "$pid" | tr -d ' ')
    case $t in "" | "??") ;; *) echo "$pid /dev/$t"; return 0 ;; esac
    pid=$(ps -o ppid= -p "$pid" | tr -d ' ')
  done
  return 1
}

from_pid= from_tty= from_term=
if [ "${TERM_PROGRAM:-}" = ghostty ] || [ "$kind" = handover ]; then
  read -r from_pid from_tty <<<"$(calling_proc)"
fi
if [ "${TERM_PROGRAM:-}" = ghostty ]; then
  app=Ghostty
  target=$from_tty
  [ -n "$target" ] || fallback "No tty found for the calling Ghostty pane"
else
  app=iTerm2
  target=${ITERM_SESSION_ID#*:}
  [ -n "${ITERM_SESSION_ID:-}" ] && [ -n "$target" ] || fallback "ITERM_SESSION_ID is not set"
fi

# Typed text (write text) mixes with keys the user presses while the new pane starts,
# so the pane runs a launcher as its start command instead.
launcher=$(mktemp "${TMPDIR:-/tmp}/handover-pane.XXXXXX") || fallback "mktemp failed"
case $launcher in *" "*) rm -f "$launcher"; fallback "the launcher path has a space" ;; esac
printf 'rm -f -- "$0"\n%s\nexec "${SHELL:-/bin/zsh}" -l\n' "$cmd" >"$launcher"
start="/bin/zsh -li $launcher"

# The ids and the command go in as argv, so no value is ever spliced into AppleScript source.
if [ $app = Ghostty ]; then
  tabfile=${SESSION_STATE_DIR:-$HOME/.claude/session-state}/pane-tabs/${target##*/}
  overflow=$(cat "$tabfile" 2>/dev/null)
  reply=$(osascript - "$target" "$start" "${PANE_LIMIT:-5}" "${CLOSABLE_PANES:-}" "$overflow" "${SKIP_CALLING_TAB:-0}" <<'APPLESCRIPT'
on run argv
  set ttyPath to item 1 of argv
  set theCommand to item 2 of argv
  set paneLimit to (item 3 of argv) as integer
  set AppleScript's text item delimiters to ","
  set closable to text items of (item 4 of argv)
  set AppleScript's text item delimiters to ""
  set overflowId to item 5 of argv
  set skipCalling to item 6 of argv
  if application "Ghostty" is not running then return "no-ghostty"
  set prevApp to path to frontmost application as text
  tell application "Ghostty"
    set matches to every terminal whose tty is ttyPath
    if (count of matches) is 0 then return "no-session"
    set t to item 1 of matches
    set prevTerm to missing value
    try
      set prevTerm to focused terminal of selected tab of front window
    end try
    set cfg to new surface configuration
    set command of cfg to theCommand
    -- The calling tab first, then the tab this caller opened last; a tab is full at paneLimit live panes.
    set w to missing value
    set candidates to {}
    repeat with ww in windows
      repeat with tb in tabs of ww
        if (count of (every terminal of tb whose tty is ttyPath)) > 0 then
          set w to ww
          if skipCalling is "0" then set candidates to {{tb, t}} & candidates
        else if overflowId is not "" and (id of tb) is overflowId then
          set candidates to candidates & {{tb, missing value}}
        end if
      end repeat
    end repeat
    set newTerm to missing value
    set newTab to ""
    repeat with c in candidates
      set tb to item 1 of c
      set live to 0
      repeat with x in terminals of tb
        if name of x is not in closable then set live to live + 1
      end repeat
      if live < paneLimit then
        set anchor to item 2 of c
        if anchor is missing value then set anchor to last terminal of tb
        set newTerm to split anchor direction right with configuration cfg
        exit repeat
      end if
    end repeat
    if newTerm is missing value then
      set nt to new tab in w with configuration cfg
      set newTab to id of nt
      set newTerm to focused terminal of nt
    end if
    set newId to id of newTerm
    -- Each split halves only the calling pane; without this, repeated handovers leave slivers.
    if newTab is "" then perform action "equalize_splits" on newTerm
  end tell
  -- Put the user back where they were, not on the calling pane.
  -- The pane exists now: a failed refocus must not fail the call, or fallback deletes its launcher.
  try
    if prevApp ends with "Ghostty.app:" then
      if prevTerm is not missing value then tell application "Ghostty" to focus prevTerm
    else
      activate application prevApp
    end if
  end try
  if newTab is "" then return "ok " & newId & " src " & (id of t)
  return "ok " & newId & " tab " & newTab & " src " & (id of t)
end run
APPLESCRIPT
  ) || fallback "osascript failed"
  case $reply in "ok "*" src "*) from_term=${reply##* src } reply=${reply% src *} ;; esac
  case $reply in
    "ok "*" tab "*)
      mkdir -p "${tabfile%/*}" && printf '%s\n' "${reply##* tab }" >"$tabfile"
      reply=${reply% tab *} tabnote=" (new tab)" ;;
  esac
else
  reply=$(osascript - "$target" "$start" <<'APPLESCRIPT'
on run argv
  set targetId to item 1 of argv
  set theCommand to item 2 of argv
  if application "iTerm2" is not running then return "no-iterm"
  tell application "iTerm2"
    repeat with w in windows
      repeat with t in tabs of w
        repeat with s in sessions of t
          if id of s is targetId then
            tell s to set newSession to (split vertically with same profile command theCommand)
            tell s to select
            return "ok " & (id of newSession)
          end if
        end repeat
      end repeat
    end repeat
  end tell
  return "no-session"
end run
APPLESCRIPT
  ) || fallback "osascript failed"
fi

write_link() {
  [ "$kind" = cmd ] && return 0
  case ${CLAUDE_CODE_SESSION_ID:-} in "" | . | .. | */*) return 0 ;; esac
  [[ $1 =~ ^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$ ]] || return 0
  local d=${SESSION_STATE_DIR:-$HOME/.claude/session-state}/links
  mkdir -p "$d" || return 0
  local iterm_id=
  [ $app = iTerm2 ] && iterm_id=$target
  python3 -I - "$d" "$CLAUDE_CODE_SESSION_ID" "$kind" "$1" "$slug" "$handover" "$app" "$from_pid" "$from_tty" "$iterm_id" "$from_term" <<'PY' >/dev/null 2>&1
import json, os, sys, tempfile, time
d, sid, kind, tid, name, handover, app, from_pid, from_tty, iterm_id, from_term = sys.argv[1:12]
path = os.path.join(d, sid + ".json")
try:
    with open(path) as f:
        links = json.load(f)
    if not isinstance(links, list):
        links = []
except Exception:
    links = []
entry = {"kind": kind, "toTerminalId": tid, "toName": name, "at": time.time(),
         "handoverPath": os.path.abspath(handover)}
if kind == "handover":
    entry["fromApp"] = app
    if from_pid.isdigit() and from_tty:
        entry["fromPid"] = int(from_pid)
        entry["fromTty"] = from_tty
    if iterm_id:
        entry["fromItermId"] = iterm_id
    if from_term:
        entry["fromTerminalId"] = from_term
links.append(entry)
fd, tmp = tempfile.mkstemp(dir=d, suffix=".tmp")
try:
    with os.fdopen(fd, "w") as f:
        json.dump(links, f)
    os.replace(tmp, path)
except BaseException:
    os.unlink(tmp)
    raise
PY
  return 0
}

case $reply in
  "ok "*) write_link "${reply#ok }"; echo "Opened pane ${reply#ok } in $app${tabnote:-}." ;;
  no-iterm | no-ghostty) fallback "$app is not running" ;;
  *) fallback "No $app pane matches $target" ;;
esac
