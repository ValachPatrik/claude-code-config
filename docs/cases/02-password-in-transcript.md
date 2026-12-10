# Case 2: A password in the transcript

## Failure

A session printed the command line of every running process to look for a leftover job. One command line held a full connection URL with an administrator password.

A redaction step existed, but it matched the wrong URL scheme and changed nothing. The password reached the transcript. The owner had to rotate it.

## Why it looked like success

- The step that should hide the secret ran without an error.
- Its output looked like normal, redacted output, so nobody read it with care.
- A secret printed once stays in the scrollback. Later tool output cannot remove it.

## Rule

- Never print a secret value.
- Pass a secret to a child process through its environment, never as an argument. Every process listing shows the arguments.
- If a secret leaks, say so in the same turn, so that the owner can rotate it.

The rule text is in [CLAUDE.md](../../CLAUDE.md), section "Secrets never reach the transcript".

## Enforced by

- [`hooks/env_read_guard.py`](../../hooks/env_read_guard.py), a PreToolUse hook. It denies Bash, Monitor, Read and Grep calls that would print the content of an env file or a secret variable. The deny message points to the safe helper below.
- [`hooks/env_hosts.py`](../../hooks/env_hosts.py), a command-line helper, not a hook. It prints only the scheme, host, port and path of each URL value in an env file. A value that does not parse prints as `<not a URL>`.

## Proven by

Tests in [`hooks/test_env_read_guard.py`](../../hooks/test_env_read_guard.py):

- `test_denied`
- `test_allowed`
- `test_read_env_file_denied`
- `test_grep_content_on_env_file_denied`
- `test_grep_names_only_on_env_file_passes`
- `test_crash_in_check_denies`
- `test_bare_env_adversary_cases`

Tests in [`hooks/test_env_hosts.py`](../../hooks/test_env_hosts.py):

- `test_quoted_url_shows_host_and_never_the_password`
- `test_unparsable_value_prints_nothing_of_it`
- `test_query_string_is_dropped`

```python
    def test_quoted_url_shows_host_and_never_the_password(self):
        out = self.run_on(f"DB_URL='db+driver://admin:{SECRET}@db.example.com:4406/app_users'\n")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("DB_URL db+driver db.example.com 4406 /app_users", out.stdout)
        self.assertNotIn(SECRET, out.stdout + out.stderr)
        self.assertNotIn("admin", out.stdout + out.stderr)
```

## Limits

- The original leak came through a process listing. The hook does not cover it. `env_read_guard.py` has no check for `ps` or similar commands.
- That part of the rule stays text in `CLAUDE.md`. Nothing enforces it.
- The hook covers the sibling path: reading env files and printing secret variables. This is the more common path, but it is not the path of the original leak.
- `env_hosts.py` is a safe way to look at an env file. It does not stop anybody from using another tool.
- The hook works on the text of the command. A secret that a script reads and prints later is outside its view.
