"""`.sdlc/` 폴더의 정책과 기록."""

import datetime
import re
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import PurePosixPath

from sdlc_gate.fields import RecordError, Table, unique
from sdlc_gate.gitrepo import Tree

ROOT = ".sdlc"
POLICY = f"{ROOT}/policy.toml"
REQUIREMENTS = f"{ROOT}/requirements.toml"
TRACE = f"{ROOT}/trace.toml"
WORK = f"{ROOT}/work"
DEFECTS = f"{ROOT}/defects"
RULES = f"{ROOT}/rules"
EXCEPTIONS = f"{ROOT}/exceptions"
RELEASES = f"{ROOT}/releases"


def matches(path: str, patterns: tuple[str, ...]) -> bool:
    return any(PurePosixPath(path).full_match(pattern) for pattern in patterns)


# --- 정책 ---


class Mode(StrEnum):
    """작업 모드. 뒤로 갈수록 자율적이다."""

    MANUAL = "manual"
    STANDARD = "standard"
    AUTONOMOUS = "autonomous"

    @property
    def autonomy(self) -> int:
        return list(Mode).index(self)


class CoverageFormat(StrEnum):
    LCOV = "lcov"
    JACOCO = "jacoco"


@dataclass(frozen=True)
class Suite:
    """함께 실행하는 테스트 묶음. 명령은 dir에서 실행한다."""

    name: str
    dir: str
    setup: tuple[tuple[str, ...], ...]  # 트리마다 한 번
    build: tuple[tuple[str, ...], ...]  # 테스트 전마다. 실패하면 테스트 결과를 쓰지 않는다
    test: tuple[tuple[str, ...], ...]
    report: tuple[tuple[str, ...], ...]  # 테스트가 실패해도 실행한다
    checks: tuple[tuple[str, ...], ...]  # 정적 검사 등. PR 코드에서 한 번
    clean: tuple[str, ...]  # 실행 전마다 지우는 경로
    junit: str
    coverage: str
    coverage_format: CoverageFormat
    coverage_root: str
    sources: tuple[str, ...]
    tests: tuple[str, ...]
    coverage_exclude: dict[str, str]  # 경로 → 이유
    timeout_seconds: int

    def is_measured(self, path: str) -> bool:
        return (
            matches(path, self.sources)
            and not matches(path, self.tests)
            and not matches(path, tuple(self.coverage_exclude))
        )


@dataclass(frozen=True)
class Policy:
    max_mode: Mode
    sensitive_paths: tuple[str, ...]
    settings_paths: tuple[str, ...]  # 테스트와 빌드 설정. 바뀌면 검토하는 사람에게 알린다
    other_paths: tuple[str, ...]  # 문서처럼 코드도 설정도 아닌 파일
    suites: tuple[Suite, ...]
    changed_line_percent: float
    changed_branch_percent: float
    max_coverage_drop: float
    high_severity: float
    level_severity: dict[str, float]  # security-severity가 없는 도구의 등급별 점수
    semgrep_rules: tuple[str, ...]

    def is_listed(self, path: str) -> bool:
        """정책에 분류된 파일인지. 분류되지 않은 파일은 어떻게 검사할지 알 수 없다."""
        known = [*self.settings_paths, *self.other_paths, f"{ROOT}/**", ".github/**"]
        for suite in self.suites:
            known += [*suite.sources, *suite.tests, *suite.coverage_exclude]
        return matches(path, tuple(known))

    def is_source(self, path: str) -> bool:
        return any(
            matches(path, suite.sources) and not matches(path, suite.tests) for suite in self.suites
        )

    def is_test(self, path: str) -> bool:
        return any(matches(path, suite.tests) for suite in self.suites)


def read_policy(tree: Tree) -> Policy:
    table = _parse(tree, POLICY)
    coverage = table.table("coverage")
    scan = table.table("scan")
    policy = Policy(
        max_mode=table.choice("max_mode", Mode),
        sensitive_paths=table.texts("sensitive_paths"),
        settings_paths=table.texts("settings_paths"),
        other_paths=table.texts("other_paths"),
        suites=tuple(_suite(item) for item in table.tables("suites")),
        changed_line_percent=coverage.number("changed_lines", 80),
        changed_branch_percent=coverage.number("changed_branches", 70),
        max_coverage_drop=coverage.number("max_drop", 1),
        high_severity=scan.number("high_severity", 7.0),
        level_severity=_level_severity(scan.table("levels")),
        semgrep_rules=scan.texts("semgrep_rules"),
    )
    for part in (table, coverage, scan):
        part.end()
    if not policy.suites:
        raise RecordError(f"{POLICY}: suites가 하나 이상 있어야 합니다")
    unique(list(policy.suites), lambda suite: suite.name, POLICY)
    return policy


def _level_severity(table: Table) -> dict[str, float]:
    levels = {
        "error": table.number("error", 7.0),
        "warning": table.number("warning", 5.0),
        "note": table.number("note", 2.0),
        "none": 0.0,
    }
    table.end()
    return levels


def _suite(table: Table) -> Suite:
    folder = table.text("dir", ".")
    suite = Suite(
        name=table.text("name"),
        dir=folder,
        setup=table.commands("setup"),
        build=table.commands("build"),
        test=table.commands("test"),
        report=table.commands("report"),
        checks=table.commands("checks"),
        clean=table.texts("clean"),
        junit=table.text("junit"),
        coverage=table.text("coverage"),
        coverage_format=table.choice("coverage_format", CoverageFormat, CoverageFormat.LCOV),
        coverage_root=table.text("coverage_root", folder),
        sources=table.texts("sources"),
        tests=table.texts("tests"),
        coverage_exclude=table.mapping("coverage_exclude"),
        timeout_seconds=table.integer("timeout_seconds", 600),
    )
    table.end()
    if not (suite.test and suite.sources and suite.tests):
        raise RecordError(f"{table.where}: test, sources, tests가 필요합니다")
    if not suite.name.replace("-", "").isalnum():
        raise RecordError(f"{table.where}: 이름에는 글자, 숫자, -만 쓸 수 있습니다")
    paths = (suite.dir, suite.junit, suite.coverage, *suite.clean)
    if any(path.startswith("/") or ".." in path.split("/") for path in paths):
        raise RecordError(f"{table.where}: 경로는 프로젝트 안에 있어야 합니다")
    return suite


# --- 기록 ---


class RequirementStatus(StrEnum):
    ACTIVE = "active"
    PLANNED = "planned"  # 아직 만들지 않았다. PR은 막지 않지만 릴리스는 막는다


@dataclass(frozen=True)
class Requirement:
    id: str
    title: str
    source: str
    revision: int  # 원문의 뜻이 바뀌면 올린다
    status: RequirementStatus


class WorkKind(StrEnum):
    FEATURE = "feature"
    BUG = "bug"
    VULNERABILITY = "vulnerability"
    REFACTOR = "refactor"
    CHORE = "chore"
    RELEASE = "release"


class CheckpointResult(StrEnum):
    CONFIRMED = "confirmed"
    SKIPPED = "skipped"
    SIMULATED = "simulated"


@dataclass(frozen=True)
class Checkpoint:
    """사람이 확인하기로 한 지점에서 실제로 일어난 일. 개발자 쪽의 주장이며 승인의 증거가 아니다."""

    name: str
    result: CheckpointResult
    note: str


@dataclass(frozen=True)
class Work:
    id: str
    title: str
    kind: WorkKind
    mode: Mode
    requirements: tuple[str, ...]
    defects: tuple[str, ...]
    checkpoints: tuple[Checkpoint, ...]
    removed_tests: dict[str, str]  # 테스트 ID → 지운 이유

    @property
    def fixes_defects(self) -> bool:
        return self.kind in (WorkKind.BUG, WorkKind.VULNERABILITY)


class DefectKind(StrEnum):
    BUG = "bug"
    VULNERABILITY = "vulnerability"


class Severity(StrEnum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"

    @property
    def is_high(self) -> bool:
        return self in (Severity.CRITICAL, Severity.HIGH)


class DefectStatus(StrEnum):
    UNVERIFIED = "unverified"
    CONFIRMED = "confirmed"
    FALSE_POSITIVE = "false_positive"
    CLOSED = "closed"


@dataclass(frozen=True)
class Defect:
    id: str
    title: str
    kind: DefectKind
    severity: Severity
    status: DefectStatus
    location: str
    type: str  # CWE 번호 등
    found_by: str
    verified_by: str
    patch_attempts: int
    regression_tests: tuple[str, ...]
    rule: str
    fingerprints: tuple[str, ...]  # 이 기록이 가리키는 점검 결과

    @property
    def is_open(self) -> bool:
        return self.status in (DefectStatus.UNVERIFIED, DefectStatus.CONFIRMED)


@dataclass(frozen=True)
class Waiver:
    """기준을 지킬 수 없을 때 사람이 승인하는 예외."""

    path: str
    id: str
    problems: tuple[str, ...]
    reason: str
    requested_by: str
    expires: datetime.date


@dataclass(frozen=True)
class Records:
    requirements: dict[str, Requirement]
    links: dict[str, tuple[str, ...]]  # 요구사항 ID → 테스트 ID
    works: dict[str, Work]  # 파일 경로 → 기록
    defects: dict[str, Defect]
    waivers: dict[str, Waiver]
    rules: dict[str, bytes]  # 파일 경로 → 내용
    errors: tuple[str, ...] = field(default=())


def read_records(tree: Tree) -> Records:
    """기록을 모두 읽는다. 잘못된 파일은 건너뛰고 errors에 이유를 남긴다."""
    errors: list[str] = []

    def attempt[T](read: Callable[[], T], fallback: T) -> T:
        try:
            return read()
        except RecordError as error:
            errors.append(str(error))
            return fallback

    def folder[T](root: str, read: Callable[[Table], T]) -> dict[str, T]:
        found = {}
        for path in files_in(tree, root):
            item = attempt(lambda path=path: _whole(tree, path, read), None)  # type: ignore[misc]
            if item is not None:
                found[path] = item
        return found

    records = Records(
        requirements=attempt(lambda: _requirements(tree), {}),
        links=attempt(lambda: _links(tree), {}),
        works=folder(WORK, _work),
        defects=attempt(
            lambda: unique(list(folder(DEFECTS, _defect).values()), lambda d: d.id, DEFECTS), {}
        ),
        waivers=attempt(
            lambda: unique(list(folder(EXCEPTIONS, _waiver).values()), lambda w: w.id, EXCEPTIONS),
            {},
        ),
        rules={path: tree.read(path) or b"" for path in files_in(tree, RULES, ".yaml")},
    )
    for path in files_in(tree, RELEASES):
        attempt(lambda path=path: _parse(tree, path), None)  # type: ignore[misc]
    errors += [f"{path}: 이 폴더에 둘 수 없는 파일입니다" for path in _unexpected(tree)]
    errors += [
        f"{path}: 규칙 파일은 {RULES}/ 바로 아래에 두고 이름에 영문, 숫자, -만 씁니다"
        for path in records.rules
        if not re.fullmatch(rf"{re.escape(RULES)}/[A-Za-z0-9-]+\.yaml", path)
    ]
    return Records(**{**vars(records), "errors": tuple(errors)})


def revised_requirements(before: Records, after: Records) -> set[str]:
    """지웠거나 revision을 올린 요구사항. 다른 값만 바꾼 것은 뜻이 바뀐 것이 아니다."""
    return {
        name
        for name, old in before.requirements.items()
        if name not in after.requirements or after.requirements[name].revision > old.revision
    }


def rule_name(path: str) -> str:
    """재발 방지 규칙의 이름. 점검 결과에서 규칙 파일을 찾는 데 쓴다."""
    return PurePosixPath(path).stem


def files_in(tree: Tree, root: str, suffix: str = ".toml") -> list[str]:
    return [path for path in tree.files if path.startswith(f"{root}/") and path.endswith(suffix)]


def _unexpected(tree: Tree) -> list[str]:
    """점검에서 빠질 수 있는 파일. `.sdlc/`에는 기록과 규칙만 둔다."""
    known = {POLICY, REQUIREMENTS, TRACE, *files_in(tree, RULES, ".yaml")}
    for root in (WORK, DEFECTS, EXCEPTIONS, RELEASES):
        known.update(files_in(tree, root))
    return [path for path in tree.files if path.startswith(f"{ROOT}/") and path not in known]


def _parse(tree: Tree, path: str) -> Table:
    content = tree.read(path)
    if content is None:
        raise RecordError(f"{path}: 파일이 없습니다")
    try:
        return Table(tomllib.loads(content.decode("utf-8")), path)
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise RecordError(f"{path}: TOML로 읽을 수 없습니다 ({error})") from error


def _whole[T](tree: Tree, path: str, read: Callable[[Table], T]) -> T:
    table = _parse(tree, path)
    item = read(table)
    table.end()
    return item


def _requirements(tree: Tree) -> dict[str, Requirement]:
    table = _parse(tree, REQUIREMENTS)
    items = []
    for entry in table.tables("requirements"):
        items.append(
            Requirement(
                id=entry.text("id"),
                title=entry.text("title"),
                source=entry.text("source"),
                revision=entry.integer("revision", 1),
                status=entry.choice("status", RequirementStatus, RequirementStatus.ACTIVE),
            )
        )
        entry.end()
    table.end()
    return unique(items, lambda requirement: requirement.id, REQUIREMENTS)


def _links(tree: Tree) -> dict[str, tuple[str, ...]]:
    table = _parse(tree, TRACE)
    links = table.table("links")
    table.end()
    return {requirement: links.texts(requirement) for requirement in links.keys}


def _work(table: Table) -> Work:
    checkpoints = table.tables("checkpoints")
    removed = table.tables("removed_tests")
    work = Work(
        id=table.text("id"),
        title=table.text("title"),
        kind=table.choice("kind", WorkKind),
        mode=table.choice("mode", Mode),
        requirements=table.texts("requirements"),
        defects=table.texts("defects"),
        checkpoints=tuple(
            Checkpoint(
                name=item.text("name"),
                result=item.choice("result", CheckpointResult),
                note=item.text("note", ""),
            )
            for item in checkpoints
        ),
        removed_tests={item.text("test"): item.text("reason") for item in removed},
    )
    for item in (*checkpoints, *removed):
        item.end()
    return work


def _defect(table: Table) -> Defect:
    defect = Defect(
        id=table.text("id"),
        title=table.text("title"),
        kind=table.choice("kind", DefectKind),
        severity=table.choice("severity", Severity),
        status=table.choice("status", DefectStatus),
        location=table.text("location"),
        type=table.text("type", ""),
        found_by=table.text("found_by"),
        verified_by=table.text("verified_by", ""),
        patch_attempts=table.integer("patch_attempts", 0),
        regression_tests=table.texts("regression_tests"),
        rule=table.text("rule", ""),
        fingerprints=table.texts("fingerprints"),
    )
    if defect.status is DefectStatus.FALSE_POSITIVE and not defect.verified_by:
        raise RecordError(f"{table.where}: 오탐으로 닫으려면 verified_by가 필요합니다")
    return defect


def _waiver(table: Table) -> Waiver:
    return Waiver(
        path=table.where,
        id=table.text("id"),
        problems=table.texts("problems"),
        reason=table.text("reason"),
        requested_by=table.text("requested_by"),
        expires=table.date("expires"),
    )
