import json
import os
import subprocess
import sys

import pytest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "project_notes.py")


def note(root, body="Body text.\n"):
    head = f"---\nroot: {root}\n---\n" if root is not None else "---\nname: x\n---\n"
    return head + body


def run(cwd, notes_dir, stdin=None, source="startup"):
    env = dict(os.environ)
    if notes_dir is not None:
        env["PROJECT_NOTES_DIR"] = str(notes_dir)
    data = json.dumps({"cwd": str(cwd), "source": source}) if stdin is None else stdin
    return subprocess.run([sys.executable, HOOK], input=data, capture_output=True, text=True, env=env)


def context(result):
    assert result.returncode == 0
    return json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]


@pytest.fixture
def tree(tmp_path):
    notes = tmp_path / "notes"
    notes.mkdir()
    proj = tmp_path / "repo"
    (proj / ".worktrees" / "foo" / "backend").mkdir(parents=True)
    (tmp_path / "repo2").mkdir()
    return tmp_path, notes, proj


def test_cwd_equal_to_root_loads_body(tree):
    tmp, notes, proj = tree
    (notes / "repo.md").write_text(note(proj))
    out = run(proj, notes)
    parsed = json.loads(out.stdout)["hookSpecificOutput"]
    assert parsed["hookEventName"] == "SessionStart"
    assert parsed["additionalContext"].startswith("Project notes from ~/.claude/project-notes/repo.md:\n")
    assert "Body text." in parsed["additionalContext"]
    assert "root:" not in parsed["additionalContext"]


def test_worktree_subpath_matches(tree):
    tmp, notes, proj = tree
    (notes / "repo.md").write_text(note(proj))
    assert "Body text." in context(run(proj / ".worktrees" / "foo" / "backend", notes))


def test_near_miss_sibling_does_not_match(tree):
    tmp, notes, proj = tree
    (notes / "repo.md").write_text(note(proj))
    out = run(tmp / "repo2", notes)
    assert out.stdout == ""
    assert out.returncode == 0


def test_symlinked_cwd_matches(tree):
    tmp, notes, proj = tree
    (notes / "repo.md").write_text(note(proj))
    link = tmp / "link"
    link.symlink_to(proj / ".worktrees")
    assert "Body text." in context(run(link / "foo", notes))


def test_symlinked_root_matches(tree):
    tmp, notes, proj = tree
    link = tmp / "rootlink"
    link.symlink_to(proj)
    (notes / "repo.md").write_text(note(link))
    assert "Body text." in context(run(proj, notes))


def test_tilde_in_root_is_expanded(tree):
    tmp, notes, proj = tree
    (notes / "home.md").write_text(note("~"))
    assert "Body text." in context(run(os.path.expanduser("~"), notes))


def test_several_files_join_in_name_order(tree):
    tmp, notes, proj = tree
    (notes / "b.md").write_text(note(proj, "Second.\n"))
    (notes / "a.md").write_text(note(proj, "First.\n"))
    text = context(run(proj, notes))
    assert text.index("a.md:") < text.index("First.") < text.index("b.md:") < text.index("Second.")


def test_only_matching_files_load(tree):
    tmp, notes, proj = tree
    (notes / "a.md").write_text(note(tmp / "repo2", "Other.\n"))
    (notes / "b.md").write_text(note(proj, "Mine.\n"))
    text = context(run(proj, notes))
    assert "Mine." in text and "Other." not in text


def test_file_without_root_is_ignored(tree):
    tmp, notes, proj = tree
    (notes / "a.md").write_text(note(None))
    (notes / "b.md").write_text("no frontmatter at all\n")
    out = run(proj, notes)
    assert out.stdout == "" and out.returncode == 0


def test_non_md_files_are_ignored(tree):
    tmp, notes, proj = tree
    (notes / "a.txt").write_text(note(proj))
    assert run(proj, notes).stdout == ""


def test_missing_dir_prints_nothing(tree):
    tmp, notes, proj = tree
    out = run(proj, tmp / "nope")
    assert out.stdout == "" and out.returncode == 0


@pytest.mark.parametrize("stdin", ["", "not json", "[]", "{}", '{"cwd": 5}', '{"cwd": ""}'])
def test_bad_stdin_prints_nothing(tree, stdin):
    tmp, notes, proj = tree
    (notes / "repo.md").write_text(note(proj))
    out = run(proj, notes, stdin=stdin)
    assert out.stdout == "" and out.returncode == 0


@pytest.mark.parametrize("source", ["startup", "resume", "clear", "compact"])
def test_runs_on_every_source(tree, source):
    tmp, notes, proj = tree
    (notes / "repo.md").write_text(note(proj))
    assert "Body text." in context(run(proj, notes, source=source))
