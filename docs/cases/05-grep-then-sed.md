# Case 5: Grep, then sed on the same file

## Failure

The agent ran `grep -n` on a file to find a line. Then it ran `sed -n 'N,Mp'` on the same file to read the lines around the match.
This costs two turns where one is enough.
A scan of 3 weeks of session transcripts found 6,610 such pairs.
Each turn costs about 6 seconds, and the model reads the whole context again at each turn.

## Why it looked like success

Both commands worked. Each one returned the right output. The task moved forward.
Nothing failed, so no error showed the waste.
The cost was only visible as a total over many sessions.

## Rule

Read the lines around a match with one `grep -n -B<n> -A<n>` call, or with the Read tool and an offset.
Do not run `grep` and then `sed -n` on the same file.
The rule text is in [CLAUDE.md](../../CLAUDE.md), in the paragraph "Fewer turns".

## Enforced by

[`hooks/grep_sed_gate.py`](../../hooks/grep_sed_gate.py). It runs before a Bash call.

- It reads the last 3 tool calls from the session transcript. It collects the files that a `grep`, `egrep`, `fgrep` or `rg` call read.
- It also collects the files of a `grep` that comes earlier in the same command.
- It denies a `sed -n '<N>[,<M>]p' file` call when the file is in that set.
- The deny message names the two correct options.

## Proven by

Tests in [`hooks/test_grep_sed_gate.py`](../../hooks/test_grep_sed_gate.py):

- `test_grep_then_sed_same_file_denied`
- `test_same_command_grep_then_sed_denied`
- `test_grep_older_than_three_calls_allowed`
- `test_grep_three_calls_back_denied`
- `test_different_file_allowed`
- `test_sed_reading_a_pipe_allowed`
- `test_sed_with_output_to_a_file_allowed`
- `test_grep_pattern_is_not_a_file`

```python
def test_grep_older_than_three_calls_allowed(tmp_path):
    calls = [bash("grep -n foo a.py"), bash("ls"), bash("ls"), bash("ls")]
    assert run(tmp_path, calls, "sed -n '3,9p' a.py") == ""


def test_grep_three_calls_back_denied(tmp_path):
    calls = [bash("grep -n foo a.py"), bash("ls"), bash("ls")]
    denied(run(tmp_path, calls, "sed -n '3,9p' a.py"))
```

## Limits

- The gate looks back only 3 calls. An older `grep` does not count.
- It matches only a plain numeric range such as `3,9p`. A `sed` call with another address form passes.
- It does not stop a `sed -n` call that has no earlier `grep` on that file.
- It denies the call but does not do the better read for the agent. The agent must send a new call.
- It fails open: a bad transcript or a bad input lets the call pass.
