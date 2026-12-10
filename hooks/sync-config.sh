#!/usr/bin/env bash
# Commit and push changes to the tracked paths of ~/.claude (see .gitignore allowlist).
# Setup: make ~/.claude a git repo with a private remote as the upstream of its branch.
# CLAUDE_CONFIG_REPO overrides the folder.
# PostToolUse: runs only when the edited file is tracked. Stop: always runs, to catch edits made by Bash.
set -u
repo="${CLAUDE_CONFIG_REPO:-$HOME/.claude}"
input="$(cat)"
file="$(printf '%s' "$input" | jq -r '.tool_input.file_path // empty' 2>/dev/null)"

if [ -n "$file" ]; then
  case "$file" in
    "$repo/CLAUDE.md" | "$repo/skills/"* | "$repo/hooks/"* | "$repo/settings.json" | "$repo/settings.example.json" | "$repo/patches/"* | "$repo/agents/"* | "$repo/commands/"* | "$repo/workflows/"* | "$repo/project-notes/"* | "$repo/plugins/installed_plugins.json" | "$repo/plugins/known_marketplaces.json" | "$repo/.gitignore") ;;
    *) exit 0 ;;
  esac
fi

cd "$repo" || exit 0
paths=(CLAUDE.md skills hooks settings.json settings.example.json patches agents commands workflows project-notes plugins/installed_plugins.json plugins/known_marketplaces.json .gitignore)
existing=()
for p in "${paths[@]}"; do [ -e "$p" ] || git ls-files --error-unmatch -- "$p" >/dev/null 2>&1 && existing+=("$p"); done
paths=("${existing[@]}")
changed="$(git status --porcelain -- "${paths[@]}")"
if [ -n "$changed" ]; then
  git add -- "${paths[@]}"
  names="$(git diff --cached --name-only | paste -sd , - | sed 's/,/, /g')"
  git commit -q -m "Update ${names}" || exit 0
fi

if [ -n "$(git log --oneline @{u}..HEAD 2>/dev/null)" ]; then
  git push -q 2>/dev/null || true
fi
exit 0
