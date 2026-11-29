---
name: reading-pdfs
description: "Use before you Read a PDF (slides, a manual, a paper, a report), and before a brief tells a subagent to read one. Extract the text with `pdftotext` first. Read a page as an image only for a figure, formula or table that the text does not carry."
---

# Reading PDFs

A `Read` of a PDF adds about 21.5k tokens on average, and every later turn reads them again
(a measured sum of 0.28 B tokens over 1,061 subagent reads in 30 days). The text of the same
pages is much smaller: 700–3,500 characters per page in a sample of 10 PDFs, about 200–900
tokens.

1. Extract the text to the scratchpad, then read or grep the text file:
   `pdftotext -layout -f <first> -l <last> "<file>" "<scratchpad>/<name>.txt"`.
   Put the path in quotes: many file names have spaces.
2. Read a page with `Read` and `pages` only when one of these is true:
   - the text of that page has less than about 200 characters (a scan or a figure-only slide);
   - the task needs a figure, a diagram, a formula layout or a table that the text loses.
   Read only those pages, not the whole range.
3. If `pdftotext` gives no text for the whole file, the PDF is a scan. Read its pages as images,
   a few pages at a time.
4. A brief that sends a subagent to PDFs includes steps 1–3.
