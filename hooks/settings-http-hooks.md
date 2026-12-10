# HTTP hook entries for the hook server

This file holds the `settings.json` entries for the switch from command hooks to the hook server (`hookserver.py`).
Do not apply them before the server runs: `~/.claude/hooks/hookserver-install.sh` installs and checks it.

## What changes

- The `PreToolUse`, `PostToolUse` and `UserPromptSubmit` blocks below replace the same blocks in `settings.json`.
- Each moved matcher group becomes one HTTP entry. `hookserver_groups.py` lists the gates of each route in gate order.
- The two `Bash` matcher groups of today become one group, `/pre/bash`. Thus a deny from `env_read_guard` also stops the gates with side effects.
- These hooks stay command hooks: `tab_name.py`, `sync-config.sh`, all `Stop`, `StopFailure`, `SessionStart`, `SessionEnd`, `PostToolUseFailure` and `ConfigChange` hooks. Keep those blocks as they are.
- PreToolUse entries set `onFailure: "block"`: a dead server blocks the tool call. PostToolUse and UserPromptSubmit entries fail open.
- Each entry has `timeout` 10. The server answers within 8 s.

## Top-level keys

Add these two keys to `settings.json`, next to `hooks`:

```json
{
  "allowedHttpHookUrls": ["http://127.0.0.1:47800/*"],
  "httpHookAllowedEnvVars": ["TMPDIR", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_KIND"]
}
```

## Hook blocks

```json
{
  "PreToolUse": [
    {
      "matcher": "Bash|Edit|Write|MultiEdit|NotebookEdit|Agent|Monitor|mcp__claude-in-chrome__.*",
      "hooks": [
        {
          "type": "http",
          "url": "http://127.0.0.1:47800/pre/skill",
          "timeout": 10,
          "headers": {
            "X-Claude-Hook": "1",
            "X-Env-Tmpdir": "$TMPDIR",
            "X-Env-Entrypoint": "$CLAUDE_CODE_ENTRYPOINT",
            "X-Env-Session-Kind": "$CLAUDE_CODE_SESSION_KIND"
          },
          "allowedEnvVars": [
            "TMPDIR",
            "CLAUDE_CODE_ENTRYPOINT",
            "CLAUDE_CODE_SESSION_KIND"
          ],
          "onFailure": "block"
        }
      ]
    },
    {
      "matcher": "Bash",
      "hooks": [
        {
          "type": "http",
          "url": "http://127.0.0.1:47800/pre/bash",
          "timeout": 10,
          "headers": {
            "X-Claude-Hook": "1",
            "X-Env-Tmpdir": "$TMPDIR",
            "X-Env-Entrypoint": "$CLAUDE_CODE_ENTRYPOINT",
            "X-Env-Session-Kind": "$CLAUDE_CODE_SESSION_KIND"
          },
          "allowedEnvVars": [
            "TMPDIR",
            "CLAUDE_CODE_ENTRYPOINT",
            "CLAUDE_CODE_SESSION_KIND"
          ],
          "onFailure": "block"
        }
      ]
    },
    {
      "matcher": "Bash|Monitor",
      "hooks": [
        {
          "type": "http",
          "url": "http://127.0.0.1:47800/pre/bash-monitor",
          "timeout": 10,
          "headers": {
            "X-Claude-Hook": "1",
            "X-Env-Tmpdir": "$TMPDIR",
            "X-Env-Entrypoint": "$CLAUDE_CODE_ENTRYPOINT",
            "X-Env-Session-Kind": "$CLAUDE_CODE_SESSION_KIND"
          },
          "allowedEnvVars": [
            "TMPDIR",
            "CLAUDE_CODE_ENTRYPOINT",
            "CLAUDE_CODE_SESSION_KIND"
          ],
          "onFailure": "block"
        }
      ]
    },
    {
      "matcher": "AskUserQuestion",
      "hooks": [
        {
          "type": "http",
          "url": "http://127.0.0.1:47800/pre/ask",
          "timeout": 10,
          "headers": {
            "X-Claude-Hook": "1",
            "X-Env-Tmpdir": "$TMPDIR",
            "X-Env-Entrypoint": "$CLAUDE_CODE_ENTRYPOINT",
            "X-Env-Session-Kind": "$CLAUDE_CODE_SESSION_KIND"
          },
          "allowedEnvVars": [
            "TMPDIR",
            "CLAUDE_CODE_ENTRYPOINT",
            "CLAUDE_CODE_SESSION_KIND"
          ],
          "onFailure": "block"
        }
      ]
    },
    {
      "matcher": "Agent",
      "hooks": [
        {
          "type": "http",
          "url": "http://127.0.0.1:47800/pre/agent",
          "timeout": 10,
          "headers": {
            "X-Claude-Hook": "1",
            "X-Env-Tmpdir": "$TMPDIR",
            "X-Env-Entrypoint": "$CLAUDE_CODE_ENTRYPOINT",
            "X-Env-Session-Kind": "$CLAUDE_CODE_SESSION_KIND"
          },
          "allowedEnvVars": [
            "TMPDIR",
            "CLAUDE_CODE_ENTRYPOINT",
            "CLAUDE_CODE_SESSION_KIND"
          ],
          "onFailure": "block"
        }
      ]
    },
    {
      "matcher": "mcp__linear__save_issue",
      "hooks": [
        {
          "type": "http",
          "url": "http://127.0.0.1:47800/pre/linear",
          "timeout": 10,
          "headers": {
            "X-Claude-Hook": "1",
            "X-Env-Tmpdir": "$TMPDIR",
            "X-Env-Entrypoint": "$CLAUDE_CODE_ENTRYPOINT",
            "X-Env-Session-Kind": "$CLAUDE_CODE_SESSION_KIND"
          },
          "allowedEnvVars": [
            "TMPDIR",
            "CLAUDE_CODE_ENTRYPOINT",
            "CLAUDE_CODE_SESSION_KIND"
          ],
          "onFailure": "block"
        }
      ]
    },
    {
      "matcher": "Read|Grep|Monitor",
      "hooks": [
        {
          "type": "http",
          "url": "http://127.0.0.1:47800/pre/env",
          "timeout": 10,
          "headers": {
            "X-Claude-Hook": "1",
            "X-Env-Tmpdir": "$TMPDIR",
            "X-Env-Entrypoint": "$CLAUDE_CODE_ENTRYPOINT",
            "X-Env-Session-Kind": "$CLAUDE_CODE_SESSION_KIND"
          },
          "allowedEnvVars": [
            "TMPDIR",
            "CLAUDE_CODE_ENTRYPOINT",
            "CLAUDE_CODE_SESSION_KIND"
          ],
          "onFailure": "block"
        }
      ]
    }
  ],
  "PostToolUse": [
    {
      "hooks": [
        {
          "type": "http",
          "url": "http://127.0.0.1:47800/post/all",
          "timeout": 10,
          "headers": {
            "X-Claude-Hook": "1",
            "X-Env-Tmpdir": "$TMPDIR",
            "X-Env-Entrypoint": "$CLAUDE_CODE_ENTRYPOINT",
            "X-Env-Session-Kind": "$CLAUDE_CODE_SESSION_KIND"
          },
          "allowedEnvVars": [
            "TMPDIR",
            "CLAUDE_CODE_ENTRYPOINT",
            "CLAUDE_CODE_SESSION_KIND"
          ]
        }
      ]
    },
    {
      "matcher": "Skill|Read",
      "hooks": [
        {
          "type": "http",
          "url": "http://127.0.0.1:47800/post/skill-read",
          "timeout": 10,
          "headers": {
            "X-Claude-Hook": "1",
            "X-Env-Tmpdir": "$TMPDIR",
            "X-Env-Entrypoint": "$CLAUDE_CODE_ENTRYPOINT",
            "X-Env-Session-Kind": "$CLAUDE_CODE_SESSION_KIND"
          },
          "allowedEnvVars": [
            "TMPDIR",
            "CLAUDE_CODE_ENTRYPOINT",
            "CLAUDE_CODE_SESSION_KIND"
          ]
        }
      ]
    },
    {
      "matcher": "Edit|Write|MultiEdit",
      "hooks": [
        {
          "type": "command",
          "command": "~/.claude/hooks/sync-config.sh",
          "timeout": 60,
          "async": true
        }
      ]
    }
  ],
  "UserPromptSubmit": [
    {
      "hooks": [
        {
          "type": "http",
          "url": "http://127.0.0.1:47800/prompt",
          "timeout": 10,
          "headers": {
            "X-Claude-Hook": "1",
            "X-Env-Tmpdir": "$TMPDIR",
            "X-Env-Entrypoint": "$CLAUDE_CODE_ENTRYPOINT",
            "X-Env-Session-Kind": "$CLAUDE_CODE_SESSION_KIND"
          },
          "allowedEnvVars": [
            "TMPDIR",
            "CLAUDE_CODE_ENTRYPOINT",
            "CLAUDE_CODE_SESSION_KIND"
          ]
        },
        {
          "type": "command",
          "command": "~/.claude/hooks/tab_name.py",
          "timeout": 5
        }
      ]
    }
  ]
}
```

## Access

- The server binds to `127.0.0.1` only. It refuses (403) a request with no `X-Claude-Hook: 1` header or with a `Host` other than `127.0.0.1:47800`. Thus the URL must use `127.0.0.1`, not `localhost`.
- The header `X-Env-Tmpdir` gives the server the session value of `TMPDIR`. An empty value counts as not set.
- A command hook gets `CLAUDE_CODE_SESSION_ATTENDED` from Claude Code, but an HTTP header gets only the Claude process environment. Thus the server sets `CLAUDE_CODE_SESSION_ATTENDED` from `X-Env-Entrypoint` and `X-Env-Session-Kind`, with the rule of Claude Code 2.1.335. `cli` gives "1". `sdk-*` and the session kinds `bg`, `daemon` and `daemon-worker` give "0". Other values leave the variable unset, as the gates read "attended".
- Real runs on 2026-12-03 (Claude Code 2.1.335) recorded `CLAUDE_CODE_ENTRYPOINT` as `cli` in an interactive session and `sdk-cli` in `claude -p`. A command hook in the same runs got "1" and "0".
- Never set `SKILL_GATE_STATE` in the server environment: all sessions would then share one skill-gate state folder.

## Switch steps

1. Run `~/.claude/hooks/hookserver-off.sh --save`. It writes the `PreToolUse`, `PostToolUse` and `UserPromptSubmit` command-hook blocks of `~/.claude/settings.json` to `~/.claude/settings.command-hooks.json`, as text. It refuses when the blocks already hold HTTP hooks.
2. Replace the 3 blocks in `settings.json` with the blocks above, with a text edit. Add the top-level keys. Parse the file after the edit.
3. In the same commit, change `test_groups_match_the_settings_hooks` in `test_hookserver.py`: map the `/pre/<group>` URLs of the HTTP entries to the groups, because HTTP entries have `url`, not `command`.

A change to `hookserver.py` or `hookserver_groups.py` needs a restart: `launchctl kickstart -k gui/$(id -u)/com.claude.hookserver`. The server reloads only the gate files and their helper modules.

## Escape

`! ~/.claude/hooks/hookserver-off.sh` puts back the command-hook settings. It also runs from any terminal, and it imports no hook module.

- It copies the 3 blocks from `~/.claude/settings.command-hooks.json` back into `~/.claude/settings.json`, in place of the HTTP blocks. All other text of `settings.json` stays byte-identical.
- It checks that the result parses and that only the 3 blocks changed. If a check fails, it changes nothing.
- It keeps the old text in `~/.claude/settings.before-hookserver-off.json` and prints the `cp` command that undoes the change.
- With no backup file, it changes nothing and prints the restart command of the server.

## Sources

- Fields `type: "http"`, `url`, `headers` (`$VAR` interpolation), `allowedEnvVars`, `timeout`, `onFailure`: https://code.claude.com/docs/en/hooks, section "HTTP hook fields", read on 2026-12-03. `onFailure` needs Claude Code v2.1.295 or later.
- `allowedHttpHookUrls` (URL patterns, `*` is a wildcard) and `httpHookAllowedEnvVars` (variable names): https://code.claude.com/docs/en/settings-reference, read on 2026-12-03.
- The docs give the PreToolUse precedence `deny` > `defer` > `ask` > `allow`. The server merges `permissionDecision` with the same order.
- A listed variable that is not set in the Claude process gives an empty header value (real run, 2026-12-03). The server treats an empty header as not set.
