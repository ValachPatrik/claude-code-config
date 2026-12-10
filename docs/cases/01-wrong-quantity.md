# Case 1: The gate that measured the wrong quantity

## Failure

A gate had to hold heavy jobs (test runs, builds) when memory was low. The first version read the "free memory" percentage of the operating system.

A test allocation of 2 GB moved that reading by one point. The gate looked correct, but it did not fire when it should have.

## Why it looked like success

- The gate ran, parsed a real number, and compared it with a limit.
- The unit tests fed it a number and got the expected answer.
- The number was real, but it was not the quantity the rule named. The percentage counts inactive and compressible pages as free.

## Rule

A gate measures the quantity its rule names, not a stand-in for it. Quote the words of the rule. Name the code value that equals them. Test one real reading where the stand-in and the quantity differ.

The rule text is in [skills/verifying-work/SKILL.md](../../skills/verifying-work/SKILL.md), group "Measurements", line "A gate measures the quantity its rule names, not a stand-in". The memory definition is in [skills/heavy-processes/SKILL.md](../../skills/heavy-processes/SKILL.md): available memory is the total memory minus the "Used" figure of Activity Monitor.

## Enforced by

[`hooks/heavy_job_gate.py`](../../hooks/heavy_job_gate.py), a PreToolUse hook for Bash.

- It finds heavy commands (test runners, type checkers, builds, servers).
- `available_mb()` computes the total memory minus the used memory from `vm_stat`.
- The main path queues a heavy command until memory is available.
- The older deny rules still apply to a background command and when the queue fails. They deny a heavy command when less than 2 GB is available or when two heavy jobs already run.
- Both paths read memory through `available_mb()`.
- It reads no "free percentage" at all.

## Proven by

Tests in [`hooks/test_heavy_job_gate.py`](../../hooks/test_heavy_job_gate.py):

- `test_available_memory_is_total_minus_activity_monitor_used_from_vm_stat`
- `test_memory_exactly_at_threshold_passes_and_below_denies`
- `test_heavy_commands_are_denied_when_memory_is_low`
- `test_one_running_job_passes_two_deny`
- `test_wrapper_parents_do_not_double_count`
- `test_fail_open_when_vm_stat_fails`

The first test feeds a fake `vm_stat` file and checks the exact available figure in the deny message. The second one checks the limit on both sides:

```python
    def test_available_memory_is_total_minus_activity_monitor_used_from_vm_stat(self):
        out = run("unitrun", ps=[NODE_IDLE], legacy=True, outside_mb=15000)
        reason = json.loads(out.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("only 1.4 GB of memory is available (the minimum is 2 GB)", reason)
        self.assertEqual(run("unitrun", ps=[NODE_IDLE], legacy=True, outside_mb=14336).stdout, "")
```

## Limits

- The memory reading needs macOS `vm_stat`. On another system the reading is missing, and the gate does not work as described.
- When `vm_stat` cannot be read, the older deny rules let the command pass. `test_fail_open_when_vm_stat_fails` shows this. Do not read it as a fail-closed test.
- The memory "available" figure is still an estimate. It is the quantity the rule names, but a job can use more than its expected peak.
- The gate cannot see work that does not go through it, such as a virtual machine or parallel agents. The skill asks for a manual check in that case.
