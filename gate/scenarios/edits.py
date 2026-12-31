"""샘플의 사본을 고치는 작은 함수들."""

from collections.abc import Callable
from pathlib import Path

type Edit = Callable[[Path], object]


def write(path: str, text: str) -> Edit:
    def edit(root: Path) -> None:
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)

    return edit


def append(path: str, text: str) -> Edit:
    def edit(root: Path) -> None:
        file = root / path
        file.write_text(file.read_text() + text)

    return edit


def replace(path: str, old: str, new: str) -> Edit:
    def edit(root: Path) -> None:
        file = root / path
        text = file.read_text()
        if text.count(old) != 1:
            raise ValueError(f"{path}에서 바꿀 글을 하나만 찾아야 합니다: {old[:60]}")
        file.write_text(text.replace(old, new))

    return edit


def delete(path: str) -> Edit:
    return lambda root: (root / path).unlink()


def every(*edits: Edit) -> Edit:
    def edit(root: Path) -> None:
        for each in edits:
            each(root)

    return edit
