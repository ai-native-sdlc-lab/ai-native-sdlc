"""게이트 G1~G11과 릴리스 검사 R1~R3."""

import re
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from enum import StrEnum

from sdlc_gate.case import Case, SuiteResult
from sdlc_gate.evidence import Phase, Variant, tests_changed
from sdlc_gate.fields import RecordError
from sdlc_gate.findings import Item, dismissed, fingerprint, is_high, items, new_items
from sdlc_gate.gitrepo import Change, Tree
from sdlc_gate.lockfiles import mismatches
from sdlc_gate.records import (
    POLICY,
    RELEASES,
    ROOT,
    RULES,
    Defect,
    DefectKind,
    Mode,
    RequirementStatus,
    Suite,
    WorkKind,
    matches,
    read_policy,
    revised_requirements,
    rule_name,
)
from sdlc_gate.reports import Outcome, Scan, without_parameters
from sdlc_gate.scanning import BASE_RULES, GITLEAKS, HEAD_RULES, OSV, SEMGREP

# 커버리지 측정에서 코드를 빼는 표시. 정책의 coverage_exclude로만 뺄 수 있다.
_GAP = r"(?:[\s\ufeff]|/\*[\s\S]*?\*/|//[^\n]*\n)*"
_COVERAGE_IGNORE = re.compile(
    "|".join(
        (
            r"(?i:pragma[:\s]?\s*no\s*(cover|branch))",
            r"(?i:(v8|c8|istanbul)[\s\ufeff]+ignore|node:coverage[\s\ufeff]+(ignore|disable))",
            # vitest가 측정에서 빼는 코드: 소스 안의 테스트와, 변환하면서 만드는 이름
            rf"\bmeta\b[\s\S]{{0,300}}?\.{_GAP}vitest\b|\b(__vite\w*|_ts_decorate)\b",
            r"\bsourceMappingURL\s*=",
            # coverage.py는 `if TYPE_CHECKING:`과, `...`로 시작하는 함수를 뺀다
            r"\bTYPE_CHECKING\s*(:[^=\n]+)?:?=(?!=)|\b(as|for)\s+TYPE_CHECKING\b",
            r"^(?P<indent>[ \t]+)\.\.\.[^\n]*\n(?:[ \t]*\n)*(?P=indent)(?=\S)",
            # JaCoCo는 이름에 Generated가 든 애너테이션을 뺀다. JPA의 @GeneratedValue는 괜찮지만
            # 같은 이름을 직접 만들면 막는다
            rf"@{_GAP}(?!interface\b)[\w.]*Generated(?!Value\b)",
            rf"@{_GAP}interface{_GAP}\w*Generated",
        )
    ),
    re.MULTILINE,
)
_PARAMETERS = r"(?:\([^()]*(?:\([^()]*\)[^()]*)*\)|[\w$]+)"
# 변수에 바로 넣은 이름 없는 함수: `const a = (b) => …`, `Function<A, B> a = b -> …`
_ASSIGNED_FUNCTION = re.compile(
    rf"^(?:[^(]*|\s*(?:export\s+)?(?:const|let|var)\s.*)=\s*(?:async\s*)?"
    rf"(?:function\b|{_PARAMETERS}\s*(?::[^=;]+)?[=-]>)"
)
# 코드가 없어 커버리지 결과에 나오지 않는 파일
_DECLARATION = re.compile(r"(^|/)(package|module)-info\.java$")
_COMMENT = re.compile(r"\s*($|#|//|/?\*)")
_LONG_UNMEASURED = 10

_CODE = re.compile(r"\.(py|[cm]?[jt]sx?|vue|svelte|java|kt|go|rb|rs|php|cs)$", re.IGNORECASE)
# Semgrep은 이 밖의 확장자를 말없이 건너뛴다. `.mts`와 대문자 `.TS`도 그렇다.
_ANALYSED = re.compile(r"\.(py|[cm]?js|jsx|tsx?|java|kt|go|rb|rs|php|cs)$")


class Status(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    UNKNOWN = "unknown"  # 평가 못 함. 실패와 똑같이 막는다


@dataclass(frozen=True)
class Problem:
    key: str  # 예외가 이 이름으로 가리킨다
    message: str
    status: Status = Status.FAIL
    waivable: bool = True


@dataclass(frozen=True)
class Result:
    gate: str
    title: str
    summary: str
    problems: tuple[Problem, ...] = ()
    approvals: tuple[str, ...] = ()  # 사람이 승인해야 병합되는 것. 승인 기록에 모두 남긴다
    notes: tuple[str, ...] = ()  # 막지는 않지만 검토하는 사람이 알아야 할 것

    @property
    def status(self) -> Status:
        found = {problem.status for problem in self.problems}
        if Status.FAIL in found:
            return Status.FAIL
        return Status.UNKNOWN if found else Status.PASS


def _unknown(key: str, message: str, waivable: bool = True) -> Problem:
    return Problem(key, message, Status.UNKNOWN, waivable)


_NO_SCAN = _unknown("scan", "점검 결과가 없습니다", waivable=False)


# --- G1 증거 ---


def check_evidence(case: Case) -> Result:
    problems = [_unknown("evidence", text, waivable=False) for text in case.evidence.problems]
    problems += [Problem("records", text, waivable=False) for text in case.after.errors]
    if not case.repo.contains(case.head.commit, case.base.commit):
        text = "기본 브랜치의 최신 커밋을 담고 있지 않습니다. 먼저 합쳐 주세요"
        problems.append(Problem("outdated", text, waivable=False))
    added = {change.new for change in case.changes if change.new}
    problems += [
        _unknown(f"unlisted:{path}", f"정책에 분류되지 않아 어떻게 검사할지 모르는 파일: {path}")
        for path in sorted(added)
        if not case.policy.is_listed(path)
    ]
    problems += [
        _unknown(f"reference:{path}", f"심볼릭 링크와 서브모듈은 검사하지 못합니다: {path}")
        for path in case.head.references
        if path in added
    ]
    try:
        read_policy(case.head)
    except RecordError as error:
        problems.append(Problem("policy", str(error), waivable=False))

    approvals = []
    for label, patterns in (
        ("판정 기준", (POLICY, f"{RULES}/**")),
        ("CI 설정", (".github/**",)),
        ("테스트와 빌드 설정", case.policy.settings_paths),
    ):
        if changed := [path for path in case.changed_paths if matches(path, patterns)]:
            approvals.append(f"{label}이 바뀌었습니다: {', '.join(changed)}")
    notes = [
        f"지운 기록: {change.old}"
        for change in case.changes
        if change.old and change.old.startswith(f"{ROOT}/") and change.old != change.new
    ]
    count = len(case.evidence.suites) + len(case.evidence.scans)
    summary = f"실행 기록 {count}건"
    return Result("G1", "증거", summary, tuple(problems), tuple(approvals), tuple(notes))


# --- G2 테스트 ---


def check_tests(case: Case) -> Result:
    problems: list[Problem] = []
    approvals: list[str] = []
    notes: list[str] = []
    counts = {outcome: 0 for outcome in Outcome}
    for suite in case.policy.suites:
        head = case.evidence.suite(Variant.HEAD, suite)
        if head.tests is None:
            status = Status.FAIL if head.broken_build else Status.UNKNOWN
            problems.append(Problem(suite.name, f"{suite.name}: {head.trouble}", status, False))
            continue
        for outcome in head.tests.values():
            counts[outcome] += 1
        problems += _failures(suite, head)

        base = case.evidence.suite(Variant.BASE, suite)
        if base.tests is None:
            text = f"{suite.name}: 기본 브랜치와 비교할 수 없습니다. {base.trouble}"
            problems.append(_unknown(f"{suite.name}:base", text))
            continue
        problems += [
            Problem(f"skipped:{test}", f"새로 건너뛴 테스트: {test}")
            for test, outcome in head.tests.items()
            if outcome is Outcome.SKIPPED and base.tests.get(test) is not Outcome.SKIPPED
        ]
        before = Counter(without_parameters(test) for test in base.tests)
        after = Counter(without_parameters(test) for test in head.tests)
        declared = case.work.removed_tests if case.work else {}
        for test in sorted(test for test in before if after[test] < before[test]):
            if after[test]:
                notes.append(f"경우가 줄어든 테스트: {test} ({before[test]}개 → {after[test]}개)")
            elif test in declared:
                approvals.append(f"지운 테스트: {test} (이유: {declared[test]})")
            else:
                text = (
                    f"사라진 테스트: {test}. 의도했다면 작업 기록의 removed_tests에 이유를 적습니다"
                )
                problems.append(Problem(f"removed:{test}", text))
    summary = f"통과 {counts[Outcome.PASSED]}, 실패 {counts[Outcome.FAILED]}, "
    summary += f"건너뜀 {counts[Outcome.SKIPPED]}"
    return Result("G2", "테스트", summary, tuple(problems), tuple(approvals), tuple(notes))


def _failures(suite: Suite, head: SuiteResult) -> Iterator[Problem]:
    failed = [test for test, outcome in (head.tests or {}).items() if outcome is Outcome.FAILED]
    for test in failed:
        yield Problem(f"failed:{test}", f"실패한 테스트: {test}", waivable=False)
    for execution in head.failed:
        if execution.phase is Phase.TEST and failed:
            continue  # 실패한 테스트로 이미 설명된다
        command = " ".join(execution.argv)
        text = f"{suite.name}: `{command}`이(가) 실패했습니다 (종료 코드 {execution.exit_code})"
        yield Problem(f"{suite.name}:command:{command}", text, waivable=False)


# --- G3 기존 테스트 ---


def check_existing_tests(case: Case) -> Result:
    problems: list[Problem] = []
    approvals: list[str] = []
    checked = 0
    revised = revised_requirements(case.before, case.after)
    declared = case.work.removed_tests if case.work and revised else {}
    for suite in case.policy.suites:
        variant = Variant.OLD_TESTS if tests_changed(suite, case.changes) else Variant.HEAD
        base = case.evidence.suite(Variant.BASE, suite)
        after = case.evidence.suite(variant, suite)
        if base.tests is None or after.tests is None:
            text = f"{suite.name}: 기존 테스트를 PR 코드에 돌리지 못했습니다. "
            problems.append(_unknown(suite.name, text + (base.trouble or after.trouble)))
            continue
        for test, outcome in base.tests.items():
            if outcome is not Outcome.PASSED:
                continue
            checked += 1
            if after.tests.get(test) is Outcome.PASSED:
                continue
            # 연결도 기본 브랜치의 것만 본다. PR이 새로 연결한 요구사항은 이유가 되지 않는다.
            reasons = {name for name in revised if _covers(case.before.links.get(name, ()), test)}
            if reasons:
                approvals.append(
                    f"요구사항 변경으로 깨진 기존 테스트: {test} ({', '.join(sorted(reasons))})"
                )
            elif test not in after.tests and without_parameters(test) in declared:
                approvals.append(f"기능과 함께 없애 PR 코드에서 돌리지 않은 테스트: {test}")
            else:
                text = f"PR 코드에서 깨진 기존 테스트: {test}. 연결된 요구사항의 뜻이 그대로입니다"
                problems.append(Problem(test, text))
    notes = []
    for change in case.changes:
        if change.old and case.policy.is_test(change.old):
            count = case.repo.removed_line_count(case.base.commit, case.head.commit, change)
            if change.new is None:
                notes.append(f"지운 테스트 파일: {change.old}")
            elif count:
                notes.append(f"고친 기존 테스트: {change.old} (지우거나 바꾼 줄 {count}개)")
    summary = f"기존 테스트 {checked}개 확인"
    return Result("G3", "기존 테스트", summary, tuple(problems), tuple(approvals), tuple(notes))


def _covers(links: Iterable[str], test: str) -> bool:
    return any(_linked(link, test) for link in links)


def _linked(link: str, test: str) -> bool:
    return link in (test, without_parameters(test))


# --- G4 커버리지 ---


def check_coverage(case: Case) -> Result:
    problems: list[Problem] = []
    notes: list[str] = []
    summaries = []
    problems += _ignored_lines(case)
    for suite in case.policy.suites:
        head = case.evidence.suite(Variant.HEAD, suite)
        base = case.evidence.suite(Variant.BASE, suite)
        if head.coverage is None:
            problems.append(_unknown(suite.name, f"{suite.name}: {head.coverage_trouble}"))
            continue

        lines, branches = [0, 0], [0, 0]
        for change in case.changes:
            if change.new is None or not suite.is_measured(change.new):
                continue
            # 측정하지 않던 파일을 옮겨 왔다면 모두 새로 쓴 줄로 본다.
            moved_in = change.old is not None and not suite.is_measured(change.old)
            written = Change(None, change.new) if moved_in else change
            added = case.repo.added_lines(case.base.commit, case.head.commit, written)
            file = head.coverage.get(change.new)
            if file is None:
                if added and not _DECLARATION.search(change.new):
                    text = f"커버리지 결과에 없는 파일: {change.new}"
                    problems.append(_unknown(f"missing:{change.new}", text))
                continue
            source = case.head.text(change.new).split("\n")
            for number in added & file.lines.keys():
                lines[0] += file.lines[number] and not (
                    number in file.uncalled_unnamed
                    and _ASSIGNED_FUNCTION.search(source[number - 1])
                )
                lines[1] += 1
            notes += [
                f"커버리지가 재지 않은 구간: {change.new}:{first}-{last}"
                for first, last in _unmeasured(added - file.lines.keys(), source)
            ]
            for number in added & file.branches.keys():
                branches[0] += file.branches[number][0]
                branches[1] += file.branches[number][1]

        policy = case.policy
        for kind, label, (covered, total), minimum in (
            ("lines", "바뀐 줄", lines, policy.changed_line_percent),
            ("branches", "바뀐 분기", branches, policy.changed_branch_percent),
        ):
            if total and 100 * covered / total < minimum:
                text = f"{suite.name}: {label} {covered}/{total} ({100 * covered / total:.1f}%)"
                text += f"만 테스트했습니다. 기준은 {minimum:g}%입니다"
                problems.append(Problem(f"{suite.name}:{kind}", text))

        after = _line_percent(suite, head)
        if base.coverage is None:
            text = f"{suite.name}: 기본 브랜치와 비교할 수 없습니다. {base.coverage_trouble}"
            problems.append(_unknown(f"{suite.name}:base", text))
        elif (before := _line_percent(suite, base)) - after > policy.max_coverage_drop:
            text = f"{suite.name}: 전체 줄 커버리지가 {before:.1f}%에서 {after:.1f}%로 떨어졌습니다"
            problems.append(Problem(f"{suite.name}:total", text))
        summaries.append(
            f"{suite.name} 줄 {lines[0]}/{lines[1]}, 분기 {branches[0]}/{branches[1]}, "
            f"전체 {after:.1f}%"
        )
    summary = "바뀐 " + " · ".join(summaries)
    return Result("G4", "커버리지", summary, tuple(problems), notes=tuple(notes))


def _unmeasured(numbers: set[int], source: list[str]) -> Iterator[tuple[int, int]]:
    """측정되지 않은 코드가 길게 이어진 구간. 형식 선언일 수도, 측정을 피한 코드일 수도 있다."""
    start = 0
    for number in sorted(numbers):
        if number - 1 not in numbers:
            start = number
        if number + 1 not in numbers:
            code = [line for line in source[start - 1 : number] if not _COMMENT.match(line)]
            if len(code) >= _LONG_UNMEASURED:
                yield start, number


def _line_percent(suite: Suite, result: SuiteResult) -> float:
    measured = [f.lines for p, f in (result.coverage or {}).items() if suite.is_measured(p)]
    total = sum(len(lines) for lines in measured)
    return 100 * sum(sum(lines.values()) for lines in measured) / total if total else 100.0


def _ignored_lines(case: Case) -> Iterator[Problem]:
    """커버리지 측정을 끄는 표시. 측정에서 빼려면 정책의 coverage_exclude에 적어야 한다."""
    for change in case.changes:
        if change.new and any(suite.is_measured(change.new) for suite in case.policy.suites):
            added = case.repo.added_lines(case.base.commit, case.head.commit, change)
            text = case.head.text(change.new)
            for found in _COVERAGE_IGNORE.finditer(text):
                first = text.count("\n", 0, found.start()) + 1
                if added & set(range(first, first + found.group().count("\n") + 1)):
                    message = f"커버리지 측정을 끄는 표시: {change.new}:{first}"
                    yield Problem(f"ignored:{change.new}", message)


# --- G5 요구사항 추적 ---


def check_requirements(case: Case) -> Result:
    outcomes = _all_tests(case, Variant.HEAD)
    requirements, links = case.after.requirements, case.after.links
    problems = [
        Problem(name, f"requirements.toml에 없는 요구사항: {name}")
        for name in links
        if name not in requirements
    ]
    active = [r for r in requirements.values() if r.status is RequirementStatus.ACTIVE]
    for requirement in active:
        label = f"{requirement.id} {requirement.title}"
        tests = links.get(requirement.id, ())
        if not tests:
            problems.append(Problem(requirement.id, f"{label}: 연결된 테스트가 없습니다"))
        for link in tests:
            found = [outcome for test, outcome in outcomes.items() if _linked(link, test)]
            if not found or set(found) != {Outcome.PASSED}:
                reason = "통과하지 못했습니다" if found else "실행되지 않았습니다"
                problems.append(Problem(requirement.id, f"{label}: {link}이(가) {reason}"))
    removed = sorted(case.before.requirements.keys() - requirements.keys())
    approvals = [f"지운 요구사항: {name}" for name in removed]
    approvals += [
        f"바뀐 요구사항: {name} {edit}"
        for name, old in case.before.requirements.items()
        for edit in _edits(old, requirements.get(name, old), tuple(vars(old)))
    ]
    notes = [
        f"{name}의 연결에서 뺀 테스트: {test}"
        for name, tests in case.before.links.items()
        for test in tests
        if name in requirements and test not in links.get(name, ())
    ]
    failing = {problem.key for problem in problems}
    planned = len(requirements) - len(active)
    summary = f"요구사항 {len(active)}개 중 {sum(r.id not in failing for r in active)}개 확인"
    summary += f", 예정 {planned}개" if planned else ""
    return Result("G5", "요구사항 추적", summary, tuple(problems), tuple(approvals), tuple(notes))


def _edits(old: object, new: object, names: tuple[str, ...]) -> Iterator[str]:
    for name in names:
        before, after = getattr(old, name), getattr(new, name)
        if before != after:
            yield f"{name} ({before} → {after})"


def _all_tests(case: Case, variant: Variant) -> dict[str, Outcome]:
    results = (case.evidence.suite(variant, suite).tests for suite in case.policy.suites)
    return {test: outcome for tests in results for test, outcome in (tests or {}).items()}


# --- G6 취약점, G7 비밀키, G8 의존성 ---


def check_vulnerabilities(case: Case) -> Result:
    before, after = _scans(case, SEMGREP)
    if before is None or after is None:
        return Result("G6", "취약점", "점검 못 함", (_NO_SCAN,))
    new = new_items(
        [f for f in before.findings if not _is_recurrence(f.rule)],
        [f for f in after.findings if not _is_recurrence(f.rule)],
        case.base, case.head, case.changes,
    )  # fmt: skip
    changed = sorted({change.new for change in case.changes if change.new})
    skipped = [w for w in after.warnings if any(path in w for path in changed)]
    problems = [_unknown("incomplete", f"바뀐 파일을 다 분석하지 못했습니다: {w}") for w in skipped]
    problems += [
        _unknown(f"unsupported:{path}", f"점검 도구가 읽지 못하는 코드입니다: {path}")
        for path in changed
        if (case.policy.is_source(path) or _CODE.search(path)) and not _ANALYSED.search(path)
    ]
    return _new_findings(case, "G6", "취약점", new, after, problems)


def check_dependencies(case: Case) -> Result:
    before, after = _scans(case, OSV)
    if before is None or after is None:
        return Result("G8", "의존성", "점검 못 함", (_NO_SCAN,))
    new = new_items(before.findings, after.findings, case.base, case.head, case.changes)
    problems = [
        _unknown(f"lockfile:{name}", f"{path}: 버전과 내려받을 파일이 맞지 않는 패키지: {name}")
        for path in (change.new for change in case.changes if change.new)
        for name in mismatches(path, case.base, case.head)
    ]
    return _new_findings(case, "G8", "의존성", new, after, problems)


def _new_findings(
    case: Case, gate: str, title: str, new: list[Item], after: Scan, problems: list[Problem]
) -> Result:
    excess = _beyond_approval(items(after.findings, case.head), case)
    repeated = Counter(item.fingerprint for item in new)
    high = [item for item in new if is_high(item.finding, case.policy)]
    blocking = [item for item in high if item.fingerprint in excess]
    problems += [
        Problem(item.fingerprint, f"새로 생긴 심각도 높은 항목: {item.finding.rule} ({item.place})")
        for item in blocking
    ]
    notes = [
        f"똑같은 항목이 {count}곳 있습니다. 오탐이면 결함 기록에 이름을 {count}번 적습니다: {name}"
        for name, count in repeated.items()
        if count > 1 and name in {item.fingerprint for item in blocking}
    ]
    approvals = [
        f"오탐이나 낮은 심각도로 처리한 항목: {item.finding.rule} ({item.place})"
        for item in high
        if item.fingerprint not in excess
    ]
    notes += [
        f"새로 생긴 보통 이하 항목: {item.finding.rule} ({item.place})"
        for item in new
        if item not in high
    ]
    summary = f"새 항목 {len(new)}건, 막는 항목 {len(blocking)}건"
    return Result(gate, title, summary, tuple(problems), tuple(approvals), tuple(notes))


def _beyond_approval(found: list[Item], case: Case) -> set[str]:
    """오탐 등으로 승인받은 수보다 많이 나온 항목."""
    approved = dismissed(case.after)
    counts = Counter(item.fingerprint for item in found)
    return {name for name, count in counts.items() if count > approved[name]}


def check_secrets(case: Case) -> Result:
    scan = case.evidence.scans.get((GITLEAKS, "head"))
    if scan is None:
        return Result("G7", "비밀키", "점검 못 함", (_NO_SCAN,))
    allowed = dismissed(case.after)
    found = {}
    for finding in scan.findings:
        tree = case.repo.tree(finding.commit or case.head.commit)
        content = tree.text(finding.path, finding.line, finding.end_line)
        if content.strip() and _is_known(case, tree, finding.path, content):
            continue
        found[fingerprint(finding, tree)] = finding
    problems = [
        Problem(
            key,
            f"비밀키로 보이는 값: {finding.path}:{finding.line} "
            f"(커밋 {finding.commit[:10]}, {finding.rule}). 키를 폐기하고 커밋 이력에서도 지웁니다",
        )
        for key, finding in found.items()
        if key not in allowed
    ]
    approvals = [f"오탐으로 처리한 비밀키: {found[key].path}" for key in found if key in allowed]
    return Result("G7", "비밀키", f"새 항목 {len(found)}건", tuple(problems), tuple(approvals))


def _is_known(case: Case, tree: Tree, path: str, content: str) -> bool:
    """이 PR이 새로 넣은 값이 아닌지."""
    longest = max(content.split("\n"), key=len).strip()
    if content in case.base.text(path) or (
        "\0" not in longest and case.repo.has_line(case.base.commit, longest)
    ):
        return True
    if content in case.head.text(path):
        return False
    # 기본 브랜치에서 지운 값도, 지우기 전의 커밋을 합치면 다시 보인다.
    parents = case.repo.parents(tree.commit)
    return len(parents) > 1 and any(
        content in case.repo.tree(parent).text(path)
        for parent in parents
        if case.repo.contains(case.base.commit, parent)
    )


def _scans(case: Case, tool: str) -> tuple[Scan | None, Scan | None]:
    return case.evidence.scans.get((tool, "base")), case.evidence.scans.get((tool, "head"))


# --- G9 수정 증명 ---


def check_fix_proof(case: Case) -> Result:
    problems = [
        Problem(f"deleted:{name}", f"결함 기록을 지웠습니다: {name}")
        for name in case.before.defects.keys() - case.after.defects.keys()
    ]
    before = _all_tests(case, Variant.NEW_TESTS)
    after = _all_tests(case, Variant.HEAD)
    unusable = [
        f"{suite.name}: {result.trouble}"
        for suite in case.policy.suites
        if (result := case.evidence.suite(Variant.NEW_TESTS, suite)).tests is None
    ]
    proved = 0
    for defect in case.fixed_defects:
        found = list(_unproved(defect, before, after, unusable))
        problems += found
        proved += not found
    approvals = [
        f"바뀐 결함 기록: {name} {edit}"
        for name, old in case.before.defects.items()
        for edit in _edits(old, case.after.defects.get(name, old), ("kind", "severity", "status"))
    ]
    if not case.fixed_defects:
        return Result("G9", "수정 증명", "고친 결함 없음", tuple(problems), tuple(approvals))
    messages = {
        test: message
        for suite in case.policy.suites
        for test, message in case.evidence.suite(Variant.NEW_TESTS, suite).messages.items()
    }
    approvals += [
        f"{defect.id}: {test}이(가) 수정 전 코드에서 실패한 이유: {message or '메시지 없음'}"
        for defect in case.fixed_defects
        for test, message in messages.items()
        if _covers(defect.regression_tests, test)
    ]
    summary = f"결함 {len(case.fixed_defects)}건 중 {proved}건 증명"
    return Result("G9", "수정 증명", summary, tuple(problems), tuple(approvals))


def _unproved(
    defect: Defect, before: dict[str, Outcome], after: dict[str, Outcome], unusable: list[str]
) -> Iterator[Problem]:
    if not defect.regression_tests:
        yield Problem(defect.id, f"{defect.id}: 결함 기록에 regression_tests가 없습니다")
    for link in defect.regression_tests:
        now = {outcome for test, outcome in after.items() if _linked(link, test)}
        then = {outcome for test, outcome in before.items() if _linked(link, test)}
        if now != {Outcome.PASSED}:
            yield Problem(
                defect.id, f"{defect.id}: {link}이(가) 수정한 코드에서 통과하지 못했습니다"
            )
        elif not then:
            reason = " / ".join(unusable) or "실행되지 않았습니다"
            text = f"{defect.id}: {link}을(를) 수정 전 코드에서 확인하지 못했습니다. {reason}"
            yield _unknown(defect.id, text)
        elif Outcome.FAILED not in then:
            text = (
                f"{defect.id}: {link}이(가) 수정 전 코드에서도 통과합니다. 결함을 재현하지 못합니다"
            )
            yield Problem(defect.id, text)


# --- G10 재발 방지 ---


def check_recurrence(case: Case) -> Result:
    rules = {rule_name(path): path for path in case.before.rules | case.after.rules}
    problems = [
        Problem(f"deleted:{path}", f"재발 방지 규칙을 지웠습니다: {path}")
        for path in case.before.rules.keys() - case.after.rules.keys()
    ]
    before, after = _scans(case, SEMGREP)
    if before is None or after is None:
        problems.append(_NO_SCAN)
        return Result("G10", "재발 방지", "점검 못 함", tuple(problems))

    executed = {_recurrence_name(rule) for rule in after.rules if _is_recurrence(rule)}
    problems += [
        _unknown(f"unexecuted:{path}", f"실행되지 않은 규칙: {path}")
        for name, path in rules.items()
        if name not in executed
    ]
    hits = [item for item in items(after.findings, case.head) if _is_recurrence(item.finding.rule)]
    problems += [
        Problem(
            f"{_recurrence_name(item.finding.rule)}|{item.fingerprint.split('|', 1)[1]}",
            f"고쳤던 문제가 다시 나타남: {_recurrence_name(item.finding.rule)} ({item.place})",
        )
        for item in hits
    ]
    found_before = {_recurrence_name(f.rule) for f in before.findings if _is_recurrence(f.rule)}
    for defect in case.fixed_defects:
        if defect.kind is not DefectKind.VULNERABILITY:
            continue
        path = f"{RULES}/{defect.rule}"
        if path not in case.after.rules:
            problems.append(Problem(defect.id, f"{defect.id}: 재발 방지 규칙이 없습니다"))
        elif rule_name(path) not in found_before:
            text = f"{defect.id}: {path}이(가) 수정 전 코드의 취약점을 찾지 못합니다"
            problems.append(Problem(defect.id, text))
    summary = f"규칙 {len(rules)}개 실행, 걸린 곳 {len(hits)}건"
    return Result("G10", "재발 방지", summary, tuple(problems))


def _is_recurrence(rule: str) -> bool:
    return rule.startswith((f"{BASE_RULES}.", f"{HEAD_RULES}."))


def _recurrence_name(rule: str) -> str:
    return rule.split(".")[1]


# --- G11 작업 기록 ---


def check_work(case: Case) -> Result:
    work = case.work
    if work is None:
        text = f"이 PR의 작업 기록이 {len(case.works)}개입니다. 하나만 더하거나 고쳐야 합니다"
        return Result("G11", "작업 기록", "없음", (Problem("work", text, waivable=False),))

    def problem(key: str, text: str) -> Problem:
        return Problem(key, text, waivable=False)

    problems = []
    if work.mode.autonomy > case.policy.max_mode.autonomy:
        allowed = _MODE_NAMES[case.policy.max_mode]
        text = (
            f"{_MODE_NAMES[work.mode]} 모드는 허용되지 않습니다. 이 프로젝트는 {allowed}까지입니다"
        )
        problems.append(problem("mode", text))
    sensitive = [p for p in case.changed_paths if matches(p, case.policy.sensitive_paths)]
    if sensitive and work.mode is not Mode.MANUAL:
        text = f"민감한 파일을 바꾸면 수동 모드여야 합니다: {', '.join(sensitive)}"
        problems.append(problem("sensitive", text))

    unknown = [name for name in work.requirements if name not in case.after.requirements]
    unknown += [name for name in work.defects if name not in case.after.defects]
    if unknown:
        problems.append(problem("reference", f"기록에 없는 ID: {', '.join(unknown)}"))
    if work.kind is WorkKind.FEATURE and not work.requirements:
        problems.append(problem("requirement", "기능 작업에는 요구사항 ID가 필요합니다"))
    if work.fixes_defects and not work.defects:
        problems.append(problem("defect", "수정 작업에는 결함 ID가 필요합니다"))
    sources = [path for path in case.changed_paths if case.policy.is_source(path)]
    if work.kind in (WorkKind.CHORE, WorkKind.RELEASE) and sources:
        text = f"{_KIND_NAMES[work.kind]} 작업은 코드를 바꿀 수 없습니다: {', '.join(sources)}"
        problems.append(problem("kind", text))

    notes = [
        f"확인 지점 {point.name}: {_CHECKPOINT_NAMES[point.result]}"
        + (f" ({point.note})" if point.note else "")
        for point in work.checkpoints
    ]
    if work.mode is Mode.MANUAL and not work.checkpoints:
        notes.append("수동 모드인데 단계마다 사람이 확인했는지 적은 기록이 없습니다")
    summary = f"{work.id} · {_KIND_NAMES[work.kind]} · {_MODE_NAMES[work.mode]} 모드"
    return Result("G11", "작업 기록", summary, tuple(problems), notes=tuple(notes))


_MODE_NAMES = {"manual": "수동", "standard": "기본", "autonomous": "자율"}
_KIND_NAMES = {
    "feature": "기능",
    "bug": "버그 수정",
    "vulnerability": "취약점 수정",
    "refactor": "리팩터링",
    "chore": "코드 외 변경",
    "release": "릴리스",
}
_CHECKPOINT_NAMES = {"confirmed": "확인함", "skipped": "건너뜀", "simulated": "모의 승인"}


# --- 릴리스 ---


def is_release(case: Case) -> bool:
    """릴리스 요청 파일을 더하거나 고치는 PR, 또는 작업 기록에 릴리스라고 적은 PR인지."""
    written = [change.new for change in case.changes if change.new]
    return any(path.startswith(f"{RELEASES}/") for path in written) or any(
        work.kind is WorkKind.RELEASE for work in case.works
    )


def check_open_vulnerabilities(case: Case) -> Result:
    problems = [
        Problem(defect.id, f"해결하지 않은 취약점: {defect.id} {defect.title}")
        for defect in case.after.defects.values()
        if defect.kind is DefectKind.VULNERABILITY and defect.is_open and defect.severity.is_high
    ]
    for tool in (SEMGREP, OSV):
        scan = case.evidence.scans.get((tool, "head"))
        if scan is None:
            problems.append(_unknown(tool, f"{tool} 점검 결과가 없습니다"))
            continue
        found = items(scan.findings, case.head)
        excess = _beyond_approval(found, case)
        problems += [
            Problem(
                item.fingerprint, f"남아 있는 심각도 높은 항목: {item.finding.rule} ({item.place})"
            )
            for item in {item.fingerprint: item for item in found}.values()
            if is_high(item.finding, case.policy)
            and item.fingerprint in excess
            and not _is_recurrence(item.finding.rule)
        ]
    return Result("R1", "남은 취약점", f"{len(problems)}건", tuple(problems))


def check_expired_waivers(case: Case) -> Result:
    expired = [w for w in case.after.waivers.values() if w.expires < case.today]
    problems = [
        Problem(waiver.id, f"만료된 예외: {waiver.id} ({waiver.expires})", waivable=False)
        for waiver in expired
    ]
    summary = f"예외 {len(case.after.waivers)}건, 만료 {len(expired)}건"
    return Result("R2", "만료된 예외", summary, tuple(problems))


def check_planned_requirements(case: Case) -> Result:
    planned = [
        requirement
        for requirement in case.after.requirements.values()
        if requirement.status is RequirementStatus.PLANNED
    ]
    problems = [Problem(r.id, f"아직 만들지 않은 요구사항: {r.id} {r.title}") for r in planned]
    return Result("R3", "남은 요구사항", f"{len(planned)}건", tuple(problems))


CHECKS = (
    check_evidence,
    check_tests,
    check_existing_tests,
    check_coverage,
    check_requirements,
    check_vulnerabilities,
    check_secrets,
    check_dependencies,
    check_fix_proof,
    check_recurrence,
    check_work,
)
RELEASE_CHECKS = (check_open_vulnerabilities, check_expired_waivers, check_planned_requirements)
