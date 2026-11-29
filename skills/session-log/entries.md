# Session log - entries

Purpose: one entry per substantial task on how the session flowed: what fired, what was wasted, where tokens went. The procedure is in `SKILL.md`. Keep 60 entries at most. Append new entries at the end.

## Folded

- (none yet) Format: class, cause, the fix, the date.

## Entries

### 2026-01-15 · example-repo · token-cost review of a config file
- Flow: review (6 calls) → 4 parallel conversion subagents, sonnet → adversarial check, sonnet → fixes (12 calls)
- Fired: git-hygiene (gate deny, then load)
- Friction: wasted-call - a shell glob aborted a grep chain (1 call); tool-block - the classifier denied a settings edit (3 calls)
- Token sinks: one config file read whole twice; a large file read by a subagent
- Proposal: none
