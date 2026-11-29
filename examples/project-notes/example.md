---
root: ~/src/acme-app
---
`hooks/project_notes.py` loads this note at the start of each session whose folder is inside
`root`. Copy it to `~/.claude/project-notes/acme-app.md` and change `root`.

- Run the tests from `backend/` with `uv run pytest`.
- The staging database is read-only for agents. Ask before a write.
