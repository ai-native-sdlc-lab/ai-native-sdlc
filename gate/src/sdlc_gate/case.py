"""판정에 필요한 자료를 모은다. 증거를 확인해 읽고, 읽지 못한 것은 이유를 남긴다."""

import datetime
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

from sdlc_gate import __version__
from sdlc_gate.evidence import (
    EvidenceError,
    Execution,
    Manifest,
    ScanRun,
    TestRun,
    Variant,
    commands_for,
    read_file,
    read_scan_runs,
    read_test_runs,
    required_runs,
)
from sdlc_gate.gitrepo import Change, Repo, Tree
from sdlc_gate.records import (
    WORK,
    CoverageFormat,
    Defect,
    DefectStatus,
    Policy,
    Records,
    Suite,
    Work,
    revised_requirements,
)
from sdlc_gate.reports import (
    Coverage,
    Outcome,
    ReportError,
    Scan,
    read_failures,
    read_jacoco,
    read_junit,
    read_lcov,
    read_sarif,
)
from sdlc_gate.scanning import REQUIRED, SUCCESS_CODES


@dataclass(frozen=True)
class SuiteResult:
    """테스트 묶음을 한 번 실행한 결과. 읽지 못했으면 tests가 없고 trouble에 이유가 있다."""

    tests: dict[str, Outcome] | None = None
    coverage: Coverage | None = None
    failed: tuple[Execution, ...] = ()
    trouble: str = ""
    coverage_trouble: str = ""
    broken_build: bool = False
    messages: dict[str, str] = field(default_factory=dict)  # 실패한 테스트의 메시지


@dataclass(frozen=True)
class Evidence:
    suites: dict[tuple[Variant, str], SuiteResult]
    scans: dict[tuple[str, str], Scan]
    problems: tuple[str, ...]

    def suite(self, variant: Variant, suite: Suite) -> SuiteResult:
        missing = SuiteResult(
            trouble="실행 기록이 없습니다", coverage_trouble="실행 기록이 없습니다"
        )
        return self.suites.get((variant, suite.name), missing)


@dataclass(frozen=True)
class Case:
    """판정할 PR 하나."""

    repo: Repo
    base: Tree
    head: Tree
    changes: list[Change]
    policy: Policy
    before: Records  # 기본 브랜치의 기록
    after: Records  # PR의 기록
    evidence: Evidence
    today: datetime.date

    @cached_property
    def changed_paths(self) -> list[str]:
        return sorted({path for c in self.changes for path in (c.old, c.new) if path})

    @cached_property
    def works(self) -> list[Work]:
        return changed_works(self.changes, self.after)

    @property
    def work(self) -> Work | None:
        return self.works[0] if len(self.works) == 1 else None

    @cached_property
    def fixed_defects(self) -> list[Defect]:
        return defects_to_prove(self.works, self.before, self.after)


def changed_works(changes: list[Change], after: Records) -> list[Work]:
    """이 PR이 더하거나 고친 작업 기록."""
    paths = [c.new for c in changes if c.new and c.new.startswith(f"{WORK}/")]
    return [after.works[path] for path in paths if path in after.works]


def defects_to_prove(works: list[Work], before: Records, after: Records) -> list[Defect]:
    """고쳤다는 증명이 필요한 결함: 작업이 고친다고 적은 것과, 이 PR에서 종료로 바뀐 것."""
    named = {defect for work in works if work.fixes_defects for defect in work.defects}

    def closed_now(defect: Defect) -> bool:
        earlier = before.defects.get(defect.id)
        return defect.status is DefectStatus.CLOSED and (
            earlier is None or earlier.status is not DefectStatus.CLOSED
        )

    return [d for d in after.defects.values() if d.id in named or closed_now(d)]


def removed_with_requirement(changes: list[Change], before: Records, after: Records) -> set[str]:
    """요구사항을 없애거나 고치면서 지운 파일. 없앤 기능의 테스트는 PR의 코드에서 돌릴 수 없다."""
    if not revised_requirements(before, after):
        return set()
    return {change.old for change in changes if change.old and change.new is None}


def load_evidence(
    folder: Path, base: str, head: str, policy: Policy, changes: list[Change], proves_fix: bool
) -> Evidence:
    problems: list[str] = []
    suites: dict[tuple[Variant, str], SuiteResult] = {}
    scans: dict[tuple[str, str], Scan] = {}

    def check_origin[T](name: str, manifest: Manifest[T]) -> Manifest[T]:
        if (manifest.base, manifest.head) != (base, head):
            raise EvidenceError(f"{name}이 다른 커밋의 증거입니다")
        if manifest.tool_version != __version__:
            raise EvidenceError(f"{name}을 다른 버전의 sdlc-gate로 만들었습니다")
        return manifest

    try:
        tests = check_origin("테스트 기록", read_test_runs(folder))
        recorded = _by_key(((run.variant, run.suite), run) for run in tests.runs)
        for variant, suite in required_runs(policy, changes, proves_fix):
            try:
                run = recorded.get((variant, suite.name))
                if run is None:
                    raise EvidenceError("실행 기록이 없습니다")
                suites[variant, suite.name] = _suite_result(folder, suite, run)
            except EvidenceError as error:
                problems.append(f"{suite.name} ({variant}): {error}")
    except EvidenceError as error:
        problems.append(str(error))

    try:
        scan_runs = check_origin("점검 기록", read_scan_runs(folder))
        found = _by_key(((run.tool, run.target), run) for run in scan_runs.runs)
        for tool, target in REQUIRED:
            try:
                scans[tool, target] = _scan(folder, found.get((tool, target)))
            except (EvidenceError, ReportError) as error:
                problems.append(f"{tool} ({target}): {error}")
    except EvidenceError as error:
        problems.append(str(error))
    return Evidence(suites, scans, tuple(problems))


def _by_key[K, T](items: Iterable[tuple[K, T]]) -> dict[K, T]:
    result: dict[K, T] = {}
    for key, item in items:
        if key in result:
            raise EvidenceError("같은 실행의 기록이 두 번 있습니다")
        result[key] = item
    return result


def _suite_result(folder: Path, suite: Suite, run: TestRun) -> SuiteResult:
    expected = commands_for(run.variant, suite)
    commands = [(execution.phase, execution.argv) for execution in run.executions]
    stopped = bool(run.executions) and run.executions[-1].stops_run
    if commands != (expected[: len(commands)] if stopped else expected):
        raise EvidenceError("정책에 적힌 명령과 다르게 실행했습니다")
    for execution in run.executions:
        _check_times(execution.started, execution.finished)
    if stopped:
        failed = run.executions[-1]
        reason = f"`{' '.join(failed.argv)}`이(가) 실패했습니다"
        return SuiteResult(
            failed=(failed,), trouble=reason, coverage_trouble=reason, broken_build=True
        )

    junit = [read_file(folder, file) for file in run.junit]
    coverage = [read_file(folder, file) for file in run.coverage]
    tests: dict[str, Outcome] | None = None
    parsed: Coverage | None = None
    trouble = coverage_trouble = ""
    try:
        tests = read_junit(suite.name, junit)
    except ReportError as error:
        trouble = str(error)
    if not tests:
        tests, trouble = None, trouble or "실행된 테스트가 없습니다"
    try:
        if len(coverage) != 1:
            raise ReportError("커버리지 결과 파일이 없습니다")
        jacoco = suite.coverage_format is CoverageFormat.JACOCO
        parsed = (read_jacoco if jacoco else read_lcov)(coverage[0], suite.coverage_root)
    except ReportError as error:
        coverage_trouble = str(error)
    failures = tuple(execution for execution in run.executions if not execution.succeeded)
    messages = read_failures(suite.name, junit) if tests else {}
    return SuiteResult(tests, parsed, failures, trouble, coverage_trouble, messages=messages)


def _scan(folder: Path, run: ScanRun | None) -> Scan:
    if run is None:
        raise EvidenceError("실행 기록이 없습니다")
    if run.exit_code not in SUCCESS_CODES[run.tool] or run.result is None:
        raise EvidenceError(f"점검 도구가 실패했습니다 (종료 코드 {run.exit_code})")
    _check_times(run.started, run.finished)
    return read_sarif(read_file(folder, run.result))


def _check_times(started: str, finished: str) -> None:
    try:
        in_order = datetime.datetime.fromisoformat(started) <= datetime.datetime.fromisoformat(
            finished
        )
    except (ValueError, TypeError) as error:
        raise EvidenceError("실행 시각이 잘못되었습니다") from error
    if not in_order:
        raise EvidenceError("실행 시각이 잘못되었습니다")
