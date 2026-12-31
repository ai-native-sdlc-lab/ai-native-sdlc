import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from sdlc_gate.gitrepo import Repo


class Project:
    """시험용 저장소. 파일을 쓰고 커밋한다."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.repo = Repo(folder)
        self.git("init", "--quiet", "--initial-branch=main")
        self.git("config", "user.name", "tester")
        self.git("config", "user.email", "tester@example.invalid")

    def git(self, *args: str) -> str:
        command = ["git", "-C", str(self.folder), *args]
        return subprocess.run(command, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, files: dict[str, str | None]) -> str:
        """파일을 쓰고(None이면 지우고) 커밋한다."""
        for name, content in files.items():
            path = self.folder / name
            if content is None:
                path.unlink()
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        self.git("add", "--all", "--force")
        self.git("commit", "--quiet", "--allow-empty", "--message", "change")
        return self.git("rev-parse", "HEAD")


@pytest.fixture
def new_project(tmp_path: Path) -> Callable[[], Project]:
    def create() -> Project:
        folder = tmp_path / "project"
        folder.mkdir()
        return Project(folder)

    return create


@pytest.fixture
def project(new_project: Callable[[], Project]) -> Project:
    return new_project()
