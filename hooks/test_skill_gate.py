import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "skill-gate.py")
REPO = "/home/user/repo"
TDD = "superpowers:test-driven-development"
SDD = "superpowers:subagent-driven-development"


def _fake_home():
    """A HOME whose ~/.claude holds this repo's skills and a minimal installed superpowers plugin."""
    home = tempfile.mkdtemp()
    claude = os.path.join(home, ".claude")
    plugin = os.path.join(claude, "plugins", "cache", "market", "superpowers", "1.0.0")
    os.makedirs(plugin)
    os.symlink(os.path.join(os.path.dirname(HOOK), "..", "skills"), os.path.join(claude, "skills"))
    descriptions = {"test-driven-development": "Use when implementing any feature or bugfix, before writing implementation code",
                    "subagent-driven-development": "Use when executing implementation plans with independent tasks in the current session"}
    for skill, description in descriptions.items():
        os.makedirs(os.path.join(plugin, "skills", skill))
        with open(os.path.join(plugin, "skills", skill, "SKILL.md"), "w") as f:
            f.write(f"---\nname: {skill}\ndescription: {description}\n---\nRules of {skill}.\n")
    with open(os.path.join(claude, "plugins", "installed_plugins.json"), "w") as f:
        json.dump({"plugins": {"superpowers@market": [{"installPath": plugin}]}}, f)
    return home


FAKE_HOME = _fake_home()


class Gate(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.mkdtemp()

    def run_hook(self, event, env=None, **fields):
        payload = {"hook_event_name": event, "session_id": "s1", "cwd": "/tmp", **fields}
        env = {**os.environ, "HOME": FAKE_HOME, "SKILL_GATE_STATE": self.state, **(env or {})}
        out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True, env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout) if out.stdout.strip() else {}

    def bash(self, command, **kw):
        return self.run_hook("PreToolUse", tool_name="Bash", tool_input={"command": command}, **kw)

    def load(self, skill, **kw):
        self.run_hook("PostToolUse", tool_name="Skill", tool_input={"skill": skill}, **kw)

    def decision(self, out):
        return out.get("hookSpecificOutput", {}).get("permissionDecision")

    def reason(self, out):
        return out.get("hookSpecificOutput", {}).get("permissionDecisionReason", "")

    def rules(self, out):
        return self.reason(out) + out.get("hookSpecificOutput", {}).get("additionalContext", "")

    def test_gated_command_denied_until_skill_loaded(self):
        out = self.bash("pkill next")
        self.assertEqual(self.decision(out), "deny")
        self.assertIn("local-serve", self.reason(out))
        self.load("local-serve")
        self.assertIsNone(self.decision(self.bash("pkill next")))

    def test_second_deny_passes_with_warning(self):
        env = {"SKILL_GATE_BODY_CAP": "0"}
        self.assertEqual(self.decision(self.bash("pytest -q", env=env)), "deny")
        out = self.bash("pytest -q", env=env)
        self.assertIsNone(self.decision(out))
        self.assertIn("heavy-processes", out["hookSpecificOutput"]["additionalContext"])

    @staticmethod
    def body_of(path):
        text = open(path).read()
        return text.split("\n---\n", 1)[1]

    def test_deny_carries_the_skill_body_and_marks_it_loaded(self):
        path = os.path.join(self.CLAUDE_DIR, "skills", "local-serve", "SKILL.md")
        body = self.body_of(path)
        reason = self.reason(self.bash("pkill next"))
        self.assertIn(body.strip(), reason)
        self.assertIn(f"Base directory for this skill: {os.path.dirname(path)}", reason)
        self.assertNotIn("\ndescription:", reason)
        self.assertEqual(self.bash("pkill next"), {})

    def test_a_context_skill_lets_the_call_run_with_its_body(self):
        body = self.body_of(os.path.join(self.CLAUDE_DIR, "skills", "git-hygiene", "SKILL.md"))
        out = self.bash("git commit -m x")
        self.assertNotIn("permissionDecision", out["hookSpecificOutput"])
        self.assertIn(body.strip(), self.context(out))
        self.assertIn("now count as loaded", self.context(out))
        self.assertEqual(self.bash("git commit -m x"), {})

    def test_rules_needed_before_the_call_still_deny_with_the_body(self):
        cases = [("git restore a.py", "git-hygiene"), ("git checkout -- a.py", "git-hygiene"),
                 ("pkill next", "local-serve"), ("gh pr edit 1 --title x", "pull-requests"),
                 ("git add x && pkill next", "local-serve"), ("git add -A backend", "git-hygiene"),
                 ("git commit -m x && git push", "git-hygiene")]
        for cmd, skill in cases:
            with self.subTest(cmd=cmd):
                self.setUp()
                reason = self.reason(self.bash(cmd))
                self.assertIn(os.path.join(self.CLAUDE_DIR, "skills", skill), reason)
                self.assertIn("retry this exact call", reason)
        self.assertEqual(len(cases), 7)

    def test_context_skills_over_the_context_cap_still_deny(self):
        self.assertEqual(self.decision(self.bash("git add x && pytest -q")), "deny")

    def test_plugin_skill_body_comes_from_the_installed_version(self):
        with open(os.path.join(self.CLAUDE_DIR, "plugins", "installed_plugins.json")) as f:
            installed = json.load(f)["plugins"]
        root = next(v[0]["installPath"] for k, v in installed.items() if k.startswith("superpowers@"))
        path = os.path.join(root, "skills", "subagent-driven-development", "SKILL.md")
        reason = self.reason(self.agent("general-purpose", prompt="Implement the parser change"))
        self.assertIn(f"Base directory for this skill: {os.path.dirname(path)}", reason)
        self.assertIn(self.body_of(path).strip(), reason)

    def test_a_body_over_the_cap_falls_back_to_the_skill_call(self):
        env = {"SKILL_GATE_BODY_CAP": "2000"}
        reason = self.reason(self.bash("pytest -q", env=env))
        self.assertIn("invoke the `heavy-processes` skill(s) with the Skill tool first", reason)
        self.assertNotIn("Base directory for this skill", reason)
        out = self.bash("pytest -q", env=env)
        self.assertIn("heavy-processes", out["hookSpecificOutput"]["additionalContext"])

    def compact(self):
        return self.run_hook("SessionStart", source="compact")

    def test_compaction_forgets_a_skill_sent_in_a_deny(self):
        self.assertEqual(self.decision(self.bash("pkill next")), "deny")
        self.compact()
        reason = self.reason(self.bash("pkill next"))
        self.assertIn("Base directory for this skill", reason)
        self.assertEqual(self.bash("pkill next"), {})

    def test_compaction_forgets_a_skill_read_from_its_file(self):
        path = os.path.join(self.CLAUDE_DIR, "skills", "local-serve", "SKILL.md")
        self.run_hook("PostToolUse", tool_name="Read", tool_input={"file_path": path})
        self.assertEqual(self.bash("pkill next"), {})
        self.compact()
        self.assertEqual(self.decision(self.bash("pkill next")), "deny")

    def test_compaction_keeps_a_skill_loaded_with_the_skill_tool(self):
        self.load("git-hygiene")
        self.compact()
        self.assertEqual(self.bash("git commit -m x"), {})

    def test_a_bad_cap_value_keeps_the_default_cap(self):
        reason = self.reason(self.bash("pkill next", env={"SKILL_GATE_BODY_CAP": "abc"}))
        self.assertIn("Base directory for this skill", reason)

    def test_an_earlier_denied_skill_is_still_named_in_a_new_deny(self):
        env = {"SKILL_GATE_BODY_CAP": "0"}
        self.assertEqual(self.decision(self.bash("pytest -q", env=env)), "deny")
        reason = self.reason(self.bash("git add x && pytest -q", env=env))
        self.assertIn("git-hygiene", reason)
        self.assertIn("heavy-processes", reason)

    def test_frontmatter_with_a_bom_or_a_trailing_space_is_stripped(self):
        spec = importlib.util.spec_from_file_location("skill_gate", HOOK)
        gate = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gate)
        root = tempfile.mkdtemp()
        gate.SKILLS_DIR = root
        cases = {"bom": "﻿---\nname: bom\n---\nBODY-1\n", "space": "---\nname: space\n--- \nBODY-2\n",
                 "crlf": "---\r\nname: crlf\r\n---\r\nBODY-3\r\n", "none": "BODY-4\n---\nmore\n",
                 "latin": None}
        for name, text in cases.items():
            os.makedirs(os.path.join(root, name))
            with open(os.path.join(root, name, "SKILL.md"), "wb") as f:
                f.write(text.encode() if text else b"\xff\xfe bad bytes")
        for name in ("bom", "space", "crlf"):
            out = gate.skill_text(name)
            self.assertNotIn("name:", out, name)
            self.assertIn("BODY-", out, name)
        self.assertIn("BODY-4\n---\nmore", gate.skill_text("none"))
        self.assertIsNone(gate.skill_text("latin"))
        self.assertEqual(len(cases), 5)

    def test_two_skills_in_one_deny_carry_both_bodies(self):
        reason = self.reason(self.bash("git add x && pytest -q"))
        for name in ("git-hygiene", "heavy-processes"):
            self.assertIn(os.path.join(self.CLAUDE_DIR, "skills", name), reason)
        self.assertEqual(self.bash("git add x && pytest -q"), {})

    def test_near_misses_pass(self):
        for cmd in ["git status", "git log --oneline", "gh pr view 12", "gh pr list", "ls tests/",
                    "cat pytest.ini", "git diff", "echo rebase", "git push origin main",
                    "grep -r mocha docs", "git checkout -b feat origin/main"]:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd), {})

    CLAUDE_DIR = os.path.join(FAKE_HOME, ".claude")

    def test_pytest_of_hook_tests_only_needs_no_heavy_processes(self):
        for cmd, cwd in [
            ("cd ~/.claude; python3 -m pytest -q hooks/test_skill_gate.py 2>&1 | tail -3", self.CLAUDE_DIR),
            ("python3 -m pytest -q ~/.claude/hooks/test_skill_gate.py", "/tmp"),
            ("pytest -q test_skill_gate.py test_env_read_guard.py -k scratchpad", self.CLAUDE_DIR + "/hooks"),
            ("pytest hooks/test_skill_gate.py::Gate::test_near_misses_pass", self.CLAUDE_DIR),
        ]:
            with self.subTest(cmd=cmd):
                self.setUp()
                self.assertEqual(self.bash(cmd, cwd=cwd), {})

    def test_pytest_beyond_hook_tests_still_needs_heavy_processes(self):
        for cmd, cwd in [
            ("pytest -q", self.CLAUDE_DIR),
            ("pytest hooks/", self.CLAUDE_DIR),
            ("pytest hooks/test_skill_gate.py", "/home/user/repo"),
            ("python3 -m pytest hooks/test_skill_gate.py service/test", self.CLAUDE_DIR),
            ("pytest ~/.claude/hooks/test_skill_gate.py ~/repo/service/test/test_x.py", "/tmp"),
            ("pytest ~/.claude/hooks/../../repo/service/test/test_x.py", "/tmp"),
            ("pytest ~/.claude/hooks/skill-gate.py", "/tmp"),
        ]:
            with self.subTest(cmd=cmd):
                self.setUp()
                self.assertIn("heavy-processes", self.rules(self.bash(cmd, cwd=cwd)))

    def test_command_classes(self):
        cases = {
            "gh pr merge 12 --squash": "pull-requests",
            "gh stack submit --open": "pull-requests",
            "git rebase origin/main": "pull-requests",
            "git push --force-with-lease": "pull-requests",
            "git push -f origin x": "pull-requests",
            "git -C /x add foo.py": "git-hygiene",
            "git checkout -- file.py": "git-hygiene",
            "git restore file.py": "git-hygiene",
            "cd web && cargo test": "heavy-processes",
            "mvn package -q": "heavy-processes",
            "./scripts/serve.sh app1": "local-serve",
            "kill 4242": "local-serve",
        }
        for cmd, skill in cases.items():
            with self.subTest(cmd=cmd):
                self.setUp()
                out = self.bash(cmd)
                self.assertIn(skill, self.rules(out))

    def test_config_replaces_the_command_lists(self):
        path = os.path.join(self.state, "config.json")
        with open(path, "w") as f:
            json.dump({"skill-gate": {"heavy_patterns": [r"^zigbuild\b"], "serve_patterns": [r"^zigserve\b"]}}, f)
        env = {"CLAUDE_HOOKS_CONFIG": path}
        self.assertIn("heavy-processes", self.rules(self.bash("zigbuild --all", env=env)))
        self.assertIn("local-serve", self.rules(self.bash("zigserve 80", env=env)))
        self.assertEqual(self.bash("cargo test", env=env), {})
        self.assertEqual(self.bash("uvicorn app:app", env=env), {})

    def test_hard_blocks_never_pass(self):
        self.load("pull-requests")
        self.load("local-serve")
        for cmd in ["gh pr merge 12", "gh pr merge 12 --merge", "gh stack merge 3 --yes", "pkill -f next"]:
            with self.subTest(cmd=cmd):
                for _ in range(3):
                    self.assertEqual(self.decision(self.bash(cmd)), "deny")
        self.assertIsNone(self.decision(self.bash("gh pr merge 12 --squash")))
        self.assertIsNone(self.decision(self.bash("pkill next")))

    def blocked(self, cmd, cwd="/tmp", env=None):
        out = self.bash(cmd, cwd=cwd, env=env)
        return self.decision(out) == "deny" and "Blocked" in self.reason(out)

    def test_draft_pr_blocked(self):
        for cmd in ["gh pr create --draft --title x", "gh pr create --title x --draft", "gh pr create -d --draft"]:
            self.assertTrue(self.blocked(cmd), cmd)
        for cmd in ["gh pr create --title x", "gh pr ready 12", "gh pr view 12 --draft"]:
            self.assertFalse(self.blocked(cmd), cmd)

    PREFIX = {"SKILL_GATE_USER_PREFIX": "jdoe/"}

    def test_user_prefixed_new_branch_blocked(self):
        for cmd in ["git checkout -b jdoe/abc-1-x", "git switch -c jdoe/abc-1-x",
                    "git -C /tmp/r checkout -b jdoe/x origin/main", "git branch jdoe/x",
                    "git worktree add /tmp/w -b jdoe/x origin/main",
                    "git -C /tmp/r worktree add -b jdoe/x /tmp/w", "git checkout -B jdoe/x"]:
            self.assertTrue(self.blocked(cmd, env=self.PREFIX), cmd)
        for cmd in ["git checkout -b abc-1-x", "git checkout jdoe/x", "git branch -d jdoe/x",
                    "gh pr create --head jdoe/x", "git push origin jdoe/x",
                    "git worktree add /tmp/w jdoe/x", "git switch jdoe/x"]:
            self.assertFalse(self.blocked(cmd, env=self.PREFIX), cmd)

    def test_user_prefixed_branch_that_tracks_its_remote_passes(self):
        for cmd in ["git checkout -B jdoe/abc-12-x origin/jdoe/abc-12-x",
                    "git switch -C jdoe/x origin/jdoe/x",
                    "git branch -f jdoe/x origin/jdoe/x",
                    "git -C /tmp/r checkout -B jdoe/x origin/jdoe/x"]:
            self.assertFalse(self.blocked(cmd, env=self.PREFIX), cmd)
        for cmd in ["git checkout -B jdoe/x origin/main", "git switch -C jdoe/x origin/jdoe/y",
                    "git branch -f jdoe/x origin/jdoe/x-2"]:
            self.assertTrue(self.blocked(cmd, env=self.PREFIX), cmd)

    def test_user_prefix_check_is_off_without_a_prefix(self):
        self.assertFalse(self.blocked("git checkout -b jdoe/abc-1-x"))

    NO_TIMEOUT = {"PATH": "/usr/bin:/bin"}  # macOS ships no timeout; a Homebrew or ~/.local one must not pass the test

    def test_timeout_command_blocked(self):
        for cmd in ["timeout 60 pytest", "cd x && timeout 5 sleep 9", "gtimeout 5 ls", "FOO=1 timeout 5 ls"]:
            self.assertTrue(self.blocked(cmd, env=self.NO_TIMEOUT), cmd)
        for cmd in ["echo timeout", "ls timeout", "grep timeout x.py", "git log --grep timeout"]:
            self.assertFalse(self.blocked(cmd), cmd)

    def test_timeout_passes_where_timeout_is_on_path(self):
        bin_dir = tempfile.mkdtemp()
        for name in ("timeout", "gtimeout"):
            path = os.path.join(bin_dir, name)
            with open(path, "w") as f:
                f.write("#!/bin/sh\n")
            os.chmod(path, 0o755)
        env = {"PATH": bin_dir + os.pathsep + os.environ.get("PATH", "")}
        for cmd in ["timeout 60 pytest -q test/a.py", "gtimeout 5 ls"]:
            out = self.bash(cmd, env=env)
            self.assertFalse(self.decision(out) == "deny" and "Blocked" in self.reason(out), cmd)

    def test_forced_worktree_remove_outside_scratchpad_blocked(self):
        for cmd in ["git worktree remove --force /Users/x/w", "git -C /r worktree remove -f /Users/x/w",
                    "git worktree remove /Users/x/w --force", "git worktree remove -ff /Users/x/w"]:
            self.assertTrue(self.blocked(cmd), cmd)
        for cmd in ["git worktree remove /Users/x/w", "git worktree remove -f /private/tmp/claude-501/a/b/scratchpad/w",
                    "git worktree remove --force /tmp/claude-501/a/w", "git worktree remove --force $S/w", "git worktree list"]:
            self.assertFalse(self.blocked(cmd), cmd)

    def test_forced_worktree_remove_through_a_scratchpad_variable_passes(self):
        sp = "/private/tmp/claude-501/x/y/scratchpad"
        for cmd in [f"S={sp}/base-b3; git worktree remove --force $S", f'T={sp}/tm && git worktree remove --force "$T"',
                    f"P={sp}; git worktree remove --force ${{P}}/before-tree", f'W="{sp}/w"; git worktree remove -f $W/x',
                    "git worktree remove --force $S", 'git worktree remove --force "${S}"']:
            self.assertFalse(self.blocked(cmd), cmd)
        for cmd in ["W=/Users/x/w; git worktree remove --force $W", "git worktree remove --force $W/x",
                    "S=/Users/x; git worktree remove --force $S/w", "git worktree remove --force $SOME"]:
            self.assertTrue(self.blocked(cmd), cmd)

    def test_hard_blocks_skip_heredoc_bodies(self):
        for cmd in ["python3 - <<'EOF'\nimport socket\ntimeout = 30\nEOF",
                    "git commit -F - <<'EOF'\nfix(core): x\n\ntimeout 30 is gone\nEOF",
                    "cat > x.md <<'EOF'\nNever run:\ngh pr create --draft --base main\nEOF",
                    "python3 - <<'E'\nprint('git worktree remove --force /Users/x/w')\nE"]:
            self.assertFalse(self.blocked(cmd), cmd)
        for cmd in ["cat > a <<'EOF'\nx\nEOF\ngh pr create --draft", "cat <<EOF > a && timeout 5 ls\nbody\nEOF"]:
            self.assertTrue(self.blocked(cmd, env=self.NO_TIMEOUT), cmd)

    def repo(self, url, name="repo", worktree=False):
        root = os.path.join(tempfile.mkdtemp(), name)
        main = os.path.join(root, "main") if worktree else root
        os.makedirs(os.path.join(main, ".git"))
        with open(os.path.join(main, ".git", "config"), "w") as f:
            f.write(f'[core]\n\tbare = false\n[remote "origin"]\n\turl = {url}\n\tfetch = +refs/heads/*:refs/remotes/origin/*\n')
        if not worktree:
            return root
        gitdir = os.path.join(main, ".git", "worktrees", "wt")
        os.makedirs(gitdir)
        with open(os.path.join(gitdir, "commondir"), "w") as f:
            f.write("../..\n")
        wt = os.path.join(root, "wt")
        os.makedirs(os.path.join(wt, "sub"))
        with open(os.path.join(wt, ".git"), "w") as f:
            f.write(f"gitdir: {gitdir}\n")
        return wt

    ORIGINS = {"SKILL_GATE_CONVENTIONAL_ORIGINS": "owner/repo"}

    def test_commit_subject_check_follows_the_origin_remote(self):
        other = self.repo("https://github.com/someone/fixture.git")
        self.assertFalse(self.blocked('git commit -qm a', other, env=self.ORIGINS))
        self.assertFalse(self.blocked(f'cd {other} && git commit -qm a', "/tmp", env=self.ORIGINS))
        checked = self.repo("git@github.com:owner/repo.git", name="anything")
        self.assertTrue(self.blocked('git commit -m wip', checked, env=self.ORIGINS))
        self.assertTrue(self.blocked(f'git -C {checked} commit -m wip', "/tmp", env=self.ORIGINS))
        self.assertFalse(self.blocked('git commit -m wip', checked))
        wt = self.repo("https://github.com/owner/repo", worktree=True)
        self.assertTrue(self.blocked('git commit -m wip', os.path.join(wt, "sub"), env=self.ORIGINS))
        self.assertFalse(self.blocked('git commit -m "fix(core): x"', wt, env=self.ORIGINS))

    def test_commit_subject_format(self):
        bad = ['git commit -m "fix stuff"', 'git commit -m "Fix(core): x"', "git commit -m 'wip'",
               'git commit -am "update"', 'git commit --message="oops"', 'git commit -m fix', 'git commit -m "feat: x"',
               'git commit -m "fix(a): "']
        good = ['git commit -m "fix(core): x (ABC-1)"', 'git commit -m "feat(app)!: y"',
                'git commit -m "docs(app,core): z"', 'git commit -m "refactor(web/app): z"',
                'git commit -m "Merge branch \'a\' into b"', 'git commit -m "Revert \"fix(a): b\""',
                'git commit -m "fix(core): x" -m "body"', 'git commit --amend --no-edit', 'git commit -F msg.txt',
                'git commit -m "$(cat <<\'EOF\'\nwip\nEOF\n)"', 'git commit -m "fixup! fix(a): b"']
        repo = self.repo("git@github.com:owner/repo.git")
        os.makedirs(os.path.join(repo, "service"))
        for cwd in [repo, repo + "/backend"]:
            for cmd in bad:
                self.assertTrue(self.blocked(cmd, cwd, env=self.ORIGINS), (cwd, cmd))
            for cmd in good:
                self.assertFalse(self.blocked(cmd, cwd, env=self.ORIGINS), (cwd, cmd))
        self.assertTrue(self.blocked(f'git -C {repo} commit -m "wip"', "/tmp", env=self.ORIGINS))
        self.assertFalse(self.blocked('git commit -m "wip"', "/tmp", env=self.ORIGINS))
        self.assertFalse(self.blocked('cd /tmp/lab && git commit -m "wip"', repo, env=self.ORIGINS))
        self.assertFalse(self.blocked('cd $S/lab && git commit -m "wip"', repo, env=self.ORIGINS))
        self.assertTrue(self.blocked(f'cd {repo}/backend && git commit -m "wip"', "/tmp", env=self.ORIGINS))

    def test_edits(self):
        def edit(path):
            return self.run_hook("PreToolUse", tool_name="Edit", tool_input={"file_path": path})
        self.assertIn("verifying-work", self.rules(edit("/tmp/proj/service/test/test_x.py")))
        self.setUp()
        self.assertIn("verifying-work", self.rules(edit("/tmp/proj/src/Widget.test.js")))
        self.setUp()
        self.assertIn("findings-documents", self.rules(edit("/tmp/scratch/analysis-report.md")))
        self.setUp()
        self.load(TDD)
        self.assertNotIn("verifying-work", self.rules(edit("/tmp/proj/src/contest.py")))
        self.assertEqual(edit("/tmp/proj/README.md"), {})

    def test_ui_edits_need_the_ui_rules(self):
        def edit(path):
            return self.run_hook("PreToolUse", tool_name="Edit", tool_input={"file_path": path})
        for path in ["/tmp/proj/src/Panel.vue", "/tmp/proj/src/Card.jsx", "/tmp/proj/src/app.css"]:
            self.setUp()
            self.assertIn("designing-ui-with-research", self.rules(edit(path)), path)
        for path in ["/tmp/proj/src/Panel.test.jsx", "/tmp/proj/src/util.ts", "/tmp/proj/README.md"]:
            self.setUp()
            self.load(TDD)
            self.load("verifying-work")
            self.assertNotIn("designing-ui-with-research", self.rules(edit(path)) or "", path)

    def edit(self, path, **kw):
        return self.run_hook("PreToolUse", tool_name="Edit", tool_input={"file_path": path}, **kw)

    def test_a_denied_code_edit_names_the_skills_of_the_whole_step(self):
        reason = self.reason(self.edit(REPO + "/service/app/services/foo.py"))
        for skill in (TDD, "verifying-work"):
            self.assertIn(skill, reason)
        for out in (self.edit(REPO + "/service/test/test_foo.py"),):
            self.assertIsNone(self.decision(out))
            self.assertNotIn("Skill gate", json.dumps(out))

    def test_a_denied_ui_test_edit_also_names_the_ui_rules(self):
        reason = self.reason(self.edit(REPO + "/web/components/Panel.test.jsx"))
        self.assertIn("designing-ui-with-research", reason)
        out = self.edit(REPO + "/web/components/Panel.vue")
        self.assertIsNone(self.decision(out))
        self.assertNotIn("Skill gate", json.dumps(out))

    def test_companion_skills_never_turn_a_context_call_into_a_deny(self):
        out = self.edit("/tmp/scratch/analysis-report.md")
        self.assertIsNone(self.decision(out))
        self.assertIn("findings-documents", self.context(out))
        self.assertNotIn("verifying-work", self.context(out))

    def test_code_edit_needs_tdd(self):
        for path in ["/tmp/p/app.py", "/tmp/p/Widget.rb", "/tmp/p/run.sh", "/tmp/p/test_app.py"]:
            with self.subTest(path=path):
                self.setUp()
                self.assertIn("superpowers:test-driven-development", self.reason(self.edit(path)))
        self.setUp()
        self.load("superpowers:test-driven-development")
        self.assertIsNone(self.decision(self.edit("/tmp/p/app.py")))
        for path in ["/tmp/p/README.md", "/tmp/p/config.yaml", "/tmp/p/data.json"]:
            with self.subTest(path=path):
                self.assertEqual(self.edit(path), {})

    def agent(self, subagent_type, prompt="Implement the parser change", description="x", **kw):
        tool_input = {"prompt": prompt, "description": description}
        if subagent_type:
            tool_input["subagent_type"] = subagent_type
        return self.run_hook("PreToolUse", tool_name="Agent", tool_input=tool_input, **kw)

    def test_implementer_dispatch_needs_sdd(self):
        for kind in ["general-purpose", None, "fork"]:
            with self.subTest(kind=kind):
                self.setUp()
                self.assertIn("superpowers:subagent-driven-development", self.reason(self.agent(kind)))
        self.setUp()
        self.load("superpowers:subagent-driven-development")
        self.assertIsNone(self.decision(self.agent("general-purpose")))

    def test_non_implementer_dispatch_passes(self):
        self.assertEqual(self.agent("Explore"), {})
        self.assertEqual(self.agent("claude-code-guide"), {})
        self.assertEqual(self.agent("general-purpose", prompt="Find where the parser reads its config and report"), {})
        self.assertEqual(self.agent("general-purpose", agent_id="a1", agent_type="general-purpose"), {})

    def test_read_only_dispatch_passes(self):
        for prompt in ["You are an adversary. Your only job is to break a change. Do not edit any file. "
                       "Report each finding",
                       "Read-only task. Do not edit repo files, do not push. For every comment decide "
                       "whether the code addresses it",
                       "Write the PR description to /tmp/scratchpad/pr-body.md and output it. "
                       "Do not edit any repo file. Do not dispatch subagents.",
                       "Review one commit in the git worktree /x/wt. Read-only: do not edit, commit or "
                       "push. Check that the test asserts the real behaviour"]:
            with self.subTest(prompt=prompt):
                self.assertEqual(self.agent("general-purpose", prompt=prompt), {})

    def test_analysis_only_browser_brief_passes(self):
        for prompt in ["You run use cases N01 to N06 in the live app, as a user does. Analysis only. "
                       "Do not change product code. Write each run file when its use case ends.",
                       "Check each card in Chrome and write runs/N01.md. Do not change any product code."]:
            with self.subTest(prompt=prompt):
                self.assertEqual(self.agent("general-purpose", prompt=prompt), {})

    def test_brief_that_writes_no_file_passes(self):
        for prompt in ["Create 27 Linear sub-issues from linear-plan.md. Do not write files.",
                       "Read the findings and return the report as text. Never write any file."]:
            with self.subTest(prompt=prompt):
                self.setUp()
                self.assertEqual(self.agent("general-purpose", prompt=prompt), {})

    def test_partial_code_prohibition_still_needs_sdd(self):
        for prompt in ["Fix the parser. Do not change product code outside service/.",
                       "Change the parser. Do not change product code in web/."]:
            with self.subTest(prompt=prompt):
                self.setUp()
                self.assertIn(SDD, self.reason(self.agent("general-purpose", prompt=prompt)))

    def test_read_only_label_before_an_edit_order_still_gates(self):
        prompt = "Make the cache read-only: edit cache.py so that the flag is set, then commit"
        self.assertIn(SDD, self.reason(self.agent("general-purpose", prompt=prompt)))

    def test_scratchpad_only_brief_passes(self):
        for prompt in ["Write the report to the scratchpad. Do not edit any file outside the scratchpad folder.",
                       "Fix nothing. Do not edit any file outside the scratchpad.",
                       "Write notes. Do not edit any file outside /private/tmp/claude-501/x/scratchpad."]:
            with self.subTest(prompt=prompt):
                self.assertEqual(self.agent("general-purpose", prompt=prompt), {})

    VERIFIER_BRIEFS = [
        "Prove or disprove each mistakes-log entry in class clipped-text. For each entry, check out the introducing commit and the fix commit in a temporary worktree, run the proof command, and give one verdict: confirmed, disproved or misclassified. Report the verdicts.",
        "Verify the fix in PR #123. Revert the fix commit locally and run the test; it must fail. Then run it at the fix commit; it must pass. Report the output.",
    ]
    DESCRIPTION_BRIEFS = [
        "Write the PR description for PR #123 from the template .github/pull_request_template.md. Read the diff with gh pr diff 123. Write the body to /private/tmp/claude-501/-home-user-repo/abc/scratchpad/pr-body.md.",
        "You write the PR description. Read the diff, then update the PR body with gh pr edit 123 --body-file /private/tmp/claude-501/x/y/scratchpad/pr-body.md.",
    ]

    def test_verifier_and_description_briefs_pass(self):
        for prompt in self.VERIFIER_BRIEFS + self.DESCRIPTION_BRIEFS:
            with self.subTest(prompt=prompt):
                self.setUp()
                self.assertEqual(self.agent("general-purpose", prompt=prompt, cwd=REPO), {})

    def test_near_miss_briefs_still_need_sdd(self):
        for prompt in ["Fix the label bug in src/styles/theme.ts, then verify the test passes and commit.",
                       "Write the PR description, and update docs/architecture/frontend.md to match.",
                       "Verify the fix in PR #123. If the test fails, fix it and commit the fix.",
                       "Verify the fix in PR #123, then push the fix.",
                       "Verify the fix in PR #123. Update service/app/foo.py if the verdict is disproved.",
                       "Your task is to change the gate so that verifier briefs pass. Verify with pytest and report."]:
            with self.subTest(prompt=prompt):
                self.setUp()
                self.assertIn(SDD, self.reason(self.agent("general-purpose", prompt=prompt, cwd=REPO)))

    def test_edit_brief_with_worktree_limit_still_needs_sdd(self):
        prompt = "Edit `service/app/foo.py` to fix the bug. Do not edit any file outside the worktree."
        self.assertIn("superpowers:subagent-driven-development",
                      self.reason(self.agent("general-purpose", prompt=prompt)))

    def test_partial_prohibition_still_needs_sdd(self):
        for prompt in ["Do not edit the tests; fix the compiler so the failing test passes",
                       "Fix the bug in compiler.py. Do not edit any file outside service/.",
                       "Fix the bug in compiler.py. Do not edit any repo file outside service/."]:
            with self.subTest(prompt=prompt):
                self.setUp()
                self.assertIn("superpowers:subagent-driven-development",
                              self.reason(self.agent("general-purpose", prompt=prompt)))

    PR_BODY_BRIEF = (
        'Write the PR description for a branch in the repo worktree /home/user/repo/.worktrees/feat-807. Read the diff with `git -C /home/user/repo/.worktrees/feat-807 show HEAD`. Fill /home/user/repo/.worktrees/feat-807/.github/pull_request_template.md. Write the draft to /private/tmp/claude-501/-home-user-repo/00000000-0000-0000-0000-000000000000/scratchpad/pr-body.md.\n'
        '\n'
        'The problem as first stated (issue ABC-42): the CSV export fails on a column named "Total (USD)" with "invalid column name". The same message then lists "Total (USD)" under "Available columns". The user gets a contradiction. Done when: the error lists only columns the check accepts, or the export of "Total (USD)" works.\n'
        '\n'
        'Facts measured against the real service reports.example.test: the bare name in the query gives "syntax error". The quoted name "Total (USD)" gives 120 rows. An export run from this branch loaded 120 rows, equal to a direct count query. The same call on `main` fails.\n'
        '\n'
        'Ranking of what matters, most important first (check it against the diff):\n'
        '1. `build_query` in src/export/csv.py: the column check now accepts any name the schema lists, and `quote` puts a non-identifier name in double quotes.\n'
        '2. Names with a `"` are dropped from the known set, so they are refused and not listed.\n'
        '3. Without a schema, only a bare identifier is accepted, as before.\n'
        '4. Tests in tests/export/test_csv.py.\n'
        '\n'
        'Last line, verbatim: `Issue: Fixes ABC-42`\n'
        '\n'
        'Untested: no deployed instance ran it. Only the example service was checked for the quoted form.\n'
        'Visuals: none needed. Before/after merge: Nothing.\n'
        '\n'
        'Summary: at most four sentences. Context: one paragraph. Walkthrough: short bullets, one line each, most important first. Blast radius: what breaks if this is wrong, and what nobody tested.\n'
        '\n'
        'Writing rules: at most 20 words and one idea per sentence. Active voice. Simple present for what the change does, simple past for what happened. One word for one thing. Keep articles. Lists for steps and three or more parallel items. Facts, not reasoning or history. Say what nobody tested. Budget 300 words, lists and tables excluded.\n'
        '\n'
        'Run the repo description checker on the draft and fix until it prints "ok". Final message: the draft path.'
    )
    SCRATCH = "/private/tmp/claude-501/-home-user-repo/00000000-0000-0000-0000-000000000000/scratchpad"

    def test_code_write_in_the_scratchpad_needs_no_tdd(self):
        for path in [self.SCRATCH + "/probe_starea.py", "/tmp/claude-501/p/s1/scratchpad/sub/probe.py"]:
            with self.subTest(path=path):
                out = self.run_hook("PreToolUse", tool_name="Write", tool_input={"file_path": path})
                self.assertEqual(out, {})

    def test_scratchpad_writes_do_not_count_toward_sdd(self):
        self.load("superpowers:test-driven-development")
        for path in [self.SCRATCH + "/a.py", self.SCRATCH + "/b.py", self.SCRATCH + "/c.py", "/tmp/p/a.py", "/tmp/p/b.py"]:
            with self.subTest(path=path):
                self.assertIsNone(self.decision(self.edit(path)))

    def test_paths_that_only_look_like_the_scratchpad_keep_tdd(self):
        for path in ["/Users/x/repo/scratchpad/probe.py", "/tmp/scratchpad/probe.py",
                     "/private/tmp/claude-501/p/s1/notscratchpad/a.py", "/private/tmp/claude-501/scratchpad/a.py",
                     self.SCRATCH + "/../../../../../Users/x/repo/a.py"]:
            with self.subTest(path=path):
                self.setUp()
                self.assertIn(TDD, self.reason(self.edit(path)))

    def test_brief_whose_only_write_is_a_scratchpad_file_passes(self):
        self.assertEqual(self.agent(None, prompt=self.PR_BODY_BRIEF), {})

    def test_pr_brief_with_branch_name_commit_noun_and_template_input_passes(self):
        draft = self.SCRATCH + "/pr-body.md"
        for prompt in [
            "Write the PR description for the branch `fix/x` in the git worktree "
            "`/home/user/repo/.worktrees/x-context`. See the change with `git -C "
            "/home/user/repo/.worktrees/x-context show HEAD` (one commit, read its message). "
            f"Write the result to `{draft}`.",
            "Write the description for this branch using `.github/pull_request_template.md` (in the worktree). "
            "Link the lines that carry the change with GitHub blob links for the head commit "
            f"`git -C <worktree> rev-parse HEAD` on repo acme/repo. Write the draft to `{draft}`.",
        ]:
            with self.subTest(prompt=prompt):
                self.setUp()
                self.assertEqual(self.agent("general-purpose", prompt=prompt), {})

    def test_brief_with_edit_verb_in_descriptive_text_passes(self):
        draft = self.SCRATCH + "/pr-body.md"
        for prompt in [f"Write the PR description to {draft}. Explain why the change is needed to fix the bug in the parser.",
                       f"Write the PR description to {draft}. Say how the PR will fix the race.",
                       f"Write the notes to {draft}. Explain why the change is needed to fix the bug in the parser."]:
            with self.subTest(prompt=prompt):
                self.setUp()
                self.assertEqual(self.agent("general-purpose", prompt=prompt), {})

    def test_pr_brief_that_reads_the_commit_message_and_runs_the_checker_passes(self):
        draft = self.SCRATCH + "/pr-body.md"
        prompt = (
            "Write the PR description for the branch `fix/x` in the worktree /home/user/repo/.worktrees/x. "
            f"Do not edit, commit or push anything. Write your result to {draft}.\n"
            "Read the diff and commit message with: `git -C /home/user/repo/.worktrees/x log -1`.\n"
            "Run `python3 /home/user/repo/.worktrees/x/.claude/skills/pr-check/check.py <file>` "
            'and fix until it prints "ok".')
        self.assertEqual(self.agent("general-purpose", prompt=prompt), {})

    def test_pr_brief_that_fixes_each_problem_the_checker_prints_passes(self):
        draft = self.SCRATCH + "/pr-body.md"
        prompt = (
            "Write the PR description for a branch in the repo worktree /home/user/other/.worktrees/x.\n"
            f"Write the draft to {draft}. Run `python3 /home/user/other/.worktrees/x/.claude/skills/"
            "pr-check/check.py <that file>`. Fix each problem it prints and run it again until it "
            'prints "ok".')
        self.assertEqual(self.agent("general-purpose", prompt=prompt), {})

    def test_pr_brief_that_also_fixes_code_or_commits_needs_sdd(self):
        draft = self.SCRATCH + "/pr-body.md"
        for prompt in [f"Write the PR description to {draft}, and commit the fix.",
                       f"Write the PR description to {draft}. Run pytest and fix the failing test.",
                       f"Write the PR description to {draft}. Run check.py, then fix service/app/foo.py."]:
            with self.subTest(prompt=prompt):
                self.setUp()
                self.assertIn(SDD, self.reason(self.agent("general-purpose", prompt=prompt)))

    LOG_BRIEF = ("Write the end-of-task log entries for one finished Claude Code session.\n"
                 "Session transcript (JSONL): /Users/u/.claude/projects/-Users-u-repo/8dd2.jsonl\n"
                 "1. Read /Users/u/.claude/skills/session-log/SKILL.md and /Users/u/.claude/skills/prompt-log/SKILL.md.\n"
                 "2. Append one entry to /Users/u/.claude/skills/session-log/entries.md.\n"
                 "3. Append one prompt-log entry in the file its SKILL.md names.\n"
                 "Do not edit CLAUDE.md, hooks or skills yourself. Do not edit any other file.")

    def test_brief_that_only_writes_claude_log_entries_passes(self):
        self.assertEqual(self.agent("general-purpose", prompt=self.LOG_BRIEF), {})

    def test_log_brief_that_also_edits_code_needs_sdd(self):
        for extra in ["\nAlso fix the regex in /Users/u/.claude/hooks/skill-gate.py.",
                      "\nThen commit the change.",
                      "\nThen fix service/app/foo.py.",
                      "\nImplement the parser in your worktree."]:
            with self.subTest(extra=extra):
                self.setUp()
                self.assertIn(SDD, self.reason(self.agent("general-purpose", prompt=self.LOG_BRIEF + extra)))

    def test_brief_that_only_reads_a_scratchpad_file_needs_sdd(self):
        prompt = f"Read {self.SCRATCH}/task-2-brief.md first and follow it. Your branch: `feat/x`. It must add a section to the docs."
        self.assertIn(SDD, self.reason(self.agent("general-purpose", prompt=prompt)))

    def test_scratchpad_brief_that_also_edits_the_repo_needs_sdd(self):
        draft = self.SCRATCH + "/report.md"
        for prompt in [f"Write the notes to {draft}. Edit service/app/foo.py to add the check.",
                       f"Fix the bug in compiler.py and write the report to {draft}.",
                       f"Write the parser in service/app/parser.py. Write the report to {draft}.",
                       f"Commit the change, then write the report to {draft}.",
                       f"1. Update compiler.py.\n2. Write the report to {draft}.",
                       f"Then, refactor the loader. Write the report to {draft}.",
                       f"Write the report to {draft}; implement the parser change.",
                       f"Write the report to {draft} and commit the change.",
                       f"Work on that branch, one commit per item. Write the report to {draft}.",
                       f"Read {self.SCRATCH}/sdd/review-fixes.md. Do the common rules and the section \"#123\" only, "
                       "on branch feat/x in your own worktree "
                       "/home/user/repo/.worktrees/fix-1. Do not push. Do not dispatch subagents.",
                       f"Write the docs to service/docs/x.md using the template. Write the report to {draft}.",
                       f"Write the report to {draft}. Then fix the loader on the branch `fix/loader`.",
                       f"Read {self.SCRATCH}/task-2-brief.md first and follow it. Fix the loader."]:
            with self.subTest(prompt=prompt):
                self.setUp()
                self.assertIn(SDD, self.reason(self.agent("general-purpose", prompt=prompt)))

    def test_implementer_brief_without_an_edit_verb_needs_sdd(self):
        prompt = (f"Read {self.SCRATCH}/sdd/review-fixes.md. Do the common rules and the section \"#123\" only, "
                  "on branch feat/x in your own worktree "
                  "/home/user/repo/.worktrees/fix-1. Do not push. Do not dispatch subagents.")
        for prompt in [prompt,
                       "You are implementing Task 2.1 (backend registry model) of the stack. Read first, in order: "
                       "1. The contract. 2. Your brief.",
                       "Implementer of Task 2 of a plan in the repo. Do not dispatch subagents. Read first: the "
                       "plan header, \"Review Focus\" 1-3, \"Task 2\".",
                       "You rebase a reviewed query-compiler branch onto main. Read first: the brief.",
                       f"Read {self.SCRATCH}/sdd/restack-brief.md first. It is your full task.",
                       "Read and follow the task brief. Your task: `billing`. Worktree: "
                       "/home/user/repo/.worktrees/feat-y, branch `feat/y`."]:
            with self.subTest(prompt=prompt):
                self.setUp()
                self.assertIn(SDD, self.reason(self.agent("general-purpose", prompt=prompt)))

    def test_reviewer_brief_that_names_a_worktree_passes(self):
        for prompt in [
            "Review one commit in the frontend (worktree /home/user/repo/.worktrees/hp-frontend, "
            "read-only): the diff in the scratchpad.",
            "Scoped review of the latest commits on the branch. Read-only; do not dispatch subagents. "
            "Worktree: /Users/example/other-repo/.claude/worktrees/other-fixes",
            f"Read {self.SCRATCH}/sdd-lab/review.md first and follow it. Task 7. Worktree wt-l7 (branch lab-t7).",
            f"Follow the reviewer instructions in {self.SCRATCH}/sdd/reviewer-template.md exactly. "
            "BRIEF_FILE: task-3-brief.md. WORKTREE: /home/user/repo/.worktrees/x",
            "You are reviewing one task's implementation: spec compliance, then quality. Worktree: wt-l5.",
            "You are the task reviewer for Task 3.1. Brief: the task-3.1 brief in the worktree.",
        ]:
            with self.subTest(prompt=prompt):
                self.setUp()
                self.assertEqual(self.agent("general-purpose", prompt=prompt), {})

    def test_reviewer_named_only_by_the_description_passes(self):
        prompt = "Check commit 4f3e2a1 in the worktree /home/user/repo/.worktrees/hp. List findings with file:line."
        for description in ["Review the y-axis decimal commit", "Re-review the tuning commit"]:
            with self.subTest(description=description):
                self.setUp()
                self.assertEqual(self.agent("general-purpose", prompt=prompt, description=description), {})

    def test_brief_that_hands_over_requirements_or_a_section_needs_sdd(self):
        for prompt in [f"You are agent PAGE. Read this brief first — it is your requirements: "
                       f"{self.SCRATCH}/nav/brief-review-fixes.md . Do the section \"Agent PAGE\" and follow the shared "
                       "rules at the top. Three other agents work in parallel in their own worktrees.",
                       f"Read {self.SCRATCH}/nav/showcase-brief.md first. It is your full task."]:
            with self.subTest(prompt=prompt):
                self.setUp()
                self.assertIn(SDD, self.reason(self.agent("general-purpose", prompt=prompt,
                                                          description="Review fixes: page, painter, canvas")))

    def test_non_implementer_role_with_a_repo_order_needs_sdd(self):
        for description, prompt in [
            ("Review fixes", "Fix the findings in service/app/foo.py and run pytest."),
            ("Write PR description", "Write the PR description to /tmp/x/pr.md, then fix the typo in docs/x.md."),
            ("Screenshots of the panel", "Take the screenshots. Then change the label in Sidebar.svelte so it fits."),
            ("Research the cache", "Research the cache. You must update the cache module to use the new key."),
            ("Browser check", "Write the report to docs/report.md in the repo."),
            ("Review fixes", "Fix:\n1. the label wraps\n2. the menu opens twice"),
        ]:
            with self.subTest(prompt=prompt):
                self.setUp()
                self.assertIn(SDD, self.reason(self.agent("general-purpose", prompt=prompt, description=description)))

    def test_a_brief_that_hands_over_to_a_file_follows_the_file(self):
        brief = os.path.join(tempfile.mkdtemp(), "shots-brief.md")
        with open(brief, "w") as f:
            f.write("Take 4 screenshots of the panel. Save the PNGs to the scratchpad. Do not edit any file.\n")
        prompt = f"Screenshot check. Read and follow the brief at {brief} exactly. Write the captions to the scratchpad."
        self.assertEqual(self.agent("general-purpose", prompt=prompt, description="Screenshot check"), {})
        with open(brief, "a") as f:
            f.write("Then fix the label in web/components/Sidebar.svelte and commit.\n")
        self.setUp()
        self.assertIn(SDD, self.reason(self.agent("general-purpose", prompt=prompt, description="Screenshot check")))
        self.setUp()
        missing = prompt.replace("shots-brief.md", "gone-brief.md")
        self.assertIn(SDD, self.reason(self.agent("general-purpose", prompt=missing, description="Screenshot check")))

    def test_third_inline_code_file_needs_sdd(self):
        self.load("superpowers:test-driven-development")
        self.load("verifying-work")
        for path in ["/tmp/p/a.py", "/tmp/p/test_a.py", "/tmp/p/b.py", "/tmp/p/a.py"]:
            self.assertIsNone(self.decision(self.edit(path)))
        self.assertIn("superpowers:subagent-driven-development", self.reason(self.edit("/tmp/p/c.py")))

    def test_subagent_inline_edits_do_not_count_toward_sdd(self):
        sub = {"agent_id": "a9", "agent_type": "general-purpose"}
        self.load("superpowers:test-driven-development", **sub)
        for path in ["/tmp/p/a.py", "/tmp/p/b.py", "/tmp/p/c.py", "/tmp/p/d.py"]:
            self.assertIsNone(self.decision(self.edit(path, **sub)))

    def test_tools(self):
        out = self.run_hook("PreToolUse", tool_name="mcp__claude-in-chrome__navigate", tool_input={})
        self.assertIn("browser-driving", self.rules(out))

    def test_skill_name_with_plugin_prefix_and_read_of_skill_file_count(self):
        self.load("user:git-hygiene")
        self.assertIsNone(self.decision(self.bash("git add a.py")))
        self.run_hook("PostToolUse", tool_name="Read",
                      tool_input={"file_path": os.path.join(self.CLAUDE_DIR, "skills", "heavy-processes", "SKILL.md")})
        self.assertIsNone(self.decision(self.bash("pytest")))

    SUB = {"agent_id": "a1", "agent_type": "general-purpose"}

    def context(self, out):
        return out.get("hookSpecificOutput", {}).get("additionalContext", "")

    def test_state_is_per_agent(self):
        self.load("git-hygiene")
        out = self.bash("git commit -m x", **self.SUB)
        self.assertIsNone(self.decision(out))
        self.assertIn("Never `git add -A <dir>`", self.context(out))

    def test_subagent_first_gated_call_passes_with_the_skill_description(self):
        out = self.bash("git commit -m x", **self.SUB)
        self.assertIsNone(self.decision(out))
        self.assertIn("Never `git add -A <dir>`", self.context(out))
        self.assertEqual(self.bash("git commit -m y", **self.SUB), {})

    def test_subagent_hint_covers_plugin_skills(self):
        out = self.edit("/tmp/p/app.py", **self.SUB)
        self.assertIsNone(self.decision(out))
        self.assertIn("Use when implementing any feature or bugfix", self.context(out))

    def test_subagent_hard_blocks_still_deny(self):
        self.assertEqual(self.decision(self.bash("gh pr merge 12", **self.SUB)), "deny")

    def test_main_thread_still_denies_first(self):
        self.assertEqual(self.decision(self.bash("pkill next")), "deny")

    def test_work_files_in_a_scratchpad_are_not_findings_documents(self):
        tmp = os.environ.get("TMPDIR") or tempfile.gettempdir()
        for path in ["/private/tmp/claude-501/x/scratchpad/task-1-report.md",
                     "/tmp/claude-501/x/scratchpad/task-1-brief.md",
                     os.path.join(tmp, "work/task-2-report.md"),
                     "/tmp/proj/.superpowers/sdd/task-3-brief.md"]:
            with self.subTest(path=path):
                self.setUp()
                self.assertEqual(self.run_hook("PreToolUse", tool_name="Write", tool_input={"file_path": path}), {})

    def test_other_report_files_keep_the_findings_gate(self):
        for path in ["/Users/x/repo/docs/analysis-report.md", "/tmp/scratch/task-1-report.md",
                     "/tmp/claude-501/x/analysis.md", "/Users/x/repo/docs/task-1-report.md"]:
            with self.subTest(path=path):
                self.setUp()
                out = self.run_hook("PreToolUse", tool_name="Write", tool_input={"file_path": path})
                self.assertIn("findings-documents", self.rules(out))

    def test_agents_without_skill_tool_are_not_gated(self):
        self.assertEqual(self.bash("pytest", agent_id="a2", agent_type="Explore"), {})

    def test_ungated_agents_still_hit_hard_blocks(self):
        for kw in ({"agent_id": "a3", "agent_type": "code-reviewer"}, {"agent_id": "a4"}):
            with self.subTest(kw=kw):
                self.assertEqual(self.decision(self.bash("gh pr merge 5", **kw)), "deny")
                self.assertEqual(self.bash("git status", **kw), {})

    def test_ungated_agents_get_no_skill_hint(self):
        self.assertEqual(self.bash("git commit -m x", agent_id="a3", agent_type="code-reviewer"), {})

    def test_work_file_path_is_normalised_before_the_prefix_check(self):
        path = "/tmp/claude-x/../../home/user/repo/docs/foo-report.md"
        out = self.run_hook("PreToolUse", tool_name="Write", tool_input={"file_path": path})
        self.assertIn("findings-documents", self.rules(out))

    def test_prompt_hints(self):
        def prompt(text):
            out = self.run_hook("UserPromptSubmit", prompt=text)
            return out.get("hookSpecificOutput", {}).get("additionalContext", "")
        self.assertIn("regressions", prompt("the export used to work yesterday"))
        self.assertIn("mistakes-log", prompt("this is wrong, the count is off"))
        self.assertIn("review-feedback", prompt("address the reviewer comments on #12"))
        self.assertEqual(prompt("add a theme toggle to the sidebar"), "")

    def hint(self, text):
        out = self.run_hook("UserPromptSubmit", prompt=text)
        return out.get("hookSpecificOutput", {}).get("additionalContext", "")

    def test_hint_word_inside_pasted_block_is_ignored(self):
        text = 'add a toggle <pasted_content id="0e1c">this is wrong and a bug</pasted_content id="0e1c">'
        self.assertEqual(self.hint(text), "")

    def test_hint_word_outside_pasted_block_still_fires(self):
        text = 'this is wrong\n<pasted_content id="a1">all fine here</pasted_content id="a1">'
        self.assertIn("mistakes-log", self.hint(text))

    def test_two_pasted_blocks_and_closing_tag_without_id(self):
        text = ('<pasted_content id="a1">a bug\nacross lines</pasted_content id="a1"> add a toggle '
                '<pasted_content id="b2">broken and wrong</pasted_content>')
        self.assertEqual(self.hint(text), "")

    def test_prompt_meta_records_counts_without_text(self):
        text = 'add a toggle <pasted_content id="a1">zebrafish</pasted_content id="a1"> <pasted_content id="b2">x</pasted_content>'
        self.hint(text)
        with open(os.path.join(self.state, "last-prompt-meta.json")) as f:
            raw = f.read()
        self.assertEqual(json.loads(raw), {"length": len(text), "pasted_blocks": 2})
        self.assertNotIn("zebrafish", raw)
        self.assertNotIn("toggle", raw)

    def test_unwritable_state_dir_still_emits_hint(self):
        blocker = os.path.join(self.state, "file")
        open(blocker, "w").close()
        self.state = os.path.join(blocker, "sub")
        self.assertIn("mistakes-log", self.hint("this is wrong"))

    def test_hint_word_inside_agent_message_is_ignored(self):
        text = '<agent-message from="a346fb88d582b70f1">[Subagent hand-back]\nthis is wrong, a bug</agent-message>'
        self.assertEqual(self.hint(text), "")
        self.assertIn("mistakes-log", self.hint(text + " this is wrong"))
        with open(os.path.join(self.state, "last-prompt-meta.json")) as f:
            self.assertEqual(json.load(f)["pasted_blocks"], 0)

    def merge(self, command, prs, stacks=None):
        fixture = os.path.join(self.state, "gh.json")
        with open(fixture, "w") as f:
            json.dump({"prs": prs, "stacks": stacks or {}}, f)
        self.load("pull-requests")
        payload = {"hook_event_name": "PreToolUse", "session_id": "s1", "cwd": REPO,
                   "tool_name": "Bash", "tool_input": {"command": command}}
        env = {**os.environ, "HOME": FAKE_HOME, "SKILL_GATE_STATE": self.state, "SKILL_GATE_GH_FIXTURE": fixture}
        out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True, env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout) if out.stdout.strip() else {}

    LOST = {"title": "feat(query): x [skip deploy]", "commits": ["feat(query): x"]}
    KEPT = {"title": "feat(query): x [skip deploy]", "commits": ["feat(query): x [skip deploy]"]}

    def test_a_single_commit_without_the_title_marker_blocks_the_merge(self):
        out = self.merge("gh pr merge 12 --squash", {"12": self.LOST})
        self.assertEqual(self.decision(out), "deny")
        self.assertIn("#12", self.reason(out))
        self.assertIn("commit subject", self.reason(out))

    def test_a_single_commit_with_the_marker_merges(self):
        self.assertIsNone(self.decision(self.merge("gh pr merge 12 --squash", {"12": self.KEPT})))

    def test_two_commits_take_the_title_and_merge(self):
        pr = {"title": "feat(query): x [skip deploy]", "commits": ["a", "b"]}
        self.assertIsNone(self.decision(self.merge("gh pr merge 12 --squash", {"12": pr})))

    def test_a_subject_github_cut_short_is_read_whole(self):
        spec = importlib.util.spec_from_file_location("skill_gate", HOOK)
        gate = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gate)
        commit = {"messageHeadline": "fix(api): give the total of each order when two discount codes are combin\u2026",
                  "messageBody": "\u2026ed [skip deploy]\n\nBody."}
        self.assertEqual(gate.commit_subject(commit),
                         "fix(api): give the total of each order when two discount codes are combined "
                         "[skip deploy]")
        self.assertEqual(gate.commit_subject({"messageHeadline": "feat: x", "messageBody": "\u2026not a tail"}),
                         "feat: x")

    def test_a_title_without_the_marker_merges(self):
        pr = {"title": "feat(query): x", "commits": ["feat(query): x"]}
        self.assertIsNone(self.decision(self.merge("gh pr merge 12 --squash", {"12": pr})))

    def test_a_stack_merge_checks_every_member(self):
        prs = {"20": self.KEPT, "21": self.LOST, "22": self.KEPT}
        out = self.merge("gh stack merge 22 --squash --yes", prs, {"22": [20, 21, 22]})
        self.assertEqual(self.decision(out), "deny")
        self.assertIn("#21", self.reason(out))
        self.assertNotIn("#20", self.reason(out))

    def test_a_stack_merge_by_stack_number_checks_every_member(self):
        prs = {"20": self.KEPT, "21": self.LOST, "22": self.KEPT}
        out = self.merge("gh stack merge 30 --squash --yes 2>&1 | tail -15", prs, {"30": [20, 21, 22]})
        self.assertEqual(self.decision(out), "deny")
        self.assertIn("#21", self.reason(out))

    def test_a_36_pr_stack_on_slow_github_is_checked_whole_within_the_hook_limit(self):
        """Stack #2495–#2508 (36 PRs): one gh call per PR ran past the 10 s hook limit, and the query read 30."""
        bin_dir = tempfile.mkdtemp()
        fake = os.path.join(bin_dir, "gh")
        with open(fake, "w") as f:
            f.write(f"#!{sys.executable}\n" + textwrap.dedent('''
                import json, re, sys, time
                args = sys.argv[1:]
                time.sleep(1)
                prs = [{"number": n, "url": f"https://github.com/o/r/pull/{n}",
                        "title": f"feat: pr {n} [skip deploy]",
                        "subject": f"feat: pr {n}" + ("" if n == 136 else " [skip deploy]")} for n in range(101, 137)]
                def commits(p):
                    return {"nodes": [{"commit": {"messageHeadline": p["subject"], "messageBody": ""}}]}
                if args[:2] == ["pr", "view"]:
                    p = prs[int(args[2]) - 101]
                    print(json.dumps({"title": p["title"], "url": p["url"],
                                      "commits": [{"messageHeadline": p["subject"], "messageBody": ""}]}))
                elif args[:2] == ["api", "graphql"]:
                    query = next(a for a in args if a.startswith("query="))
                    first = int(re.search(r"entries\\(first:(\\d+)\\)", query).group(1))
                    nodes = [{"pullRequest": {"number": p["number"], "title": p["title"], "commits": commits(p)}}
                             for p in prs[:first]]
                    print(json.dumps({"data": {"repository": {"pullRequest": {"stack": {"entries": {"nodes": nodes}}}}}}))
                else:
                    sys.exit(1)
                '''))
        os.chmod(fake, 0o755)
        self.load("pull-requests")
        payload = {"hook_event_name": "PreToolUse", "session_id": "s1", "cwd": tempfile.mkdtemp(),
                   "tool_name": "Bash", "tool_input": {"command": "gh stack merge 136 --squash --yes"}}
        env = {**os.environ, "HOME": FAKE_HOME, "SKILL_GATE_STATE": self.state, "PATH": bin_dir + os.pathsep + os.environ["PATH"]}
        env.pop("SKILL_GATE_GH_FIXTURE", None)
        out = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True,
                             env=env, timeout=10)
        self.assertEqual(out.returncode, 0, out.stderr)
        result = json.loads(out.stdout)
        self.assertEqual(self.decision(result), "deny")
        self.assertIn("#136", self.reason(result))

    def test_an_unresolved_merge_warns_and_passes(self):
        out = self.merge("gh stack merge 1870 --squash --yes", {})
        self.assertIsNone(self.decision(out))
        self.assertIn("[skip deploy]", out["hookSpecificOutput"]["additionalContext"])

    def test_bad_input_is_silent(self):
        env = {**os.environ, "HOME": FAKE_HOME, "SKILL_GATE_STATE": self.state}
        out = subprocess.run([sys.executable, HOOK], input="not json", capture_output=True, text=True, env=env)
        self.assertEqual((out.returncode, out.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main()
