#!/usr/bin/env bash
# Re-apply ~/.claude/patches/*.patch to the installed plugin version; a plugin update overwrites the cache.
# Each patch names its plugin on line 1 ("# plugin: <name>@<marketplace>") and uses paths relative to the plugin root.
set -u
repo="${CLAUDE_CONFIG_REPO:-$HOME/.claude}"
cat >/dev/null
msgs=()

for p in "$repo"/patches/*.patch; do
  [ -f "$p" ] || continue
  key="$(sed -n '1s/^# plugin: //p' "$p")"
  [ -n "$key" ] || continue
  dir="$(jq -r --arg k "$key" '.plugins[$k][0].installPath // empty' "$HOME/.claude/plugins/installed_plugins.json" 2>/dev/null)"
  name="$(basename "$p")"
  if [ -z "$dir" ] || [ ! -d "$dir" ]; then
    msgs+=("$name: plugin $key is not installed")
  elif patch -d "$dir" -p0 -R --dry-run -s -f <"$p" >/dev/null 2>&1; then
    :
  elif patch -d "$dir" -p0 --dry-run -s -f <"$p" >/dev/null 2>&1 && patch -d "$dir" -p0 -s -f <"$p" >/dev/null 2>&1; then
    msgs+=("$name: re-applied to $(basename "$dir")")
  else
    msgs+=("$name: no longer applies to $key $(basename "$dir") - update the patch by hand")
  fi
done

if [ ${#msgs[@]} -gt 0 ]; then
  jq -cn --arg m "Patches: $(printf '%s; ' "${msgs[@]}")" '{systemMessage: $m}'
fi
exit 0
