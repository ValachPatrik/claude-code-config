---
name: review-feedback
description: "Use when you read, quote or act on PR review comments, and when a reviewer redirects the mechanism. Read each comment to its end; fetch the full body. Say what the redirect drops from the original ask and get it confirmed before you build."
---

# When a review redirects the mechanism

Read when a reviewer asks for the work to be built differently, and before reporting what any
reviewer asked for.

A reviewer saying "build it a different way" is answering *how*, not *whether*. The original
requirement can die in the handover: the requirement that both views show at once
vanished when a review replaced one view with a computed value, and came back only because the
user re-quoted it — after the work had been rebuilt twice.

- **Say what the redirect drops.** Before building the new mechanism, name which parts of the
  original ask it does and does not cover, and get that confirmed.
- **Two mechanisms can both be right.** A value to compute with and a display to look at
  answer different needs; "X instead of Y" is often "X was missing", not "Y was wrong".
- **Read the reviewer's comment to its end before reporting what they asked for.** A quote of a
  review stopped at 900 characters and cut off its last sentence — an "either reject the input with an error, **or** accept it and tell the user what was
  covered" —
  so the report then said the work might go against the reviewer. The reviewer had offered both options and the work took
  the second. Fetch the full body, not the truncated one, before characterising a review.
