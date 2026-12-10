"""Gate files of each hookserver route, one group per matcher group of settings.json, in gate order."""
GROUPS = {
    "pre": {
        "skill": ["skill-gate.py"],
        # Both settings "Bash" groups in one, so any deny stops the queue gate; heavy_job_gate comes last.
        "bash": ["env_read_guard.py", "prod_db_guard.py", "root_checkout_guard.py", "force_push_allow.py",
                 "conflict_marker_gate.py", "ci_poll_gate.py", "push_deps_gate.py",
                 "heavy_job_gate.py", "grep_sed_gate.py", "zsh_modifier_gate.py"],
        "bash-monitor": ["no_verify_gate.py"],
        "ask": ["ask_question_reminder.py", "stop_ask_gate.py"],
        "agent": ["agent_model_gate.py"],
        "linear": ["linear_assignee_gate.py"],
        "env": ["env_read_guard.py"],
    },
    "post": {
        "all": ["context_handover_hint.py"],
        "skill-read": ["skill-gate.py"],
    },
    "prompt": ["skill-gate.py", "context_handover_hint.py", "long_message_hint.py"],
}
