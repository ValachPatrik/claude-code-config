---
name: restart
description: "Use only when the user types /restart. Restarts this Claude session in the same iTerm2 or Ghostty pane and resumes it with a prompt to continue the work."
disable-model-invocation: true
argument-hint: "[force] [prompt to send after the restart]"
---

# Restart this session

A restart stops all work that runs in this session: tool calls, background agents, background
shell commands and monitors. The conversation stays.

1. List the background agents, background shell commands and monitors that run now. If some run
   and the arguments do not start with `force`, name them and ask the user whether to restart
   anyway. Do not run the script.
2. Run `~/.claude/skills/restart/restart.sh`. If the arguments give a prompt after `force`, pass
   it as one argument. Otherwise pass no argument: the script sends a default prompt to continue.
3. The script waits 2 s, stops this session with SIGTERM, and types
   `claude --resume <session id> <prompt>` into the same pane. iTerm2 finds the pane by
   `ITERM_SESSION_ID`; Ghostty (`TERM_PROGRAM=ghostty`) finds it by the tty of `CLAUDE_PID`. Reply with one line, "Restarting.",
   and make no more tool calls.
4. If the script exits 1, it prints the command to run by hand. Give the user that command and
   tell them to run `/exit` first.

To restart another session in Ghostty: read its `pid`, `sessionId` and `cwd` from
`~/.claude/sessions/*.json`, its tty from `ps -o tty= -p <pid>`, stop it by pid, then use
`input text <command> to t` and `send key "enter" to t` on the terminal whose tty matches.
`input text` pastes, so a return inside the text does not run the command.

Tests: `~/.claude/skills/restart/test-restart.sh` (a fake `osascript` and a fake session process).
