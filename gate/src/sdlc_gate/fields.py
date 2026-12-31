"""TOML 표에서 값을 꺼내며 형식을 검사한다. 모르는 항목이 있으면 오타로 보고 거절한다."""

import datetime
from collections.abc import Callable
from enum import StrEnum
from typing import Any, cast


class RecordError(Exception):
    """기록 파일의 내용이 잘못되었다."""


class Table:
    def __init__(self, values: Any, where: str) -> None:
        if not isinstance(values, dict):
            raise RecordError(f"{where}: 표여야 합니다")
        self._values = dict(values)
        self.where = where

    @property
    def keys(self) -> list[str]:
        return list(self._values)

    def text(self, key: str, default: str | None = None) -> str:
        value = self._take(key, str, "문자열", default)
        if not value.strip() and value != default:
            raise self._error(key, "비어 있습니다")
        return value

    def number(self, key: str, default: float) -> float:
        value = self._take(key, object, "숫자", default)
        if not isinstance(value, int | float):
            raise self._error(key, "숫자여야 합니다")
        return float(value)

    def integer(self, key: str, default: int) -> int:
        return self._take(key, int, "정수", default)

    def date(self, key: str) -> datetime.date:
        value = self._take(key, datetime.date, "날짜", None)
        if isinstance(value, datetime.datetime):
            raise self._error(key, "시각 없이 날짜만 적어야 합니다")
        return value

    def choice[E: StrEnum](self, key: str, kind: type[E], default: E | None = None) -> E:
        value = self._take(key, str, "문자열", default)
        try:
            return kind(value)
        except ValueError:
            raise self._error(key, f"{', '.join(kind)} 중 하나여야 합니다") from None

    def texts(self, key: str) -> tuple[str, ...]:
        value = self._take(key, list, "문자열 목록", [])
        if not all(isinstance(item, str) and item.strip() for item in value):
            raise self._error(key, "비어 있지 않은 문자열의 목록이어야 합니다")
        return tuple(value)

    def commands(self, key: str) -> tuple[tuple[str, ...], ...]:
        value = self._take(key, list, "명령 목록", [])
        for command in value:
            if not (
                isinstance(command, list) and command and all(isinstance(a, str) for a in command)
            ):
                raise self._error(key, '["명령", "인자"] 꼴의 목록이어야 합니다')
        return tuple(tuple(command) for command in value)

    def mapping(self, key: str) -> dict[str, str]:
        value = self._take(key, dict, "표", {})
        if not all(isinstance(item, str) and item.strip() for item in value.values()):
            raise self._error(key, "값이 모두 비어 있지 않은 문자열이어야 합니다")
        return value

    def tables(self, key: str) -> list["Table"]:
        value = self._take(key, list, "표 목록", [])
        return [Table(item, f"{self.where} {key}[{index}]") for index, item in enumerate(value)]

    def table(self, key: str) -> "Table":
        return Table(self._take(key, dict, "표", {}), f"{self.where} {key}")

    def end(self) -> None:
        """읽지 않은 항목이 남아 있으면 거절한다."""
        if self._values:
            raise RecordError(f"{self.where}: 모르는 항목 {', '.join(sorted(self._values))}")

    def _take[T](self, key: str, kind: type[T], label: str, default: Any) -> T:
        if key not in self._values:
            if default is None:
                raise self._error(key, "빠졌습니다")
            return cast(T, default)
        value = self._values.pop(key)
        if not isinstance(value, kind) or isinstance(value, bool):
            raise self._error(key, f"{label}이어야 합니다")
        return value

    def _error(self, key: str, message: str) -> RecordError:
        return RecordError(f"{self.where}: {key} 값이 {message}")


def unique[T](items: list[T], key: Callable[[T], str], where: str) -> dict[str, T]:
    result: dict[str, T] = {}
    for item in items:
        if key(item) in result:
            raise RecordError(f"{where}: {key(item)}이(가) 겹칩니다")
        result[key(item)] = item
    return result
