# Mistakes log - entries

Purpose: one entry per task that corrected something, so that repeated defect classes become rules. The procedure is in `SKILL.md`. Keep 30 entries at most. Append new entries at the end.

## Entries

### 2026-01-15 · example-repo · missing-counterpart
- Finding: a new API field had no client type; the type check failed on deploy.
- Fix: PR #123, merge 4f3e2a1 - src/client/types.ts
- Introduced: a1b2c3d · origin: team
- Proof: `git checkout 4f3e2a1^ && npm run build` fails with "no type for new_field"; passes at 4f3e2a1.
- Rule: none
