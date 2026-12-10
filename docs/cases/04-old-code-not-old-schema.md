# Case 4: Old code, not an old schema

## Failure

A backend started from the shared root checkout and ran stale code. Every query failed with a "missing column" error.

The session read this as "the database is behind" and offered a schema change. The database was ahead of the code, not behind it. A write to a shared database would have been wrong.

## Why it looked like success

- The error text pointed at the database, so the first diagnosis blamed the database.
- The server started and answered, so nothing showed that the code came from an old checkout.
- Every session shares the root checkout, and it stays on the base branch. It is the one place where code is old by design.

## Rule

Never work in the root checkout. Open a worktree for each task and serve from it. The root checkout stays on the base branch and is clean.

The rule text is in [CLAUDE.md](../../CLAUDE.md), section "Work in a worktree, never in the root checkout".

## Enforced by

[`hooks/root_checkout_guard.py`](../../hooks/root_checkout_guard.py), a PreToolUse hook for Bash.

- It denies a server command that would run from a root checkout.
- It follows `cd`, `nohup`, `env`, `timeout`, `sudo`, `bash -c` and similar wrappers.
- It allows a command that runs from a worktree under the root, or sets `PYTHONPATH` to a worktree.
- It is off until `ROOT_CHECKOUT_GUARD_ROOTS` is set (see Limits).

## Proven by

Tests in [`hooks/test_root_checkout_guard.py`](../../hooks/test_root_checkout_guard.py):

- `test_serve_from_root_app_is_denied`
- `test_bare_serve_is_denied`
- `test_leading_cd_into_root_is_denied`
- `test_leading_cd_into_worktree_is_allowed`
- `test_worktree_cwd_is_allowed`
- `test_pythonpath_dotdot_out_of_worktree_is_denied`
- `test_m3_root_first_in_pythonpath_is_denied`
- `test_echo_of_devserver_is_allowed`

```python
    def test_leading_cd_into_root_is_denied(self):
        self.assertTrue(self.denied(f"cd {ROOT}/app && ./scripts/serve.sh app1", TREE)[0])

    # ...
    def test_leading_cd_into_worktree_is_allowed(self):
        self.assertFalse(self.denied(f"cd {TREE}/app && ./scripts/serve.sh app1", ROOT)[0])

    # ...
    def test_worktree_cwd_is_allowed(self):
        self.assertFalse(self.denied("./scripts/serve.sh app1", TREE + "/app")[0])
```

## Limits

- The hook is off until you set `ROOT_CHECKOUT_GUARD_ROOTS` to a colon-separated list of your own root checkouts. The default is the placeholder `~/repo`.
- The hook prevents the cause (serving old code). It does not prevent the wrong diagnosis. Nothing compares the schema revision with the code revision.
- The check of that comparison stays a habit: if the database revision is newer than the latest revision in the checkout, the code is stale.
- The hook knows only the server programs in its list (`server_commands`, `server_modules`). A server with another name passes unless you add it in the hooks config.
