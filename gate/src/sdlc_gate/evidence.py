"""실행 증거의 형식. 검사 실행 쪽이 쓰고 판정 쪽이 읽는다.

증거 폴더에는 테스트를 실행한 기록 `tests.json`, 점검 도구를 실행한 기록 `scans.json`,
그리고 두 기록이 가리키는 결과 파일이 있다.
"""

import hashlib
import json
from collections.abc import Callable
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from sdlc_gate.gitrepo import Change
from sdlc_gate.records import Policy, Suite, matches
from sdlc_gate.reports import MAX_BYTES

TESTS = "tests.json"
SCANS = "scans.json"
SCHEMA = 1


class EvidenceError(Exception):
    """증거가 없거나 믿을 수 없다."""


class Variant(StrEnum):
    BASE = "base"  # 기본 브랜치의 코드와 테스트
    HEAD = "head"  # PR의 코드와 테스트
    OLD_TESTS = "old-tests"  # PR의 코드에 기본 브랜치의 테스트
    NEW_TESTS = "new-tests"  # 기본 브랜치의 코드에 PR의 테스트


class Phase(StrEnum):
    SETUP = "setup"
    BUILD = "build"
    TEST = "test"
    REPORT = "report"
    CHECK = "check"


type Command = tuple[Phase, tuple[str, ...]]


def required_runs(
    policy: Policy, changes: list[Change], proves_fix: bool
) -> list[tuple[Variant, Suite]]:
    """이 PR을 판정하는 데 필요한 실행. 실행하는 쪽과 판정하는 쪽이 같이 쓴다."""
    runs = []
    for suite in policy.suites:
        runs += [(Variant.BASE, suite), (Variant.HEAD, suite)]
        if tests_changed(suite, changes):
            runs.append((Variant.OLD_TESTS, suite))
        if proves_fix:
            runs.append((Variant.NEW_TESTS, suite))
    return runs


def tests_changed(suite: Suite, changes: list[Change]) -> bool:
    paths = [path for change in changes for path in (change.old, change.new) if path]
    return any(matches(path, suite.tests) for path in paths)


def commands_for(variant: Variant, suite: Suite) -> list[Command]:
    phases = [(Phase.BUILD, suite.build), (Phase.TEST, suite.test), (Phase.REPORT, suite.report)]
    if variant in (Variant.BASE, Variant.HEAD):
        phases.insert(0, (Phase.SETUP, suite.setup))
    if variant is Variant.HEAD:
        phases.append((Phase.CHECK, suite.checks))
    return [(phase, command) for phase, commands in phases for command in commands]


@dataclass(frozen=True)
class Execution:
    """명령 하나를 실행한 기록. 시간이 초과되면 종료 코드가 없다."""

    phase: Phase
    argv: tuple[str, ...]
    exit_code: int | None
    started: str
    finished: str

    @property
    def succeeded(self) -> bool:
        return self.exit_code == 0

    @property
    def stops_run(self) -> bool:
        return self.phase in (Phase.SETUP, Phase.BUILD) and not self.succeeded


@dataclass(frozen=True)
class StoredFile:
    path: str
    sha256: str


@dataclass(frozen=True)
class TestRun:
    variant: Variant
    suite: str
    executions: tuple[Execution, ...]
    junit: tuple[StoredFile, ...]
    coverage: tuple[StoredFile, ...]

    __test__ = False  # pytest가 테스트로 모으지 않게 한다


@dataclass(frozen=True)
class ScanRun:
    tool: str
    version: str
    target: str
    exit_code: int | None
    started: str
    finished: str
    result: StoredFile | None


@dataclass(frozen=True)
class Manifest[T]:
    base: str
    head: str
    tool_version: str
    runs: tuple[T, ...]


def store(folder: Path, name: str, content: bytes) -> StoredFile:
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return StoredFile(name, hashlib.sha256(content).hexdigest())


def write_manifest(folder: Path, name: str, manifest: Manifest[Any]) -> None:
    content = {"schema": SCHEMA, **asdict(manifest)}
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(json.dumps(content, ensure_ascii=False, indent=2) + "\n")


def read_file(folder: Path, file: StoredFile) -> bytes:
    path = (folder / file.path).resolve()
    if not path.is_relative_to(folder.resolve()) or not path.is_file():
        raise EvidenceError(f"증거 파일이 없습니다: {file.path}")
    if path.stat().st_size > MAX_BYTES:
        raise EvidenceError(f"증거 파일이 너무 큽니다: {file.path}")
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != file.sha256:
        raise EvidenceError(f"증거 파일의 해시가 다릅니다: {file.path}")
    return content


def read_test_runs(folder: Path) -> Manifest[TestRun]:
    return _read_manifest(folder, TESTS, _test_run)


def read_scan_runs(folder: Path) -> Manifest[ScanRun]:
    return _read_manifest(folder, SCANS, _scan_run)


def _read_manifest[T](folder: Path, name: str, read: Callable[[Any], T]) -> Manifest[T]:
    path = folder / name
    if not path.is_file() or path.is_symlink() or path.stat().st_size > MAX_BYTES:
        raise EvidenceError(f"{name}이 없거나 읽을 수 없습니다")
    try:
        content = json.loads(path.read_bytes())
        if content["schema"] != SCHEMA:
            raise EvidenceError(f"{name}의 형식 버전이 다릅니다")
        return Manifest(
            base=str(content["base"]),
            head=str(content["head"]),
            tool_version=str(content["tool_version"]),
            runs=tuple(read(run) for run in content["runs"]),
        )
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise EvidenceError(f"{name}의 형식이 다릅니다 ({type(error).__name__})") from error


def _test_run(value: Any) -> TestRun:
    return TestRun(
        variant=Variant(value["variant"]),
        suite=str(value["suite"]),
        executions=tuple(
            Execution(
                phase=Phase(item["phase"]),
                argv=tuple(str(argument) for argument in item["argv"]),
                exit_code=_exit_code(item["exit_code"]),
                started=str(item["started"]),
                finished=str(item["finished"]),
            )
            for item in value["executions"]
        ),
        junit=tuple(_stored_file(item) for item in value["junit"]),
        coverage=tuple(_stored_file(item) for item in value["coverage"]),
    )


def _scan_run(value: Any) -> ScanRun:
    return ScanRun(
        tool=str(value["tool"]),
        version=str(value["version"]),
        target=str(value["target"]),
        exit_code=_exit_code(value["exit_code"]),
        started=str(value["started"]),
        finished=str(value["finished"]),
        result=None if value["result"] is None else _stored_file(value["result"]),
    )


def _stored_file(value: Any) -> StoredFile:
    return StoredFile(str(value["path"]), str(value["sha256"]))


def _exit_code(value: Any) -> int | None:
    return None if value is None else int(value)
