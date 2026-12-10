# Ethos

This page explains the ideas behind the rules in `CLAUDE.md`, the skills and the hooks. Most ideas
come from a real failure that looked like success.

## Rules have a reason

Most rules in `CLAUDE.md` and the skills come from one real failure. Examples: a green test that
never ran the code, a secret in a process listing, and an edit in the shared root checkout. A rule
without a reason is a guess. The agent follows a rule better when it knows the failure behind it.

## A rule loads at the moment it is needed

A rule for every task goes in `CLAUDE.md`. A rule for one kind of task goes in a skill. The skill
description names the moment of use, not the topic. A rule that loads too late does not help, and
a rule that always loads costs attention on every task.

## Hooks enforce what text cannot

The agent can forget or skip a written rule. The agent cannot forget a hook: it runs on every matching call. Some hooks block once and then let a deliberate retry pass. `skill-gate.py` holds a tool
call until its skill is loaded. Other hooks block foreground CI polling, printing `.env` values,
commits with conflict markers, and turns that end with "Shall I…?" for a routine step.

## Check before you claim

A claim in durable text must come from a real check: the code, the data or a real run. Memory, a
grep hit or another agent's report is not a check. A guess stays labelled "Not checked:". A
replica of the logic is only a hypothesis until real data confirms it.

## A check that cannot fail is not a check

One test went green while it examined nothing. Its input was also its expected output, so no fault
could change the result. Feed each check the fault it must catch. Revert the fix and watch the
test fail. See `skills/verifying-work/tests-and-checks.md`.

## Short messages, full verification

The agent reports in at most 15 lines, and the first line answers the question. It still runs the
whole check before it says "done". A short message is only useful when the work behind it is
complete.

## Act on mechanics, ask on decisions

The agent closes every gap inside the agreed task without asking. It asks only about a design
decision, a production write, a delete, a push to a shared branch or a message sent for the
user. This keeps the user's attention for choices that need a person.

## Simplified Technical English

The agent writes all prose in ASD-STE100: active voice, short sentences, one word for one
meaning. Plain text is easy to review, and an agent that reads the text later cannot misread it.
