---
name: git-hygiene
description: "Use before `git add`, `git commit`, `git checkout`, `git restore`, editing JSON or YAML by script, or writing a shell loop over branches or files. Never round-trip a structured data file to change one field. Never `git add -A <dir>`. Never restore a mutated file with `git checkout`: copy it to the scratchpad and use `cp`."
---

# Git hygiene

Read before staging, committing, restoring a file, or editing a structured data file. Each rule
cost silent damage once.

**Before you stage or commit, run `~/.claude/skills/git-hygiene/git_context.sh -C <repo>` once.** It
prints the status, the commits since `origin/main` and the staged, unstaged and committed diff
stats in one call. `--diff` adds the full diffs. Do not run `git status`, `git log` and
`git diff` as separate calls.

**Resolve a conflict in one call and commit it in the next.** The conflict-marker hook reads the
files before the call runs, so a resolve chained with `git commit` is denied (3 sessions).

**Never round-trip a structured data file to change one field.** `JSON.parse` → edit →
`JSON.stringify` reformats the whole file: a one-word change to one entry produced a 154-line
diff. Edit it as text with an anchored string replacement, then confirm `git diff --stat` says
one line before moving on.

**Stage explicit paths, never `git add -A <dir>`.** A checkout can hold another session's
uncommitted work — mine held 14 frontend files all day — and `-A` sweeps them into your commit.

**Never restore a deliberately mutated file with git.** Mutation-testing a gate means editing
a file that also holds uncommitted work; `git checkout -- <path>` brought back the *committed*
version and silently dropped an hour of post-review fixes. Copy the file to the scratchpad
first and restore with `cp`.

**When you do restore with git, `git checkout <path>` restores from the index, not from HEAD.** `git apply --3way` *stages*
what it applies, so a later `git checkout <path>` "reset" silently returns the patched file and
the next commit carries changes its message does not claim. Use `git checkout HEAD -- <path>`,
or `git reset --hard <ref>` when the whole tree should go back. Check `git show --stat` against
the message before pushing.

**Run a shell loop or a glob chain through `bash -c '…'`.** The Bash tool runs zsh. zsh does not
split an unquoted `$var` into words, and an unmatched glob aborts the whole command. A loop over
branches in a rebase and a `grep` chain both failed this way (3 wasted calls in 2 sessions).

**Three more shell traps, each seen in three or more sessions.** zsh expands a word that starts
with `=` (`echo =====` fails with "not found"): print a separator with `printf '%s\n' '-----'`.
macOS has no `timeout`: use the tool's own timeout flag or `perl -e 'alarm shift; exec @ARGV' 60 <cmd>`.
`git cherry-pick` has no `-q`: check a flag with `-h` before you put it in a chain.

**Never gate a commit on a piped test.** In `pytest … | tail -1 && git commit`, the `&&` reads the
exit code of `tail`, so a red test commits (2026-12-01). Run the test, read its result,
then commit in the next call; or start the chain with `set -o pipefail;`.
