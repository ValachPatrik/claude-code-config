# Browser and UI

Evidence for the `verifying-work` skill.

## Ground truth beats tracing an async library's source

Diagnosing "an uploaded image looks blurry in the preview" in a UI library
by reading the library's source produced three plausible, wrong conclusions in a row: first
that the library's documented resize handling covers it, then that an async
loading wrapper races it in a way that still resolves correctly, then genuine
uncertainty after re-tracing the same code a second time. Only patching
`CanvasRenderingContext2D.prototype.drawImage` in the live page and reading what the
renderer actually called it with — `drawImage(img, 0,0, 640,480, dx,dy, 1280,960)`,
a 640px source stretched into a 1280px destination — settled it in one shot: the server
had silently returned a thumbnail and the library's resize handling never reached
the renderer on this loading path.

- **When a rendering-position bug survives careful source-reading, instrument the
  actual draw call before writing more theory.** A prototype patch on the relevant
  draw/paint method (`drawImage`, `fillRect`, a WebGL `texImage2D`, …) gives the real
  source and destination sizes directly — no reasoning about async ordering required,
  and it settles in one round trip what source-tracing took several wrong turns to
  reach.
- **A raw-data comparison that skips the exact reported input proves nothing.**
  Fetching the service's image directly at two sizes for an *assumed* file
  showed consistent output and briefly closed the investigation; the bug was real and
  only showed up once the actual reported values were used.
- **When a user says a symptom persists after settling and a transient-artifact theory
  seemed to explain it, believe the pushback and re-test rather than defend the
  theory.** Two rounds of "no, both are after settling" were both correct — the
  settled-state comparisons they prompted are what surfaced the real, persistent
  distortion.

## A measurement taken through a background tab reads zero

Verifying a rendering fix by driving two views and counting image requests, the
panel carrying the fix reported **"0 requests ok, 0 failed"** and I was one sentence
from reporting that as the errors being gone. It had never rendered: Chrome
throttles `requestAnimationFrame` and timers hard in an unfocused tab, and
the library only requests images while painting. The panel had not even
followed the other one — still on the first image while its twin was ten
images further.

- **Force the work synchronously** rather than relying on the frame loop —
  a synchronous render call after every view change. Nothing was wrong with the fix or
  the harness; only with what the harness had been given a chance to do.
- **"0 of everything" is a question, not a result.** Zero requests *and* zero
  failures *and* zero successes means "did this run?", and the arithmetic is the
  check: 6 requests for a view of that size was plausible, 128 was not, and
  the implausible one came from a run that had been interrupted.
- **Keep a driving script well inside the automation's own timeout.** A single
  20-step sweep exceeded the 45 s CDP `Runtime.evaluate` limit, which returned
  an error while the page kept walking — leaving it half-swept and producing a
  number that looked like data. Split it.
- The same throttling silently stretches any timed loop: a 16 s sweep took
  minutes because the tab was behind. Slowness is the tell that it is not
  actually running.

## A green suite says nothing about what the UI renders

Class and prop assertions see the props a component was handed, never the pixels.
Three defects shipped through a fully green suite in one session and every one was
found by looking at the running app.

- **A registration that reads shared state races whatever fills it.** A list item
  took its name from a source record in the store, but the record loads over the
  network, so on a fresh page the item registered before it arrived and fell back
  to a default label — and `register` returns early on a known id,
  so the name never caught up. The unit test seeded the store first and passed. The
  tell was on screen: a sidebar chip, which recomputes each render, showed the real
  name while the tree showed the fallback — the same item under two names. Write the
  test in the real order: render, *then* let the dependency arrive.
- **An inherited style is not inherited if a plugin overrides it.**
  `@tailwindcss/forms` is registered globally in one project, so every `<input>` gets
  `font-size: 1rem` and its own padding, border and focus ring. A rename field meant
  to occupy a 12px label's space rendered at 16px through two rounds of "fixes" that
  set padding and borders and never restated the size. No assertion could see it.
- **A string that was never a key is invisible to a parity test.** The locale test
  compared the key sets of three locales and passed while two labels
  sat in the JSX as literals. Switching the UI to another locale found both in seconds.

**How to apply.** For any visible change, open the running app. Then measure instead
of eyeballing: `getComputedStyle` for type and spacing, `getBoundingClientRect` for
boxes, and compare the changed element against its unchanged neighbours — "the field
is 12px/16px like the label, and the row is 32px whether the field is open or closed"
is a verification; "looks right" is not. Note that running JS in the page steals
focus, so a focus-dependent state (an open inline editor) closes before it can be
measured — probe a clone with the same classes in the same container instead.

## A new overlay, wrapper or interaction has readers you did not write

When you add or rewrap an overlay, a wrapper element or an interaction, list every consumer
that reads that structure and check each one: CSS selectors that assume direct children,
hover and click hooks that take any element under the pointer. Two confirmed cases:

- A card redesign wrapped markdown in new divs. `.markdown-div > *:nth-child(n+2)`
  needs direct children, so paragraphs lost their spacing.
- A drag-and-drop list added a drag handle. The hover highlight hook
  cloned the handle element and froze it as a ghost during a move.

## Click every control before you show it

- In a 30-day prompt review (2026-11-15), about 28 user turns reported a defect that one click
  would show: a button that did nothing, a broken paste, a layout shift. Artifacts had no UI check.
- A click check must not cause harm: a send, delete, submit or publish button gets its handler
  read, or a stub, never a real click.
