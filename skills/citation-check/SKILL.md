---
name: citation-check
description: "Use before a scientific citation goes into any text, bib file or page (proposal, paper, essay, report), and before a document with citations is handed in or shared. Open every source in Chrome and check that it exists, that its metadata is correct, and that it says what the text claims. Never cite from memory."
---

# Citation check

A citation written from memory can name a real paper and still be wrong about what the paper says.
In one report, a paper on image classifiers was cited for "real-time speed".
The paper measures only accuracy. Three other papers were cited for "a single robustness
score", and none of them defines one. All the links opened, so a link check alone did not find these errors.

## When

- Before you add or change a citation in any text, `.bib` file or Artifact.
- Before a document with citations is handed in, shared or published. Check every citation in it,
  not only the new ones.
- When the user asks for a check of sources.

## What to check for each source

1. **It opens.** Open the source in Chrome (claude-in-chrome; load the `browser-driving` skill first).
   Use the DOI, arXiv, ACL Anthology, OpenReview, the publisher page or dblp. An arXiv id must lead to the
   paper with the cited title and authors.
2. **Metadata.** Check the authors, the full title (not a short name), the venue,
   the volume, the issue, the pages, the year and the DOI or arXiv id.
3. **The claim.** Find the passage that supports the claim in the text. Read the method or
   evaluation section, not only the abstract. Record the section or page and a quote of less than
   15 words. Do not accept a claim only because the title fits it.
4. **Verdict.** Give one verdict: supported, partly supported or not supported. When the source
   does not support the claim, correct the text. Do not delete the citation without a reason. When a
   later work is the real source, cite that work and open it too.

## How

- For more than about eight sources, split them into groups and give each group to its own
  subagent (sonnet), in parallel. Give each subagent a claims file with each source, its metadata
  as cited, and the exact claim. Each subagent uses only its own Chrome tabs and closes them at the end.
- Use `get_page_text` to read a page. When Chrome shows a PDF with no text layer, download that
  same open-access file and run `pdftotext` on it.
- **No source stays unchecked.** An abstract, a dblp record or a secondary summary is not a check.
  Each source must be checked in its full text (or the full standard), at the passage the text cites.
- When a paywall, a bot check or a terms-of-use step blocks you, open the page in Chrome and ask
  the user to log in or click through. The user may have access through an institution or a subscription. Do
  not sign in, solve a bot check, accept terms or download an unofficial copy yourself.
- Do not call the work done while a source is unchecked. If the user cannot get access, the
  citation leaves the text, or the user decides in chat to keep it unchecked.
- Write the result per source as a table in the scratchpad.
