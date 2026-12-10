"""Tests for git_context.sh. They use real temporary git repos."""
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).with_name("git_context.sh")


def git(cwd, *args):
    return subprocess.run(
        ["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        check=True, capture_output=True, text=True,
    ).stdout


def commit(repo, name, text="x\n", msg=None):
    (repo / name).write_text(text)
    git(repo, "add", name)
    git(repo, "commit", "-m", msg or f"add {name}")


def run(repo, *args):
    return subprocess.run(
        ["bash", str(SCRIPT), "-C", str(repo), *args], capture_output=True, text=True
    )


def section(out, title):
    """Return the text between one '== title ==' header and the next header."""
    head = f"== {title} =="
    assert head in out, f"missing {head}"
    return out.split(head, 1)[1].split("\n== ", 1)[0]


@pytest.fixture
def repo(tmp_path):
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(bare)], check=True, capture_output=True)
    r = tmp_path / "work"
    subprocess.run(["git", "init", "-b", "main", str(r)], check=True, capture_output=True)
    commit(r, "a.txt", "one\n", "first")
    git(r, "remote", "add", "origin", str(bare))
    git(r, "push", "origin", "main")
    git(r, "checkout", "-b", "feature")
    commit(r, "b.txt", "two\n", "second")
    return r


@pytest.fixture
def no_origin(tmp_path):
    r = tmp_path / "solo"
    subprocess.run(["git", "init", "-b", "main", str(r)], check=True, capture_output=True)
    commit(r, "a.txt", "one\n", "first")
    return r


def test_no_commits_since_base_prints_none(repo):
    git(repo, "checkout", "main")
    out = run(repo).stdout
    assert section(out, "commits since base").strip() == "(none)"
    assert section(out, "committed diff stat").strip() == "(none)"


def test_base_from_origin_main(repo):
    p = run(repo)
    assert p.returncode == 0, p.stderr
    sha = git(repo, "rev-parse", "--short", "origin/main").strip()
    assert f"== base: origin/main {sha} ==" in p.stdout
    commits = section(p.stdout, "commits since base")
    assert "second" in commits and "first" not in commits
    assert "b.txt" in section(p.stdout, "committed diff stat")


def test_explicit_base(repo):
    git(repo, "branch", "other", "HEAD~1")
    p = run(repo, "--base", "other")
    assert "== base: other " in p.stdout
    assert p.returncode == 0


def test_no_origin_means_no_base(no_origin):
    p = run(no_origin)
    assert "== base: none ==" in p.stdout
    assert "first" in section(p.stdout, "commits since base")
    assert "== committed diff stat ==" not in p.stdout
    assert p.returncode == 0


def test_staged_and_unstaged(repo):
    (repo / "b.txt").write_text("changed\n")
    (repo / "c.txt").write_text("new\n")
    git(repo, "add", "c.txt")
    out = run(repo).stdout
    staged = section(out, "staged diff stat")
    unstaged = section(out, "unstaged diff stat")
    assert "c.txt" in staged and "b.txt" not in staged
    assert "b.txt" in unstaged and "c.txt" not in unstaged


def test_clean_tree_prints_none(repo):
    out = run(repo).stdout
    assert section(out, "staged diff stat").strip() == "(none)"
    assert section(out, "unstaged diff stat").strip() == "(none)"


def test_n_cap(repo):
    for i in range(4):
        commit(repo, f"f{i}.txt")
    p = run(repo, "-n", "2")
    commits = section(p.stdout, "commits since base")
    assert "(3 more not shown)" in commits
    shown = [l for l in commits.splitlines() if l and not l.startswith("(")]
    assert len(shown) == 2


def test_diff_flag(repo):
    (repo / "b.txt").write_text("changed line\n")
    out = run(repo, "--diff").stdout
    assert "+two" in section(out, "committed diff")
    assert "== staged diff ==" in out
    assert "+changed line" in section(out, "unstaged diff")
    assert "== committed diff ==" not in run(repo).stdout


def test_not_a_repo(tmp_path):
    p = run(tmp_path)
    assert p.returncode == 2
    assert len((p.stdout + p.stderr).strip().splitlines()) == 1


def test_bad_base(repo):
    p = run(repo, "--base", "nope-ref")
    assert p.returncode == 1
    assert "!! " in p.stdout and "failed (exit" in p.stdout
    assert "== status ==" in p.stdout and "== staged diff stat ==" in p.stdout


def test_read_only(repo):
    (repo / "b.txt").write_text("changed\n")
    (repo / "u.txt").write_text("u\n")
    git(repo, "add", "b.txt")

    def snapshot():
        return (git(repo, "status", "--porcelain"), (repo / ".git" / "index").read_bytes())

    before = snapshot()
    run(repo, "--diff")
    assert before == snapshot()
