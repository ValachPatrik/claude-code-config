---
name: telling-slides-as-a-story
description: Use before drafting, outlining or revising any slide deck or talk slides (project presentations, stage decks, demos, reviews), and when a deck reads as a walk through the system's parts or a listener with no context cannot tell what the work was about.
---

# Telling slides as a story

## Overview

A deck tells the story of the work for a listener who arrives with no context. It does not walk through the parts of the system. The listener must know after the first slide what the task was, and after the last slide what was hard, what worked and what broke.

## Before you draft

1. Read the rules for the deck: slide count, time, who sees it, how it is graded.
2. Interview the user. Ask what the listener must remember (one thing), and if the deck is for a talk or is read alone. Ask about anything they found unclear in an earlier version.
3. Collect real material: a real run, transcript or screenshot, and the measured numbers. Check every claim against the code, a log or a real run.

## Finding the story

Every deck follows the story of its own work. There is no fixed arc. Two parts are fixed:

- The first slide tells the listener what the work set out to do, with one concrete example.
- The order follows what happened or what the listener needs to understand next, not the parts of the system.

Questions that find the story:

- What was asked, and what does a good result look like?
- What was hard or surprising? What failed first, and what changed our mind?
- What is the one thing the listener must remember? Where does a real example show it best?
- What happened when the work met reality: real users, real data, a live test?
- Where does it stand now, and what is still weak?

Not every deck needs every question. Give the slides to the beats that carry the one thing to remember.

Example, a 4-slide project-stage deck for a todo app: 1 the task with one example from the brief, 2 the hard part and the idea that solved it, 3 one real run with notes, 4 what broke in live tests (problem → change) with results in one line.

## Rules for every slide

- The title names the story beat as a fact ("Sorting tasks by what is due soon"). No punchline titles.
- Each bullet and paragraph ends on the fact. No closing clause that restates or sells the point ("so every task is real", "like a personal assistant would").
- No internal names or codes: module, class, field and file names, ids such as a database key like `T42`, and team words like "record", "slot" or "guard". Say what the thing is ("the due-date field"). Show a code only when the slide is about that code, and explain it there.
- No causal "so" or "because" that no measurement shows.
- Examples come from the real work, never invented.
- Render every slide and look at it before you show it. Fix overflow and empty halves.

## Common mistakes

| Mistake | Fix |
|---|---|
| Slides follow the pipeline (Read → Store → Ask → Answer) | Follow the story of the work; the pipeline is at most one diagram inside a slide |
| Slide 1 starts with how the system works | Slide 1 states the task and one example |
| A results slide full of metrics, when results are not the point | Results get the space the story gives them; often one line |
| A "lessons" bullet with no example | Each lesson is a real problem and the change it caused |
| The same problem appears on two slides | Each problem goes on the one slide where it moves the story |
