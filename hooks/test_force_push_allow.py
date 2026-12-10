import json
import os
import subprocess
import sys
import tempfile
import unittest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "force_push_allow.py")
ME = "me@example.com"


def run(command, cwd):
    payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd}
    return subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True,
                          env={**os.environ, "FORCE_PUSH_PROTECTED": "dev-main"})


def git(*args, email=ME):
    subprocess.run(["git", "-c", "user.name=t", "-c", f"user.email={email}", *args],
                   check=True, capture_output=True)


class ForcePushAllow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        base = cls.tmp.name
        cls.remote = os.path.join(base, "remote.git")
        cls.repo = os.path.join(base, "work")
        cls.main_repo = os.path.join(base, "on_main")
        git("init", "-q", "--bare", "-b", "main", cls.remote)
        git("clone", "-q", cls.remote, cls.repo)
        git("-C", cls.repo, "config", "user.email", ME)
        git("-C", cls.repo, "commit", "-q", "--allow-empty", "-m", "init")
        for branch in ("main", "production", "tenant_a/main", "mine"):
            git("-C", cls.repo, "push", "-q", "origin", f"HEAD:refs/heads/{branch}")
        git("-C", cls.repo, "checkout", "-q", "-b", "teammate")
        git("-C", cls.repo, "commit", "-q", "--allow-empty", "-m", "theirs", email="other@example.com")
        git("-C", cls.repo, "push", "-q", "origin", "teammate")
        git("-C", cls.repo, "tag", "v1")
        git("-C", cls.repo, "push", "-q", "origin", "v1")
        git("-C", cls.repo, "checkout", "-q", "-b", "feature/x")
        git("-C", cls.repo, "fetch", "-q", "origin")
        git("clone", "-q", "-b", "main", cls.remote, cls.main_repo)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def allowed(self, command, cwd=None):
        out = run(command, cwd or self.repo)
        self.assertEqual(out.returncode, 0, out.stderr)
        if not out.stdout:
            return False
        output = json.loads(out.stdout)["hookSpecificOutput"]
        self.assertEqual(output["hookEventName"], "PreToolUse")
        return output["permissionDecision"] == "allow"

    def assertNoDecision(self, *commands, cwd=None):
        for command in commands:
            self.assertFalse(self.allowed(command, cwd), command)

    def test_remote_only_resolves_current_branch(self):
        self.assertTrue(self.allowed("git push --force-with-lease origin"))

    def test_no_remote_gets_no_decision(self):
        self.assertNoDecision("git push --force-with-lease")

    def test_url_remote_gets_no_decision(self):
        self.assertNoDecision("git push --force-with-lease https://example.com/r.git stack/top")

    def test_current_branch_main_gets_no_decision(self):
        self.assertNoDecision("git push --force-with-lease origin", cwd=self.main_repo)

    def test_dash_c_resolves_branch_in_that_dir(self):
        self.assertTrue(self.allowed(f"git -C {self.repo} push --force-with-lease origin", self.main_repo))
        self.assertNoDecision(f"git -C {self.main_repo} push --force-with-lease origin")

    def test_relative_dash_c_joins_cwd(self):
        self.assertTrue(self.allowed("git -C work push --force-with-lease origin", os.path.dirname(self.repo)))

    def test_lease_with_ref_is_allowed(self):
        self.assertTrue(self.allowed("git push --force-with-lease=feature/x:abc123 origin feature/x"))
        self.assertTrue(self.allowed("git push --force-with-lease=feature/x origin feature/x"))

    def test_lease_ref_obeys_name_rule(self):
        self.assertNoDecision("git push --force-with-lease=heads/main origin feature/x",
                              "git push --force-with-lease=feature/x:notasha origin feature/x")

    def test_named_branch_is_allowed(self):
        self.assertTrue(self.allowed("git push --force-with-lease origin stack/top"))

    def test_upstream_flags_are_allowed(self):
        self.assertTrue(self.allowed("git push -u --force-with-lease origin stack/top"))
        self.assertTrue(self.allowed("git push --set-upstream --force-with-lease origin stack/top"))

    def test_refspec_checks_dst(self):
        self.assertTrue(self.allowed("git push --force-with-lease origin HEAD:stack/top"))
        self.assertTrue(self.allowed("git push --force-with-lease origin main:stack/top"))

    def test_protected_dst_gets_no_decision(self):
        for dst in ("main", "production", "refs/heads/main", "HEAD:main", "x:production", "x:refs/heads/main",
                    ":main", "HEAD:refs/heads/stack/top"):
            self.assertNoDecision(f"git push --force-with-lease origin {dst}")

    def test_shared_base_branch_gets_no_decision(self):
        self.assertNoDecision("git push --force-with-lease origin HEAD:dev-main",
                              "git push --force-with-lease origin x:refs/heads/dev-main")

    def test_one_protected_target_among_several(self):
        self.assertNoDecision("git push --force-with-lease origin a b:main")

    def test_c1_dwim_heads_prefix_gets_no_decision(self):
        self.assertNoDecision("git push --force-with-lease origin feature:heads/main",
                              "git push --force-with-lease origin heads/main",
                              "git push --force-with-lease origin feature:remotes/origin/x")

    def test_c2_shell_expansion_gets_no_decision(self):
        self.assertNoDecision("git push --force-with-lease origin ${X:-main}",
                              "git push --force-with-lease origin {feature,main}",
                              "git push --force-with-lease origin $'main'",
                              'git push --force-with-lease origin "$X"',
                              "git push --force-with-lease origin $X",
                              "git push --force-with-lease origin ma?n",
                              "git push --force-with-lease origin ma[i]n",
                              "git push --force-with-lease origin ~/x",
                              "git push --force-with-lease origin a\\ b",
                              "git push --force-with-lease origin 'stack/top'",
                              "git push --force-with-lease origin stack/top\tmain")

    def test_c3_wildcard_refspec_gets_no_decision(self):
        self.assertNoDecision("git push --force-with-lease origin 'refs/heads/*'",
                              "git push --force-with-lease origin 'refs/heads/*:refs/heads/*'",
                              "git push --force-with-lease origin refs/heads/*")

    def test_i1_at_alias_gets_no_decision(self):
        self.assertNoDecision("git push --force-with-lease origin @", cwd=self.main_repo)
        self.assertNoDecision("git push --force-with-lease origin @:stack/top")

    def test_i2_mirror_main_gets_no_decision(self):
        self.assertNoDecision("git push --force-with-lease origin HEAD:tenant_a/main",
                              "git push --force-with-lease origin tenant_a/production")

    def test_i2_teammate_branch_gets_no_decision(self):
        self.assertNoDecision("git push --force-with-lease origin teammate",
                              "git push --force-with-lease origin HEAD:teammate")

    def test_own_branch_on_remote_is_allowed(self):
        self.assertTrue(self.allowed("git push --force-with-lease origin HEAD:mine"))

    def test_i3_tags_get_no_decision(self):
        self.assertNoDecision("git push --force-with-lease origin --tags",
                              "git push --force-with-lease --follow-tags origin stack/top",
                              "git push --force-with-lease origin feature:refs/tags/v1",
                              "git push --force-with-lease origin feature/x:tags/v1",
                              "git push --force-with-lease origin v1",
                              "git push --force-with-lease origin HEAD:v1",
                              "git push --force-with-lease origin v1:newtag",
                              "git push --force-with-lease origin refs/tags/v1:newtag")

    def test_other_options_get_no_decision(self):
        for option in ("--all", "--mirror", "--delete", "-d", "--prune", "--repo=origin", "-o x", "--force",
                       "-f", "--force-if-includes", "--no-verify", "-fu", "-uf", "--dry-run", "--"):
            self.assertNoDecision(f"git push --force-with-lease {option} origin stack/top")

    def test_config_and_env_prefix_get_no_decision(self):
        self.assertNoDecision("git -c push.default=matching push --force-with-lease origin",
                              "GIT_DIR=/x git push --force-with-lease origin stack/top",
                              "env git push --force-with-lease origin stack/top")

    def test_push_default_other_than_simple_gets_no_decision(self):
        git("-C", self.repo, "config", "push.default", "upstream")
        try:
            self.assertNoDecision("git push --force-with-lease origin")
            self.assertTrue(self.allowed("git push --force-with-lease origin stack/top"))
        finally:
            git("-C", self.repo, "config", "--unset", "push.default")

    def test_empty_dst_gets_no_decision(self):
        self.assertNoDecision("git push --force-with-lease origin :stack/top",
                              "git push --force-with-lease origin stack/top:",
                              "git push --force-with-lease origin :")

    def test_plain_force_gets_no_decision(self):
        self.assertNoDecision("git push --force origin stack/top", "git push -f origin stack/top",
                              "git push -fu origin stack/top")

    def test_plus_refspec_gets_no_decision(self):
        self.assertNoDecision("git push --force-with-lease origin +stack/top",
                              "git push --force-with-lease origin +HEAD:stack/top")

    def test_chain_gets_no_decision(self):
        self.assertNoDecision("git push --force-with-lease origin a && git push --force origin main",
                              "git push --force-with-lease origin a; echo hi",
                              "git push --force-with-lease origin a | cat",
                              "git push --force-with-lease origin a\ngit push --force origin main",
                              "git push --force-with-lease origin $(echo main)",
                              "git push --force-with-lease origin `echo main`")

    def test_unparseable_gets_no_decision(self):
        self.assertNoDecision('git push --force-with-lease origin "a')

    def test_not_a_lease_push_gets_no_decision(self):
        self.assertNoDecision("git push origin stack/top", "git status", "echo git push --force-with-lease origin")

    def test_unresolvable_branch_gets_no_decision(self):
        self.assertNoDecision("git push --force-with-lease origin", cwd="/nonexistent-dir")
        self.assertNoDecision("git push --force-with-lease origin stack/top", cwd="/nonexistent-dir")

    def test_bad_stdin_gets_nothing(self):
        out = subprocess.run([sys.executable, HOOK], input="nope", capture_output=True, text=True)
        self.assertEqual((out.returncode, out.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main()
