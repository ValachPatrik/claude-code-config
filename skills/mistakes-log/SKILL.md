---
name: mistakes-log
description: "Use when a task corrects something: a bug fix, a review finding, a 'this is wrong', the user correcting a claim, including a correction to your own earlier claim. Add a log entry when the fix lands, in the same turn, without asking. Never record a teammate's name."
---

# Mistakes log

Use this skill when a task corrects something. The log finds defect
classes that repeat across sessions, repos and authors. A class that repeats
becomes a rule; an entry that does not repeat leaves the log.

## When to add an entry

Add an entry for every task whose purpose is to correct something: a bug fix, a
review finding, a "this is wrong", a correction to a claim of yours. The user does
not label it as a defect. Decide this from what the task asks for.

Add the entry when the fix lands, in the same turn, without asking. Never offer it as a
question or leave it as an open point — write it, and say so in one line.

## How to fill an entry

1. **Class.** Pick one from the class list. If no class fits, add a new class to the
   list yourself and tell the user its name in one line.
2. **Origin.** Run `git blame` on the lines that the fix changed or deleted, at
   the parent of the fix commit. Read the introducing commit's author and its
   `Co-Authored-By: Claude` trailer. Record `claude`, `team` or `unknown`. Never
   record a teammate's name.
3. **Proof.** Give a command that fails at the parent of the fix and passes at the
   fix. If no command can show it, write the exact steps and the observed result.
4. **Rule.** Record `none`, `"<rule>" did not fire`, or `"<rule>" ignored`. These
   three values need different repairs:
   - `none`: a rule is missing.
   - `did not fire`: the trigger is wrong or the note did not load. Fix the
     trigger, not the rule.
   - `ignored`: the rule is too long or too weak. Make it shorter, or make it a hook.

Use SHAs, never branch names. For a squash merge, record the PR number and the
merge SHA.

## Promotion

- **Second entry in a class:** before anything else, dispatch a subagent to prove
  or disprove each entry in that class. It runs each proof at the introducing
  commit and at the fix commit, and gives one verdict per entry: `confirmed`,
  `disproved` (not a defect, or intended behaviour) or `misclassified` (real, but a
  different class). Remove disproved entries. Move misclassified entries. Only
  confirmed entries count.
- **Two confirmed entries:** add a rule in the same turn without asking. Tell the user in one
  line what rule you added and where.
- **Where the rule goes:** only the user-scoped config in `~/.claude` — the global
  `CLAUDE.md`, a user skill (for example an item in the `review-checklist` skill), or a hook,
  by the "When adding a rule" policy there. Never add or propose a rule for a repo (its
  `CLAUDE.md`, a lint rule, a CI check), whatever the origin of the entries.
- After the rule lands, remove the class's entries and add one line
  under "Folded" in `classes.md` that points to the rule.
- Before an Edit of a Folded line, Read its line range (`offset`, `limit`). A grep hit is not a
  Read, and the Edit fails without one.

## Size

Keep 30 entries at most. Remove an entry that has no repeat in its class after 90
days.

## Classes and Folded

The class table and the "Folded" list are in `~/.claude/skills/mistakes-log/classes.md`.
Do not read that file in full. Find the one class you need with this command:

```
grep -n '`<class>`' ~/.claude/skills/mistakes-log/classes.md
```

To add a new class or a Folded line, append it to the matching section of `classes.md`.

## Entry format

```
### 2026-10-12 · example-repo · missing-counterpart
- Finding: a new API field had no client type; the type check failed on deploy.
- Fix: PR #123, merge 4f3e2a1 — src/client/types.ts
- Introduced: a1b2c3d · origin: team
- Proof: `git checkout 4f3e2a1^ && npm run build` fails with "no type for new_field"; passes at 4f3e2a1.
- Rule: none
```

## Adding an entry

1. Append the new entry to the end of `~/.claude/skills/mistakes-log/entries.md`.
2. Use the heading format `### <date> · <repo> · <class>`.
3. To check for a repeat, run `grep -n '· <class>$' ~/.claude/skills/mistakes-log/entries.md`.
4. Read whole entries only when the class repeats.
5. Do not read `entries.md` in full to add one entry.
