"""A settings.json with command hooks, as before the switch to the hook server, for the hookserver-off.sh tests."""
PRE_SWITCH_SETTINGS = r'''{
  "syncClaudeAiSkills": false,
  "syncClaudeAiPlugins": false,
  "includeCoAuthoredBy": false,
  "permissions": {
    "allow": [
      "Bash(git -C */.worktrees/* push --force-with-lease=*)"
    ],
    "deny": [
      "Bash(git -C * push * --force)",
      "Bash(git -C * push * --force *)",
      "Bash(git -C * push * -f)",
      "Bash(git -C * push * -f *)",
      "Bash(git -C * push * main)",
      "Bash(git -C * push * main *)",
      "Bash(git -C * push * main:*)",
      "Bash(git -C * push * *:main)",
      "Bash(git -C * push * release*)",
      "Bash(git push * release*)",
      "Bash(git push release*)",
      "Bash(gh pr create * --base release*)",
      "Bash(gh pr create * -B release*)"
    ],
    "defaultMode": "auto"
  },
  "model": "opus[1m]",
  "disableClaudeAiConnectors": true,
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Bash|Edit|Write|MultiEdit|NotebookEdit|Agent|Monitor|mcp__claude-in-chrome__.*",
        "hooks": [
          {
            "type": "command",
            "command": "~/.claude/hooks/skill-gate.py",
            "timeout": 10
          }
        ]
      },
      {
        "matcher": "Bash",
        "hooks": [
          {
            "type": "command",
            "command": "~/.claude/hooks/env_read_guard.py",
            "timeout": 10
          }
        ]
      },
      {
        "matcher": "Bash",
        "hooks": [
          {
            "type": "command",
            "command": "~/.claude/hooks/root_checkout_guard.py",
            "timeout": 10
          },
          {
            "type": "command",
            "command": "~/.claude/hooks/force_push_allow.py",
            "timeout": 10
          },
          {
            "type": "command",
            "command": "~/.claude/hooks/conflict_marker_gate.py",
            "timeout": 10
          },
          {
            "type": "command",
            "command": "~/.claude/hooks/heavy_job_gate.py",
            "timeout": 10
          },
          {
            "type": "command",
            "command": "~/.claude/hooks/ci_poll_gate.py",
            "timeout": 10
          },
          {
            "type": "command",
            "command": "~/.claude/hooks/push_deps_gate.py",
            "timeout": 10
          }
        ]
      },
      {
        "matcher": "AskUserQuestion",
        "hooks": [
          {
            "type": "command",
            "command": "~/.claude/hooks/ask_question_reminder.py",
            "timeout": 10
          },
          {
            "type": "command",
            "command": "~/.claude/hooks/stop_ask_gate.py",
            "timeout": 10
          }
        ]
      },
      {
        "matcher": "Agent",
        "hooks": [
          {
            "type": "command",
            "command": "~/.claude/hooks/agent_model_gate.py",
            "timeout": 10
          }
        ]
      }
    ],
    "UserPromptSubmit": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "~/.claude/hooks/skill-gate.py",
            "timeout": 10
          },
          {
            "type": "command",
            "command": "~/.claude/hooks/context_handover_hint.py",
            "timeout": 5
          },
          {
            "type": "command",
            "command": "~/.claude/hooks/tab_name.py",
            "timeout": 5
          }
        ]
      }
    ],
    "PostToolUse": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "~/.claude/hooks/context_handover_hint.py",
            "timeout": 5
          }
        ]
      },
      {
        "matcher": "Skill|Read",
        "hooks": [
          {
            "type": "command",
            "command": "~/.claude/hooks/skill-gate.py",
            "timeout": 10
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
    "Stop": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "~/.claude/hooks/sync-config.sh",
            "timeout": 60,
            "async": true
          },
          {
            "type": "command",
            "command": "~/.claude/hooks/stop_ask_gate.py",
            "timeout": 10
          }
        ]
      }
    ],
    "SessionStart": [
      {
        "matcher": "compact",
        "hooks": [
          {
            "type": "command",
            "command": "~/.claude/hooks/skill-gate.py"
          }
        ]
      },
      {
        "hooks": [
          {
            "type": "command",
            "command": "~/.claude/hooks/apply-patches.sh",
            "timeout": 30
          },
          {
            "type": "command",
            "command": "~/.claude/hooks/project_notes.py",
            "timeout": 10
          },
          {
            "type": "command",
            "command": "~/.claude/hooks/session_count_warn.py",
            "timeout": 10
          },
          {
            "type": "command",
            "command": "~/.claude/hooks/tab_name.py",
            "timeout": 5
          },
          {
            "type": "command",
            "command": "~/.claude/hooks/sync-config.sh",
            "timeout": 60,
            "async": true
          }
        ]
      }
    ],
    "SessionEnd": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "~/.claude/hooks/sync-config.sh",
            "timeout": 30
          }
        ]
      }
    ],
    "ConfigChange": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "~/.claude/hooks/sync-config.sh",
            "timeout": 60,
            "async": true
          }
        ]
      }
    ]
  },
  "worktree": {
    "baseRef": "fresh"
  },
  "enabledPlugins": {
    "superpowers@claude-plugins-official": true,
    "mattpocock-skills@claude-plugins-official": false,
    "claude-md-management@claude-plugins-official": true,
    "security-guidance@claude-plugins-official": false,
    "claude-code-setup@claude-plugins-official": false,
    "ecc@ecc": true,
    "cache-tax@claude-code-mods": true
  },
  "extraKnownMarketplaces": {
    "ecc": {
      "source": {
        "source": "git",
        "url": "https://github.com/affaan-m/ECC.git"
      },
      "autoUpdate": false
    },
    "claude-code-mods": {
      "source": {
        "source": "github",
        "repo": "karanb192/claude-code-mods"
      },
      "autoUpdate": false
    },
    "claude-plugins-official": {
      "source": {
        "source": "github",
        "repo": "anthropics/claude-plugins-official"
      },
      "autoUpdate": false
    }
  },
  "dialogExpiry": "never",
  "pluginConfigs": {
    "ecc@ecc": {
      "options": {
        "hooks_enabled": true,
        "hook_profile": "standard"
      }
    },
    "cache-tax@claude-code-mods": {
      "options": {
        "autoWarm": "on"
      }
    }
  },
  "skipWorkflowUsageWarning": true,
  "theme": "dark",
  "editorMode": "normal",
  "switchModelsOnFlag": false,
  "remoteControlAtStartup": true,
  "inputNeededNotifEnabled": true,
  "autoMode": {
    "soft_deny": [
      "$defaults",
      "Bash(terraform apply:*)",
      "Bash(kubectl delete:*)",
      "Bash(gh workflow run:*)",
      "Bash(gh run rerun:*)"
    ],
    "environment": [
      "**Organization**: <your org> (github.com/<your-org>) for ~/<work-repo>.",
      "**Source control**: github.com/<your-org>/<work-repo> and its remotes only",
      "**Secrets management**: <where secrets live>; env files are gitignored and never committed",
      "**Default / protected branches**: main; PR only, never a direct push to main",
      "**Sensitive remote targets**: any host, database or cloud resource whose name carries `prod` or `production`",
      "**routine under ~/<work-repo>/ prefix**: reading code and docs, linters and tests, ordinary git branch/commit/PR work off main",
      "**not routine under ~/<work-repo>/ prefix**: pushing to main, triggering deploy workflows, migrations against a live database, secret-store writes"
    ]
  },
  "tui": "fullscreen"
}
'''
