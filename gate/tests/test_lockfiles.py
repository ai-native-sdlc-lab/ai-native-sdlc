"""잠금 파일의 버전과 내려받는 파일이 맞는지 보는 함수."""

import json
from pathlib import Path

import pytest
from conftest import Project

from sdlc_gate.lockfiles import mismatches

NPM = "https://registry.npmjs.org"
PYPI = "https://files.pythonhosted.org/packages/aa/bb"
SAMPLES = Path(__file__).resolve().parents[2] / "samples"


def check(project: Project, path: str, base: str | None, head: str) -> list[str]:
    before = project.commit({} if base is None else {path: base})
    after = project.commit({path: head})
    return mismatches(path, project.repo.tree(before), project.repo.tree(after))


def npm(place: str, **package: object) -> str:
    return json.dumps({"packages": {"": {"name": "root"}, place: package}})


@pytest.mark.parametrize(
    ("place", "package", "ok"),
    [
        ("node_modules/a", {"version": "1.0.0", "resolved": f"{NPM}/a/-/a-1.0.0.tgz"}, True),
        ("node_modules/@x/a", {"version": "1.0.0", "resolved": f"{NPM}/@x/a/-/a-1.0.0.tgz"}, True),
        (
            "node_modules/alias",
            {"name": "a", "version": "1.0.0", "resolved": f"{NPM}/a/-/a-1.0.0.tgz"},
            True,
        ),
        ("node_modules/a", {"link": True, "resolved": "packages/a"}, True),
        ("packages/a", {"version": "1.0.0"}, True),
        ("node_modules/a", {"version": "1.0.1", "resolved": f"{NPM}/a/-/a-1.0.0.tgz"}, False),
        ("node_modules/a", {"version": "1.0.0", "resolved": f"{NPM}/b/-/b-1.0.0.tgz"}, False),
        ("node_modules/a", {"version": "1.0.0", "resolved": "https://x.test/a-1.0.0.tgz"}, False),
        ("node_modules/a", {"version": "1.0.0", "resolved": "git+ssh://x.test/a.git#1"}, False),
        ("node_modules/a", {"version": "1.0.0"}, False),
        ("node_modules/b/node_modules/a", {"version": "1.0.0", "inBundle": True}, True),
        ("node_modules/a", {"version": "1.0.0", "inBundle": True}, False),
        (
            "node_modules/a",
            {"version": "1.0.1", "inBundle": True, "resolved": f"{NPM}/a/-/a-1.0.0.tgz"},
            False,
        ),
        (
            "node_modules/a",
            {"version": "1.0.0", "Version": "2.0.0", "resolved": f"{NPM}/a/-/a-1.0.0.tgz"},
            False,
        ),
    ],
)
def test_npm(project: Project, place: str, package: dict[str, object], ok: bool) -> None:
    found = check(project, "web/package-lock.json", None, npm(place, **package))

    assert (found == []) is ok


@pytest.mark.parametrize(
    ("source", "file", "ok"),
    [
        ('{ registry = "https://pypi.org/simple" }', f"{PYPI}/my_pkg-1.0-py3-none-any.whl", True),
        ('{ registry = "https://pypi.org/simple" }', f"{PYPI}/my_pkg-1.0.tar.gz", True),
        ('{ registry = "https://pypi.org/simple" }', f"{PYPI}/my_pkg-0.9-py3-none-any.whl", False),
        ('{ registry = "https://pypi.org/simple" }', f"{PYPI}/other-1.0-py3-none-any.whl", False),
        ('{ registry = "https://pypi.org/simple" }', "https://x.test/my_pkg-1.0.tar.gz", False),
        ('{ registry = "https://x.test/simple" }', f"{PYPI}/my_pkg-1.0.tar.gz", False),
        ('{ git = "https://x.test/my-pkg" }', f"{PYPI}/my_pkg-1.0.tar.gz", False),
        ('{ virtual = "." }', "", True),
    ],
)
def test_uv(project: Project, source: str, file: str, ok: bool) -> None:
    lock = f'[[package]]\nname = "my-pkg"\nversion = "1.0"\nsource = {source}\n'
    lock += f'wheels = [{{ url = "{file}" }}]\n' if file else ""

    assert (check(project, "uv.lock", None, lock) == []) is ok


@pytest.mark.parametrize(
    ("path", "lock"),
    [
        ("package-lock.json", '{"packages": {}, "Packages": {}}'),
        ("package-lock.json", '{"packages": {}, "packages": {}}'),
        ("uv.lock", "package = []\nPackage = []\n"),
        (
            "uv.lock",
            '[[package]]\nname = "a"\nversion = "1"\nVersion = "2"\nsource = { virtual = "." }\n',
        ),
    ],
)
def test_names_that_tools_read_differently_are_reported(
    project: Project, path: str, lock: str
) -> None:
    assert len(check(project, path, None, lock)) == 1


def test_packages_that_differ_only_in_case_are_fine(project: Project) -> None:
    packages = {
        f"node_modules/{name}": {"version": "1.0.0", "resolved": f"{NPM}/{name}/-/{name}-1.0.0.tgz"}
        for name in ("JSONStream", "jsonstream")
    }

    assert check(project, "package-lock.json", None, json.dumps({"packages": packages})) == []


def test_only_new_problems_are_reported(project: Project) -> None:
    lock = npm("node_modules/a", version="1.0.0", resolved="https://x.test/a.tgz")

    assert check(project, "package-lock.json", lock, lock + "\n") == []


@pytest.mark.parametrize("path", ["package-lock.json", "uv.lock"])
def test_unreadable_lockfile_is_reported(project: Project, path: str) -> None:
    assert check(project, path, None, "[") == [f"{path}을(를) 읽을 수 없음"]


def test_real_lockfiles_are_fine(project: Project) -> None:
    files = [*SAMPLES.glob("*/package-lock.json"), *SAMPLES.glob("*/*/package-lock.json")]
    files += SAMPLES.glob("*/*/uv.lock")
    assert len(files) == 3
    for file in files:
        assert check(project, file.name, None, file.read_text()) == []
