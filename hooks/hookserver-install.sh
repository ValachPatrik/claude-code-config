#!/usr/bin/env bash
# Write the hook server plist to LaunchAgents, load it, and check that the server answers.
# HOOKSERVER_PYTHON sets the interpreter (default: python3 on PATH).
set -eu
label=com.claude.hookserver
dst="$HOME/Library/LaunchAgents/$label.plist"
python="${HOOKSERVER_PYTHON:-$(command -v python3)}"
mkdir -p "$HOME/.claude/state" "$HOME/Library/LaunchAgents"
cat > "$dst" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$label</string>
  <key>ProgramArguments</key>
  <array>
    <string>$python</string>
    <string>-I</string>
    <string>$HOME/.claude/hooks/hookserver.py</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>1</integer>
  <key>StandardOutPath</key><string>$HOME/.claude/state/hookserver.log</string>
  <key>StandardErrorPath</key><string>$HOME/.claude/state/hookserver.log</string>
</dict>
</plist>
EOF
launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$dst"
for _ in 1 2 3 4 5 6 7 8 9 10; do
  if out="$(curl -sf -m 2 -H 'X-Claude-Hook: 1' -H 'Content-Type: application/json' \
      -d '{"hook_event_name":"PreToolUse","tool_name":"Bash","tool_input":{"command":"true"}}' \
      http://127.0.0.1:47800/pre/bash-monitor)"; then
    echo "hookserver answers on 127.0.0.1:47800: $out"
    exit 0
  fi
  sleep 1
done
echo "hookserver does not answer on 127.0.0.1:47800. Read ~/.claude/state/hookserver.log." >&2
exit 1
