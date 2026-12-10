---
name: delegation
description: "Use before you background a task or fork an agent whose steps wait on something slow: polling CI or a deploy, `sleep` or retry loops, a server that must come up. Usually do the work in the main session. Never use for ordinary subagent dispatch. If you must background it, put the whole wait loop in one script."
---

# Do not fork paced, multi-step interactive work

Read before you fork or background a task whose steps must happen one at a time with waits
between them (rate-limit cooldowns, "wait 45s between sends").

The turn of a forked or background agent ends each time it calls `Monitor` or `ScheduleWakeup` to
wait. The notification that comes back is a status ping, not a resume. The agent continues only
when the parent sends it another message. A task with N externally paced steps then costs N
parent nudges. Each nudge makes the fork read its whole transcript again, so the cost grows with
every step, not only with the runtime. In one session, nudging a fork through 9 sequential,
rate-limited browser actions ran the tool-use count past 800 and the bill past $150 before the
task was half done.

- **Do the paced work in the main session**, not in a delegate. The main session's own wakeups
  continue it without a round trip.
- **If you must background it**, put the whole wait loop in *one* shell call in the fork: a script
  that sleeps between the steps and returns only when all of them are done. Never use one
  `Monitor` wait per step. That forces the nudge cycle.
- **Two or three resumes for a task that should be short mean: stop and restructure.** Do not keep
  nudging. Bring the task back to the main session or fix the backgrounding approach.
- Check the session cost after the first two nudges of a new pattern, not after eight.
