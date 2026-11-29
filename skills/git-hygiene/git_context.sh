#!/usr/bin/env bash
# Print the git picture of a repo in one call: status, commits and diff stats.
# Read-only: it never fetches and never changes the repo or its index.
# No "set -e" on purpose: one failed section must not hide the others.
set -u

usage() {
  cat <<'EOF'
Usage: git_context.sh [-C <repo>] [--base <ref>] [--diff] [-n <N>]
  -C <repo>    run in this repo (default: current directory)
  --base <ref> compare against this ref (default: merge-base with origin/main, then origin/master)
  --diff       also print the full diffs, not only the stats
  -n <N>       show at most N commits (default: 20)
Exit code: 0 all sections worked, 1 a section failed, 2 not a git repo.
EOF
}

repo="."
base=""
full=0
max=20
while [ $# -gt 0 ]; do
  case "$1" in
    -C) repo="${2:-}"; shift 2 ;;
    --base) base="${2:-}"; shift 2 ;;
    --diff) full=1; shift ;;
    -n) max="${2:-}"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done
case "$max" in ''|*[!0-9]*) echo "-n needs a number" >&2; exit 2 ;; esac

if ! git -C "$repo" rev-parse --git-dir >/dev/null 2>&1; then
  echo "error: not a git repository: $repo"
  exit 2
fi

status=0

# Run a git command. Print its output, or a "!!" line when it fails.
g() {
  local out err rc errfile
  errfile=$(mktemp)
  out=$(git -C "$repo" "$@" 2>"$errfile")
  rc=$?
  err=$(cat "$errfile")
  rm -f "$errfile"
  if [ $rc -ne 0 ]; then
    echo "!! git $* failed (exit $rc): $err"
    status=1
    return $rc
  fi
  [ -n "$out" ] && printf '%s\n' "$out"
  return 0
}

echo "== status =="
g status -sb

base_sha=""
if [ -n "$base" ]; then
  base_sha=$(git -C "$repo" rev-parse --short "$base" 2>/dev/null) || base_sha="?"
else
  for cand in origin/main origin/master; do
    if git -C "$repo" merge-base HEAD "$cand" >/dev/null 2>&1; then
      base="$cand"
      base_sha=$(git -C "$repo" rev-parse --short "$cand")
      break
    fi
  done
fi
if [ -n "$base" ]; then
  echo "== base: $base $base_sha =="
else
  echo "== base: none =="
fi

echo "== commits since base =="
if [ -n "$base" ]; then
  out=$(g log --oneline -n "$max" "$base..HEAD")
  case "$out" in "!! git "*) status=1 ;; esac
  if [ -n "$out" ]; then printf '%s\n' "$out"; else echo "(none)"; fi
  if total=$(git -C "$repo" rev-list --count "$base..HEAD" 2>/dev/null) && [ "$total" -gt "$max" ]; then
    echo "($((total - max)) more not shown)"
  fi
else
  g log --oneline -n "$max"
  if total=$(git -C "$repo" rev-list --count HEAD 2>/dev/null) && [ "$total" -gt "$max" ]; then
    echo "($((total - max)) more not shown)"
  fi
fi

# Print a diff section; "(none)" when it is empty.
section() {
  local title="$1"; shift
  echo "== $title =="
  local out
  out=$(g "$@")
  case "$out" in "!! git "*) status=1 ;; esac
  if [ -n "$out" ]; then printf '%s\n' "$out"; else echo "(none)"; fi
}

if [ -n "$base" ]; then
  section "committed diff stat" diff --stat "$base...HEAD"
fi
section "staged diff stat" diff --cached --stat
section "unstaged diff stat" diff --stat

if [ $full -eq 1 ]; then
  if [ -n "$base" ]; then
    echo "== committed diff =="
    g diff "$base...HEAD"
  fi
  echo "== staged diff =="
  g diff --cached
  echo "== unstaged diff =="
  g diff
fi

exit $status
