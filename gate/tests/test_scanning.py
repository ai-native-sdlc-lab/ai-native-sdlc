"""비밀키를 찾으려고 만드는 임시 저장소. 점검 도구까지 돌리는 시험은 scenarios에 있다."""

import json
import subprocess
from pathlib import Path

from sdlc_gate.gitrepo import Repo
from sdlc_gate.scanning import Version, _commit_versions, _restore_origin

VERSIONS: list[Version] = [
    ("c1", 'test/a "q"\n\\폴더.txt', b"\r\n one\n"),
    ("c2", "a.txt", "가 token\n".encode("utf-16-le")),
    ("c2", ".gitattributes", b"* binary -text eol=crlf\n"),
    ("c3", ".gitignore", b"*"),
    ("c3", "empty", b""),
]


def test_versions_are_stored_whole_and_without_nul(tmp_path: Path) -> None:
    _commit_versions(VERSIONS, tmp_path / "repo")

    tree = Repo(tmp_path / "repo").tree("versions")
    for number, (_, path, content) in enumerate(VERSIONS):
        assert tree.read(f"{number}/{path}") == content.replace(b"\0", b"")
    assert b"token" in (tree.read("1/a.txt") or b"")


def test_no_versions(tmp_path: Path) -> None:
    _commit_versions([], tmp_path / "repo")

    command = ["git", "-C", str(tmp_path / "repo"), "log", "--format=tformat:x", "versions"]
    assert subprocess.check_output(command, text=True) == "x\n"


def test_origin_is_restored(tmp_path: Path) -> None:
    location = {"physicalLocation": {"artifactLocation": {"uri": "2/.gitattributes"}}}
    result = {"locations": [location], "partialFingerprints": {"email": "x"}}
    file = tmp_path / "result.sarif"
    file.write_text(json.dumps({"runs": [{"results": [result]}, {"results": None}]}))

    _restore_origin(file, VERSIONS)

    [found] = json.loads(file.read_text())["runs"][0]["results"]
    assert found["partialFingerprints"] == {"commitSha": "c2"}
    assert found["locations"][0]["physicalLocation"]["artifactLocation"]["uri"] == ".gitattributes"
