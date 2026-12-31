from pathlib import Path

import pytest
from conftest import Project

from sdlc_gate.gitrepo import Change, GitError


def test_changes_cover_add_edit_delete_and_rename(project: Project) -> None:
    text = "".join(f"줄 {number}\n" for number in range(20))
    base = project.commit({"edit.txt": "1\n", "gone.txt": "2\n", "old name.txt": text})
    head = project.commit(
        {"edit.txt": "2\n", "gone.txt": None, "old name.txt": None, "새 이름.txt": text, "add": "x"}
    )

    assert set(project.repo.changes(base, head)) == {
        Change("edit.txt", "edit.txt"),
        Change("gone.txt", None),
        Change("old name.txt", "새 이름.txt"),
        Change(None, "add"),
    }


def test_added_lines_are_numbered_in_the_new_file(project: Project) -> None:
    base = project.commit({"a.py": "1\n2\n3\n4\n"})
    head = project.commit({"a.py": "1\nnew\n3\n4\nlast\nlast2\n"})

    assert project.repo.added_lines(base, head, Change("a.py", "a.py")) == {2, 5, 6}


def test_attributes_cannot_hide_changes(project: Project) -> None:
    base = project.commit({"a.py": "1\n"})
    head = project.commit({"a.py": "1\n2\n", ".gitattributes": "a.py binary export-ignore\n"})

    assert project.repo.added_lines(base, head, Change("a.py", "a.py")) == {2}
    folder = project.folder.parent / "out"
    project.repo.tree(head).extract(folder)
    assert (folder / "a.py").read_text() == "1\n2\n"


def test_tree_reads_files_and_lines(project: Project, tmp_path: Path) -> None:
    head = project.commit({"폴더/a b.py": "첫 줄\n둘째\x0c 줄\n셋째 줄\n"})
    tree = project.repo.tree(head)

    assert tree.files == ["폴더/a b.py"]
    assert tree.text("폴더/a b.py", 3, 3) == "셋째 줄"
    assert tree.text("폴더/a b.py", 9, 9) == ""
    assert tree.read("없음") is None


def test_references_are_listed_apart(project: Project) -> None:
    commit = project.commit({"a": "1"})
    project.git("update-index", "--add", "--cacheinfo", f"160000,{commit},vendor/lib")
    project.git("commit", "--quiet", "--message", "submodule")
    (project.folder / "link").symlink_to("a")
    project.git("add", "link")
    project.git("commit", "--quiet", "--message", "link")

    tree = project.repo.tree(project.git("rev-parse", "HEAD"))
    assert (tree.files, tree.references) == (["a", "link"], ["link", "vendor/lib"])


def test_ancestry_and_unknown_refs(project: Project) -> None:
    first = project.commit({"a": "1"})
    second = project.commit({"a": "2"})

    assert project.repo.contains(second, first)
    assert not project.repo.contains(first, second)
    with pytest.raises(GitError):
        project.repo.commit("--help")


def test_removed_lines_are_counted(project: Project) -> None:
    base = project.commit({"a.py": "1\n2\n3\n4\n", "gone.py": "1\n2\n"})
    head = project.commit({"a.py": "1\nnew\n4\n5\n", "gone.py": None})

    assert project.repo.removed_line_count(base, head, Change("a.py", "a.py")) == 2
    assert project.repo.removed_line_count(base, head, Change("gone.py", None)) == 2


def test_written_files_include_deleted_and_merged_ones(project: Project) -> None:
    base = project.commit({"a": "1"})
    project.git("switch", "--quiet", "--create", "side")
    first = project.commit({"폴더/b c": "2", "a": "3"})
    project.commit({"폴더/b c": None})
    side = project.git("rev-parse", "HEAD")
    project.git("switch", "--quiet", "main")
    second = project.commit({"d": "4"})
    project.git("merge", "--quiet", "--no-edit", side)
    head = project.git("rev-parse", "HEAD")

    written = set(project.repo.written_files(base, head))

    # 병합 커밋이 다시 쓴 파일은 최신 커밋의 것으로 나온다.
    assert written == {(first, "폴더/b c", b"2"), (head, "a", b"3"), (head, "d", b"4")}
    assert second != head
    assert len(project.repo.parents(head)) == 2


def test_line_is_searched_in_every_file(project: Project) -> None:
    commit = project.commit({"폴더/a": "x\n  key = 'a-b.*'\n", ".gitattributes": "* binary\n"})

    assert project.repo.has_line(commit, "key = 'a-b.*'")
    assert project.repo.has_line(commit, "-b.*")
    assert not project.repo.has_line(commit, "key = 'a-b.c'")
