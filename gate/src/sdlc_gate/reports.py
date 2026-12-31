"""실행 결과 파일을 읽는다: JUnit XML, LCOV, JaCoCo XML, SARIF.

이 파일들은 PR의 코드가 만들었을 수 있다. 믿지 않고, 크기와 형식을 확인한 뒤 데이터로만 읽는다.
"""

import json
import posixpath
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any
from xml.etree import ElementTree
from xml.parsers import expat

MAX_BYTES = 50 * 1024 * 1024


class ReportError(Exception):
    """결과 파일을 읽을 수 없다."""


def _xml(content: bytes) -> ElementTree.Element:
    def reject(*_: object) -> None:
        raise ReportError("XML에 엔티티 선언이 있습니다")

    checker = expat.ParserCreate()
    checker.EntityDeclHandler = reject
    try:
        checker.Parse(content, True)
        return ElementTree.fromstring(content)
    except (expat.ExpatError, ElementTree.ParseError) as error:
        raise ReportError(f"XML로 읽을 수 없습니다 ({error})") from error


# --- 테스트 ---


class Outcome(StrEnum):
    """테스트 결과. 뒤로 갈수록 나쁘다."""

    PASSED = "passed"
    SKIPPED = "skipped"
    FAILED = "failed"


def without_parameters(test: str) -> str:
    """`묶음::클래스::이름[1-2]`처럼 매개변수가 붙은 테스트의 원래 ID."""
    *group, name = test.split("::", 2)
    if name.endswith("]") and name.find("[") > 0:
        name = name[: name.find("[")]
    return "::".join([*group, name])


def read_junit(suite: str, contents: Iterable[bytes]) -> dict[str, Outcome]:
    """테스트 ID(`묶음::클래스::이름`)별 결과. 같은 ID가 겹치면 나쁜 쪽을 남긴다."""
    order = list(Outcome)
    outcomes: dict[str, Outcome] = {}
    for content in contents:
        for case in _xml(content).iter("testcase"):
            test = f"{suite}::{case.get('classname', '')}::{case.get('name', '')}"
            if case.find("failure") is not None or case.find("error") is not None:
                outcome = Outcome.FAILED
            elif case.find("skipped") is not None:
                outcome = Outcome.SKIPPED
            else:
                outcome = Outcome.PASSED
            outcomes[test] = max(outcome, outcomes.get(test, outcome), key=order.index)
    return outcomes


def read_failures(suite: str, contents: Iterable[bytes]) -> dict[str, str]:
    """실패한 테스트의 ID별 첫 메시지."""
    messages: dict[str, str] = {}
    for content in contents:
        for case in _xml(content).iter("testcase"):
            for failure in (*case.findall("failure"), *case.findall("error")):
                test = f"{suite}::{case.get('classname', '')}::{case.get('name', '')}"
                text = failure.get("message") or failure.text or ""
                messages.setdefault(test, " ".join(text.split())[:200])
    return messages


# --- 커버리지 ---


@dataclass
class FileCoverage:
    lines: dict[int, bool] = field(default_factory=dict)
    branches: dict[int, tuple[int, int]] = field(default_factory=dict)  # 줄 → (실행됨, 전체)
    # 한 번도 부르지 않은 함수의 첫 줄. 이름 없는 함수는 다른 코드의 일부일 수 있어 따로 둔다.
    uncalled: set[int] = field(default_factory=set)
    uncalled_unnamed: set[int] = field(default_factory=set)

    def add_branch(self, line: int, covered: int, total: int) -> None:
        previous = self.branches.get(line, (0, 0))
        self.branches[line] = (previous[0] + covered, previous[1] + total)

    def add_uncalled(self, name: str, line: int) -> None:
        unnamed = name.startswith(("(anonymous", "lambda$"))
        (self.uncalled_unnamed if unnamed else self.uncalled).add(line)


type Coverage = dict[str, FileCoverage]


def read_lcov(content: bytes, root: str) -> Coverage:
    coverage: Coverage = {}
    current: FileCoverage | None = None
    starts: dict[str, list[int]] = {}  # 함수 이름 → 시작 줄. 이름이 겹칠 수 있다
    for raw in content.decode("utf-8", "replace").splitlines():
        kind, _, value = raw.partition(":")
        if kind == "SF":
            current = coverage.setdefault(_path(root, value), FileCoverage())
            starts = {}
        elif kind in ("DA", "BRDA", "FN", "FNDA") and current is not None:
            parts = value.split(",")
            try:
                line = int(parts[0])
                if kind == "DA":
                    current.lines[line] = int(parts[1]) > 0 or current.lines.get(line, False)
                elif kind == "FN":
                    starts.setdefault(parts[-1], []).append(line)
                elif kind == "FNDA":
                    start = starts[parts[-1]].pop(0)
                    if line == 0:  # 첫 값은 호출된 횟수다
                        current.add_uncalled(parts[-1], start)
                else:
                    current.add_branch(line, int(parts[-1] not in ("-", "0")), 1)
            except (ValueError, IndexError, KeyError) as error:
                raise ReportError(f"LCOV로 읽을 수 없는 줄: {raw[:80]}") from error
    if not coverage:
        raise ReportError("LCOV에 파일이 하나도 없습니다")
    return _without_uncalled(coverage)


def read_jacoco(content: bytes, root: str) -> Coverage:
    coverage: Coverage = {}
    try:
        for package in _xml(content).iter("package"):
            for source in package.iter("sourcefile"):
                path = _path(root, f"{package.attrib['name']}/{source.attrib['name']}")
                file = coverage.setdefault(path, FileCoverage())
                for line in source.iter("line"):
                    number = int(line.attrib["nr"])
                    file.lines[number] = int(line.attrib["ci"]) > 0
                    covered = int(line.attrib["cb"])
                    if total := covered + int(line.attrib["mb"]):
                        file.add_branch(number, covered, total)
            for declared in package.iter("class"):
                path = _path(root, f"{package.attrib['name']}/{declared.get('sourcefilename')}")
                for method in declared.iter("method"):
                    counter = method.find("counter[@type='METHOD']")
                    if path in coverage and counter is not None and counter.get("covered") == "0":
                        coverage[path].add_uncalled(
                            method.attrib["name"], int(method.attrib["line"])
                        )
    except (KeyError, ValueError) as error:
        raise ReportError(f"JaCoCo 보고서의 형식이 다릅니다 ({error})") from error
    if not coverage:
        raise ReportError("JaCoCo 보고서에 파일이 하나도 없습니다")
    return _without_uncalled(coverage)


def _without_uncalled(coverage: Coverage) -> Coverage:
    """한 줄로 쓴 함수는 정의만 해도 실행된 줄로 나온다. 부르지 않은 함수의 첫 줄은 빼야 한다."""
    for file in coverage.values():
        file.lines.update(dict.fromkeys(file.uncalled & file.lines.keys(), False))
    return coverage


def _path(root: str, path: str) -> str:
    return posixpath.normpath(posixpath.join(root, path))


# --- 점검 결과 ---


@dataclass(frozen=True)
class Finding:
    rule: str
    path: str
    line: int  # 줄 정보가 없으면 0
    end_line: int
    message: str
    severity: float | None  # 도구가 매긴 점수(0~10)
    level: str
    commit: str  # 비밀키처럼 특정 커밋에서 찾은 경우


@dataclass(frozen=True)
class Scan:
    findings: tuple[Finding, ...]
    rules: frozenset[str]  # 실제로 실행한 규칙
    warnings: tuple[str, ...]


def read_sarif(content: bytes) -> Scan:
    findings: list[Finding] = []
    rules: set[str] = set()
    warnings: list[str] = []
    try:
        for run in json.loads(content)["runs"]:
            definitions = {rule["id"]: rule for rule in run["tool"]["driver"].get("rules", [])}
            rules.update(definitions)
            for invocation in run.get("invocations", []):
                for notice in invocation.get("toolExecutionNotifications", []):
                    warnings.append(str(notice["message"]["text"]))
            for result in run.get("results", []):
                findings.append(_finding(result, definitions.get(result["ruleId"], {})))
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as error:
        raise ReportError(f"SARIF로 읽을 수 없습니다 ({type(error).__name__}: {error})") from error
    return Scan(tuple(findings), frozenset(rules), tuple(warnings))


def _finding(result: dict[str, Any], rule: dict[str, Any]) -> Finding:
    location = result["locations"][0]["physicalLocation"]
    region = location.get("region", {})
    line = int(region.get("startLine", 0))
    score = rule.get("properties", {}).get("security-severity")
    level = result.get("level") or rule.get("defaultConfiguration", {}).get("level", "warning")
    return Finding(
        rule=str(result["ruleId"]),
        path=posixpath.normpath(str(location["artifactLocation"]["uri"])),
        line=line,
        end_line=int(region.get("endLine", line)),
        message=str(result["message"]["text"]),
        severity=None if score is None else float(score),
        level=str(level),
        commit=str(result.get("partialFingerprints", {}).get("commitSha", "")),
    )
