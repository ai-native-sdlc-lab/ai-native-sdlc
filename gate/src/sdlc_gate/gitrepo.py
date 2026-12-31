"""Git 저장소를 객체로만 읽는다. PR의 코드를 작업 폴더에 풀거나 실행하지 않는다.

PR이 `.gitattributes`로 파일을 바이너리로 표시하거나 압축본에서 빼도 결과가 달라지지 않아야 한다.
그래서 diff에는 항상 --text를 쓰고, 파일을 풀 때는 `git archive`를 쓰지 않는다.
"""

import os
import re
import subprocess
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

_HUNK = re.compile(rb"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", re.MULTILINE)
# `git log --raw -z`의 출력: 커밋, 또는 그 커밋이 쓴 파일의 객체와 경로
_WRITTEN = re.compile(
    r"commit ([0-9a-f]+)\0|:\d{6} (?:100|120)\d{3} [0-9a-f]+ ([0-9a-f]+) [A-Z]\0([^\0]+)\0"
)
_SUBMODULE = "160000"
_LINK = "120000"


class GitError(Exception):
    pass


@dataclass(frozen=True)
class Change:
    """파일 하나의 변경. 추가면 old가, 삭제면 new가 None이다."""

    old: str | None
    new: str | None

    @property
    def path(self) -> str:
        path = self.new or self.old
        assert path is not None
        return path


class Repo:
    def __init__(self, path: Path) -> None:
        self.path = path

    def commit(self, ref: str) -> str:
        return self._text("rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}").strip()

    def contains(self, commit: str, ancestor: str) -> bool:
        command = self._command("merge-base", "--is-ancestor", ancestor, commit)
        return subprocess.run(command, capture_output=True).returncode == 0

    def tree(self, commit: str) -> "Tree":
        return Tree(self, commit)

    def changes(self, base: str, head: str) -> list[Change]:
        output = self._text("diff", "--name-status", "-z", "--find-renames", base, head)
        fields = iter(output.split("\0")[:-1])
        changes = []
        for status in fields:
            old = next(fields)
            if status[0] in "RC":
                changes.append(Change(old if status[0] == "R" else None, next(fields)))
            else:
                changes.append(
                    Change(None if status == "A" else old, None if status == "D" else old)
                )
        return changes

    def added_lines(self, base: str, head: str, change: Change) -> set[int]:
        """head에서 새로 생기거나 바뀐 줄 번호."""
        if change.new is None:
            return set()
        lines: set[int] = set()
        for _, start, count in self._hunks(base, head, change):
            lines.update(range(int(start), int(start) + int(count or 1)))
        return lines

    def removed_line_count(self, base: str, head: str, change: Change) -> int:
        """base에서 지우거나 바꾼 줄의 수."""
        return sum(int(count or 1) for count, _, _ in self._hunks(base, head, change))

    def parents(self, commit: str) -> list[str]:
        return self._text("rev-parse", f"{commit}^@").split()

    def written_files(self, base: str, head: str) -> Iterator[tuple[str, str, bytes]]:
        """base에 없는 커밋들이 쓴 파일의 (커밋, 경로, 내용). 나중에 지운 파일도 나온다."""
        log = self._text(
            "log", "-m", "--root", "--format=tformat:commit %H", "--raw", "--no-abbrev",
            "--no-renames", "-z", f"{base}..{head}",
        )  # fmt: skip
        written: dict[tuple[str, str], str] = {}
        current = ""
        for commit, blob, path in _WRITTEN.findall(log):
            current = commit or current
            if blob:
                written.setdefault((path, blob), current)
        for (path, blob), commit in written.items():
            yield commit, path, self._run("cat-file", "blob", blob)

    def has_line(self, commit: str, line: str) -> bool:
        """commit의 어느 파일에든 line이 들어 있는지."""
        command = self._command(
            "grep", "--quiet", "--text", "--fixed-strings", "-e", line, commit, "--"
        )
        return subprocess.run(command, capture_output=True).returncode == 0

    def _hunks(self, base: str, head: str, change: Change) -> list[tuple[bytes, bytes, bytes]]:
        """변경된 구간마다 (지운 줄 수, 새 시작 줄, 새 줄 수). 수가 비어 있으면 1이다."""
        paths = [path for path in (change.old, change.new) if path is not None]
        diff = self._run(
            "diff", "--unified=0", "--text", "--no-color", "--no-ext-diff", "--no-textconv",
            "--find-renames", base, head, "--", *paths,
        )  # fmt: skip
        return _HUNK.findall(diff)

    def _command(self, *args: str) -> list[str]:
        return ["git", "--literal-pathspecs", "-C", str(self.path), *args]

    def _run(self, *args: str, env: dict[str, str] | None = None) -> bytes:
        result = subprocess.run(
            self._command(*args), capture_output=True, env={**os.environ, **(env or {})}
        )
        if result.returncode != 0:
            raise GitError(result.stderr.decode(errors="replace").strip())
        return result.stdout

    def _text(self, *args: str) -> str:
        return self._run(*args).decode("utf-8", "surrogateescape")


class Tree:
    """커밋 하나의 파일들."""

    def __init__(self, repo: Repo, commit: str) -> None:
        self.repo = repo
        self.commit = commit

    @cached_property
    def _modes(self) -> dict[str, str]:
        output = self.repo._text("ls-tree", "-r", "-z", "--full-tree", self.commit)
        entries = (entry.split("\t", 1) for entry in output.split("\0")[:-1])
        return {path: meta.split(" ", 1)[0] for meta, path in entries}

    @property
    def files(self) -> list[str]:
        return [path for path, mode in self._modes.items() if mode != _SUBMODULE]

    @property
    def references(self) -> list[str]:
        """다른 곳을 가리키기만 하는 항목: 서브모듈과 심볼릭 링크."""
        return [path for path, mode in self._modes.items() if mode in (_SUBMODULE, _LINK)]

    def read(self, path: str) -> bytes | None:
        if path not in self._modes or self._modes[path] == _SUBMODULE:
            return None
        return self.repo._run("cat-file", "blob", f"{self.commit}:{path}")

    def text(self, path: str, first: int = 1, last: int | None = None) -> str:
        """first번째부터 last번째까지의 줄. 줄은 Git과 똑같이 개행 문자로만 나눈다."""
        lines = (self.read(path) or b"").decode("utf-8", "replace").split("\n")
        return "\n".join(lines[max(first - 1, 0) : last])

    def extract(self, destination: Path) -> None:
        """모든 파일을 빈 폴더에 푼다."""
        with tempfile.TemporaryDirectory() as folder:
            env = {"GIT_INDEX_FILE": str(Path(folder) / "index")}
            self.repo._run("read-tree", self.commit, env=env)
            self.repo._run("checkout-index", "--all", f"--prefix={destination}/", env=env)
