# restore-sessions

Scripts, not a skill. They save the live Claude Code sessions and bring them back after a reboot.

- `claude-snapshot.py`: records the live interactive sessions. Install the timer:
  replace `YOUR_USER` in `com.claude.snapshot.plist`, run `mkdir -p ~/.claude/restore`, copy the file to
  `~/Library/LaunchAgents/`, then `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.claude.snapshot.plist`.
- `claude-restore.py`: lists the sessions of an earlier boot, asks which to resume (numbers or `a`),
  and rebuilds the Ghostty windows, tabs and panes. Run `python3 -I claude-restore.py --help`.
- `iterm-to-ghostty.py`: rebuilds an iTerm2 layout in Ghostty and moves each Claude Code session
  there when it is idle. Run `python3 -I iterm-to-ghostty.py --help`.
