---
name: reading-blocked-pages
description: Use when WebFetch returns HTTP 403, an empty page, or a JavaScript or proof-of-work challenge on a page that a claim depends on (a publisher site, SSRN, Wiley), and before marking a fact as "reported" or "unverified" because its primary page could not be fetched.
---

# Reading pages that block the fetch tool

A 403 to WebFetch means the site blocks that client. It does not mean the page is unavailable. The user's Chrome (claude-in-chrome) usually reads it. A claim that rests on a search snippet is weaker than the page itself, so open the page before you settle for "reported".

## Steps

1. **REQUIRED:** invoke the `browser-driving` skill.
2. `navigate` to the page, wait 4 to 5 seconds.
3. Read with `get_page_text` for text pages. For tables and tabs, use `find` with a precise query, then `read_page` with the `ref_id` of the table. Tab content that is hidden does not show in `get_page_text`. Open the tab by URL parameter (for example `?tab=details`) or click it, then use `find` again.
4. Close pop-ups by their "stay" option. Decline cookie consent for non-essential cookies.
5. Record the fact with the link and the date as **V** (opened).

## Known cases

| Site | WebFetch | Chrome |
|---|---|---|
| A publisher paywall or bot-check page | 403 | Often works when you are logged in. For tables, `find` the table, then `read_page` on its ref |
| SSRN abstracts | 403 | Works when logged out for most abstracts |

## Watch for

- A page can say which edition it is for (a language path or a version number). Check that it is the edition the claim needs.
