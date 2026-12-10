---
name: browser-driving
description: "Use before any browser task: `navigate`, clicking or typing into a page, screenshots for a PR, counting what a canvas drew, serving a branch beside another session's server, sharing an Artifact in Chrome. Never stop a port that another session holds. Wait 10 s before a screenshot, in the same `browser_batch`."
---

# Driving a browser

Read before any browser task: checking a change in a running app, screenshotting for a PR,
uploading to GitHub. Each point below cost a detour once.

**When the extension disconnects or refuses** (10 sessions): call `tabs_context_mcp` again, and
retry the step once. If it fails again, tell the user at once and use a text fallback. Never give
a background agent a task that needs the browser.

**The tab group can change between turns** (3 sessions): after a user turn or a long wait, call
`tabs_context_mcp` first and use the tab id it gives. A fresh dev-server route answers after about
90 s: `curl --max-time 180` it before `navigate`, or the tab stays on `chrome://newtab`.

## Seeing an undeployed change

- **A saved item replays in whatever frontend serves it.** A record was made by my branch's backend, but
  the deployed frontend at `https://<host>/?id=…` renders it and ignores anything the branch
  added. To see it, serve the branch's frontend locally and open the same id there.
- **A port that another session holds is not yours.** Check with `lsof -nP -iTCP:<port> -sTCP:LISTEN -t`
  and `lsof -a -p <pid> -d cwd -Fn`; never stop it. Serve on the next free port instead. If the sign-in provider
  only calls back to one port, check whether the session cookie is scoped to the host and
  not the port: then a sign-in on the first port carries over to the second.
- **Stop your servers in the call right after the last screenshot**, before any other step (a
  quote, a description, a base check). Copy the images first. A server that waits for unrelated
  work holds a heavy-queue lease and blocks other sessions (user, 2026-12-01).
- **Use the lightest way that shows the real change; a full build is the last choice** (conserve
  compute). Order: (1) a server already running at a commit with the change;
  (2) the dev server on its own port in the worktree, started with `nohup`, PID recorded, stopped right after
  the screenshots (it compiles only the routes you open); (3) a production build and its start command only when
  the change needs build-only behaviour (behaviour that exists only in a production build)
  or the dev server fails. Name the way you used in the PR.
- **The full-build recipe**, from `<worktree>/<app-dir>`: copy the env file your build needs in (gitignored),
  the production build, then
  `<env var for the base URL>=<url> nohup <start command> --port <port> > <scratch>/serve.log 2>&1 &`
  and record `$!`. Replaying a saved item only reads from the backend, so any backend already
  running for that app will do. Afterwards kill by PID, confirm the port is free, and delete
  the copied env file and any generated `.env.local`.
- **Take screenshots of a dev server with a headless browser and a saved storage state, not
  Chrome.** On `127.0.0.1`, the dev server can block its hot-reload socket and the page never finishes loading. On
  `localhost`, Chrome can hold a stale session cookie (2026-12-03).

## Reading the page

- **`javascript_tool` cuts long output.** Return a count and a short JSON (`slice(0, 50)`), or
  read the rest in a second call. A long list of links was lost this way (3 sessions).
- **Check with `find`, `read_page`, `get_page_text` or `javascript_tool`, not with a
  screenshot.** A screenshot stays in the context, and every later turn reads it again: browser
  screenshots cost about hundreds of millions of tokens in a month. Take one only when the check
  is visual (a chart, a layout, a colour) or the screenshot is PR evidence. Before many visual
  checks, make the window smaller with `resize_window`.
- **Before a screenshot of a remote IDE, close every editor tab that holds a secret**, and zoom
  only on the terminal. A screenshot of a remote IDE can show a secret from an open file.
- **Send each sequence you can predict in one `browser_batch` call**: navigate, `wait`, screenshot;
  or click, type, Return. Each separate Chrome call costs a turn of about 10 s. In 3 weeks,
  sessions sent thousands of `wait` calls alone. Coordinates in a batch refer to the last screenshot
  before the batch.
- **Wait ~10 s after `navigate` before a screenshot**, and look at it: images arrive after
  the rest of the page, and a half-drawn page means retake, not a finding.
- **Reload once before the first check of a fresh dev server.** The first load can run an old
  cached bundle, so a fixed UI looks unfixed (seen once).
- **A canvas hides how often an image was drawn.** Count the fetches instead:
  `performance.getEntriesByType('resource').filter(e => e.name.includes('<resource id>'))
  .map(e => new URL(e.name).pathname + ' @' + Math.round(e.startTime))`. Map to the pathname:
  the extension blanks full URLs as "Cookie/query string data". Several fetches with the same
  start time mean several components raced to draw it.
- **To time a long response (a stream that must outlive a proxy limit), hook `window.fetch`**
  before the click: keep each `event-stream` or `ndjson` response, read `res.clone().body` to its
  end, and record start, end, bytes and error. Resource timing stops recording at 250 entries, so
  on a busy page the long request never shows (2026-12-01, a 5-minute turn lost).
- **`find` cannot see hidden elements** such as GitHub's file inputs. List them with
  `document.querySelectorAll` from `javascript_tool` first. To get a ref for one, give it an
  `aria-label` and unhide it from JS, then `find` that label.
- **Arm a page hook at the click, not before it.** A one-shot `fetch` patch meant for the share
  action was used up by a background refetch in between, so the share really ran and the
  screenshot showed the wrong case. Arm it in the same batch as the click, match on the request
  payload (e.g. the record id in the body), and read back which call it caught before trusting
  the screenshot.

## Screenshots into a PR

A PR that shows nothing on screen says so in one line. A message, toast or disabled state on a
failure path is on screen: force the failure in the branch build (a fetch override in
`javascript_tool`) and screenshot it. A PR once claimed "nothing new" for a 403 message.

A before and after pair shows the same state. Take the after screenshot from the before item's
id, opened in the branch build, so both show the same data. Ask a new question only when the
bug needs a live turn (a live agent turn once loaded other data, so the pair proved nothing).

1. Take each one with `save_to_disk: true`, then copy it into the scratchpad under a name that
   says what it shows (`1-settings-panel.jpg`); the upload tool only reads session folders.
2. On the PR page, unhide `input#fc-new_comment_field` (the new-comment box's file input) as
   above and `file_upload` every image in one call. Since 2026-11-10 GitHub's comment box (a
   textarea with aria-label "Markdown value") often has no file input until its attach button
   opens a native picker, which must not be clicked. Then, in one `javascript_tool` call, patch
   `HTMLInputElement.prototype.click` so a `type=file` input gets an `aria-label` and stays in
   the page instead of opening the picker, click the "Paste, drop, or click to add files" button
   from JS, and restore the patch. `find` that label and `file_upload` the original files
   (this worked in November 2026).
   Upload in batches of at most 3 files and 2 MB (convert PNG to JPEG with `sips` first). Re-arm a
   fresh file input for each batch: a second upload into the same input adds nothing, and a
   multi-MB batch drops the extension (2026-12-01).
3. Wait a few seconds, then read the comment textarea's value: GitHub has put one
   `<img … src="https://github.com/user-attachments/assets/…" />` tag per file there.
4. Clear that draft with the native `HTMLTextAreaElement` value setter plus a bubbling `input`
   event, so nothing gets posted. Stop the file server by its PID.
5. Put the tags into the description file with a caption each, and apply it with
   `gh pr edit <n> --body-file <file>`. No typing into GitHub at all.

## Typing into a web page is a last resort

A `type` action goes wherever focus happens to be, and on a site with single-key shortcuts that
is the page: one paragraph aimed at a GitHub PR description — where the textarea had silently
lost focus — opened six "Create codespace" tabs and a `vscode.dev` OAuth prompt. Set the value
instead, with the native `HTMLTextAreaElement` `value` setter plus a bubbling `input` event so
the UI framework picks it up, and read `document.activeElement` back before trusting any keystroke.

- **A scripted click is as blind as a scripted keystroke.** Choosing a control by text or index
  out of `querySelectorAll` hit *Remove* instead of *Rename* and deleted a saved item mid-
  measurement. Read what you can from the DOM instead; when a real pointer event is unavoidable,
  aim at the element's own `getBoundingClientRect` scaled to the screenshot's coordinate frame —
  `hover` by element ref targets the centre, which misses a target narrowed on purpose to force
  a clip.
- **Never approve a sign-in, OAuth or permission prompt that your own stray input opened.** Say
  what appeared and leave it to the user.

## Sharing an Artifact

- **"Notify people" turns on by itself after you pick Editor.** Clear it after the access choice,
  not before. `find` reported the box as on while it was clear, so check its state in a zoomed
  screenshot right before you click Share, and say in the report which state you saw.
