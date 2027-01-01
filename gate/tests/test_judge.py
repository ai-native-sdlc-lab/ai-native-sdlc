"""손으로 만든 증거로 게이트마다 통과와 실패를 확인한다."""

import datetime
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from conftest import Project

from sdlc_gate import __version__
from sdlc_gate.checks import Status
from sdlc_gate.evidence import (
    SCANS,
    TESTS,
    Execution,
    Manifest,
    ScanRun,
    TestRun,
    Variant,
    commands_for,
    store,
    write_manifest,
)
from sdlc_gate.judge import Judgement, judge
from sdlc_gate.listing import list_findings
from sdlc_gate.records import read_policy
from sdlc_gate.report import as_json, as_markdown

TODAY = datetime.date(2027, 1, 1)
START, END = "2027-01-01T00:00:00+00:00", "2027-01-01T00:00:01+00:00"

POLICY = """
max_mode = "standard"
sensitive_paths = ["src/auth.py"]
settings_paths = ["setup.cfg", "package-lock.json"]
other_paths = ["README.md", "config.txt", "docs/**"]
[[suites]]
name = "api"
setup = [["install"]]
build = [["build"]]
test = [["pytest"]]
checks = [["lint"]]
junit = "junit.xml"
coverage = "lcov.info"
sources = ["src/**/*.py"]
tests = ["tests/**"]
[suites.coverage_exclude]
"src/main.py" = "시작 코드"
"""
REQUIREMENTS = '[[requirements]]\nid = "R-1"\ntitle = "더하기"\nsource = "README.md"\n'
TRACE = '[links]\n"R-1" = ["api::m::add"]\n'
CODE = "def add(a, b):\n    return a + b\n"
WORK = 'id = "W-1"\ntitle = "t"\nkind = "{kind}"\nmode = "standard"\n'
DEFECT = """
id = "D-1"
title = "결함"
kind = "{kind}"
severity = "high"
status = "{status}"
location = "src/a.py:1"
found_by = "semgrep"
regression_tests = ["api::m::new"]
"""


class Pr:
    """기본 브랜치와 PR, 그리고 손으로 만든 증거. 그대로 판정하면 통과한다."""

    def __init__(self, project: Project, evidence: Path) -> None:
        self.project = project
        self.evidence = evidence
        self.base: dict[str, str | None] = {
            ".sdlc/policy.toml": POLICY,
            ".sdlc/requirements.toml": REQUIREMENTS,
            ".sdlc/trace.toml": TRACE,
            "src/a.py": CODE,
            "tests/test_a.py": "old",
        }
        self.head: dict[str, str | None] = {".sdlc/work/W-1.toml": WORK.format(kind="refactor")}
        old = {"add": "passed", "zero": "passed"}
        self.tests: dict[Variant, dict[str, str] | None] = {v: dict(old) for v in Variant}
        self.covered: dict[Variant, dict[str, dict[int, bool]]] = {
            v: {"src/a.py": {1: True, 2: True}} for v in Variant
        }
        self.branches = ""
        self.exit_codes: dict[tuple[Variant, str], int | None] = {}
        self.findings: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self.rules: dict[str, list[dict[str, Any]]] = {}
        self.warnings: list[str] = []

    def fix(self, kind: str = "bug") -> None:
        """결함 D-1을 고치는 PR로 바꾼다."""
        self.base[".sdlc/defects/D-1.toml"] = DEFECT.format(kind=kind, status="confirmed")
        self.head[".sdlc/defects/D-1.toml"] = DEFECT.format(kind=kind, status="closed")
        self.head[".sdlc/work/W-1.toml"] = WORK.format(kind=kind) + 'defects = ["D-1"]\n'
        self.head["tests/test_a.py"] = "new"
        self.tests[Variant.HEAD] = {"add": "passed", "zero": "passed", "new": "passed"}
        self.tests[Variant.NEW_TESTS] = {"add": "passed", "zero": "passed", "new": "failure"}

    def commit(self) -> tuple[str, str]:
        base = self.project.commit(self.base)
        head = self.project.commit(self.head)
        return base, head

    def collect(self, base: str, head: str) -> None:
        policy = read_policy(self.project.repo.tree(base))
        runs = tuple(self._test_run(variant, policy.suites[0]) for variant in Variant)
        write_manifest(self.evidence, TESTS, Manifest(base, head, __version__, runs))
        scans = [("semgrep", "base"), ("semgrep", "head"), ("osv-scanner", "base")]
        scans += [("osv-scanner", "head"), ("gitleaks", "head")]
        write_manifest(
            self.evidence,
            SCANS,
            Manifest(base, head, __version__, tuple(self._scan(*s) for s in scans)),
        )

    def _test_run(self, variant: Variant, suite: Any) -> TestRun:
        executions = []
        for phase, argv in commands_for(variant, suite):
            code = self.exit_codes.get((variant, argv[0]), 0)
            executions.append(Execution(phase, argv, code, START, END))
            if executions[-1].stops_run:
                return TestRun(variant, suite.name, tuple(executions), (), ())
        junit = coverage = ()
        tests = self.tests[variant]
        if tests is not None:
            cases = "".join(
                f'<testcase classname="m" name="{name}">'
                f"{'' if result == 'passed' else f'<{result} message="3 != 4"/>'}</testcase>"
                for name, result in tests.items()
            )
            xml = f"<testsuite>{cases}</testsuite>".encode()
            junit = (store(self.evidence, f"{variant}/junit.xml", xml),)  # type: ignore[assignment]
            lcov = "".join(
                f"SF:{path}\n{''.join(f'DA:{n},{int(hit)}\n' for n, hit in lines.items())}"
                for path, lines in self.covered[variant].items()
            )
            lcov += self.branches
            coverage = (store(self.evidence, f"{variant}/lcov.info", lcov.encode()),)  # type: ignore[assignment]
        return TestRun(variant, suite.name, tuple(executions), junit, coverage)

    def _scan(self, tool: str, target: str) -> ScanRun:
        notices = [{"message": {"text": warning}} for warning in self.warnings]
        run = {
            "tool": {"driver": {"rules": self.rules.get(tool, [])}},
            "invocations": [{"toolExecutionNotifications": notices}],
            "results": self.findings.get((tool, target), []),
        }
        content = json.dumps({"runs": [run]}).encode()
        result = store(self.evidence, f"{tool}-{target}.sarif", content)
        return ScanRun(tool, "1.0.0", target, 0, START, END, result)

    def judge(self) -> Judgement:
        base, head = self.commit()
        self.collect(base, head)
        return judge(self.project.repo, base, head, self.evidence, TODAY)


@pytest.fixture
def pr(project: Project, tmp_path: Path) -> Pr:
    return Pr(project, tmp_path / "evidence")


def finding(
    rule: str, path: str, line: int = 1, text: str = "m", level: str = "error", commit: str = ""
) -> dict[str, Any]:
    location = {"artifactLocation": {"uri": path}, "region": {"startLine": line}}
    return {
        "ruleId": rule,
        "level": level,
        "message": {"text": text},
        "locations": [{"physicalLocation": location}],
        "partialFingerprints": {"commitSha": commit},
    }


def blocked(judgement: Judgement) -> dict[str, list[str]]:
    """막은 게이트와 문제 이름."""
    return {
        result.gate: [problem.key for problem in result.problems]
        for result in judgement.results
        if result.status is not Status.PASS
    }


def notes(judgement: Judgement) -> str:
    return "\n".join(note for result in judgement.results for note in result.notes)


def approvals(judgement: Judgement) -> str:
    return "\n".join(text for result in judgement.results for text in result.approvals)


def test_conforming_change_passes(pr: Pr) -> None:
    judgement = pr.judge()

    assert blocked(judgement) == {}
    assert judgement.passed
    assert not judgement.release
    assert "병합 기준 통과" in as_markdown(judgement)


# --- G1 ---


def test_missing_policy_blocks(pr: Pr) -> None:
    pr.base[".sdlc/policy.toml"] = None
    pr.project.commit({".sdlc/policy.toml": "x"})

    assert blocked(pr_without_policy(pr)) == {"G1": ["policy"]}


def pr_without_policy(pr: Pr) -> Judgement:
    base, head = pr.commit()
    return judge(pr.project.repo, base, head, pr.evidence, TODAY)


def test_evidence_of_another_commit_blocks(pr: Pr) -> None:
    base, head = pr.commit()
    pr.collect(base, base)

    judgement = judge(pr.project.repo, base, head, pr.evidence, TODAY)

    assert blocked(judgement)["G1"] == ["evidence", "evidence"]
    assert {"G2", "G3", "G6", "G7", "G8", "G10"} <= blocked(judgement).keys()


def edit_runs(change: Callable[[list[dict[str, Any]]], object]) -> Callable[[Path], None]:
    def edit(folder: Path) -> None:
        content = json.loads((folder / TESTS).read_text())
        change(content["runs"])
        (folder / TESTS).write_text(json.dumps(content))

    return edit


@pytest.mark.parametrize(
    "tamper",
    [
        lambda folder: (folder / TESTS).unlink(),
        lambda folder: (folder / SCANS).write_text("{"),
        lambda folder: (folder / "head/junit.xml").write_text("<testsuite/>"),
        lambda folder: (folder / "head/lcov.info").unlink(),
        lambda folder: (folder / "semgrep-head.sarif").write_text('{"runs": []}'),
        edit_runs(lambda runs: runs.pop(1)),
        edit_runs(lambda runs: runs.append(runs[0])),
        edit_runs(lambda runs: runs[1]["executions"].pop(2)),
        edit_runs(lambda runs: runs[1]["executions"][2].update(argv=["true"])),
        edit_runs(
            lambda runs: runs[1]["executions"][0].update(finished="2026-01-01T00:00:00+00:00")
        ),
        edit_runs(lambda runs: runs[1]["executions"][0].update(started="어제")),
        edit_runs(lambda runs: runs[1]["junit"][0].update(path="../../outside.xml")),
        edit_runs(lambda runs: runs[1].update(variant="other")),
        lambda folder: (folder / TESTS).write_text(
            (folder / TESTS).read_text().replace(__version__, "0.0.0")
        ),
    ],
)
def test_incomplete_or_changed_evidence_blocks(pr: Pr, tamper: Callable[[Path], None]) -> None:
    base, head = pr.commit()
    pr.collect(base, head)
    (pr.evidence.parent / "outside.xml").write_text("<testsuite/>")
    tamper(pr.evidence)

    judgement = judge(pr.project.repo, base, head, pr.evidence, TODAY)

    assert "G1" in blocked(judgement)


def test_outdated_branch_blocks(pr: Pr) -> None:
    fork = pr.project.commit(pr.base)
    base = pr.project.commit({"README.md": "x"})
    pr.project.git("checkout", "--quiet", "-b", "work", fork)
    head = pr.project.commit(pr.head)
    pr.collect(base, head)

    assert blocked(judge(pr.project.repo, base, head, pr.evidence, TODAY))["G1"] == ["outdated"]


def test_added_link_is_unknown(pr: Pr) -> None:
    (pr.project.folder / "old").symlink_to("README.md")
    base = pr.project.commit(pr.base)
    (pr.project.folder / "docs").mkdir()
    (pr.project.folder / "docs/link").symlink_to("../src")
    head = pr.project.commit(pr.head)
    pr.collect(base, head)

    judgement = judge(pr.project.repo, base, head, pr.evidence, TODAY)

    assert blocked(judgement) == {"G1": ["reference:docs/link"]}


def test_broken_policy_and_records_in_the_pr_block(pr: Pr) -> None:
    pr.head[".sdlc/policy.toml"] = POLICY + "x = 1\n"
    pr.head[".sdlc/hidden.txt"] = "x"

    assert blocked(pr.judge()) == {"G1": ["records", "policy"]}


def test_policy_of_the_base_branch_is_used(pr: Pr) -> None:
    pr.head[".sdlc/policy.toml"] = POLICY + "\n[coverage]\nchanged_lines = 0\n"
    pr.head["src/a.py"] = CODE + "def sub(a, b):\n    return a - b\n"
    pr.covered[Variant.HEAD]["src/a.py"] = dict.fromkeys(range(1, 999), True) | {
        3: False,
        4: False,
    }

    judgement = pr.judge()

    assert blocked(judgement) == {"G4": ["api:lines"]}
    assert "판정 기준이 바뀌었습니다: .sdlc/policy.toml" in approvals(judgement)


@pytest.mark.parametrize(
    "path", ["lib/b.py", "src/code.txt", "src/b.PY", ".coveragerc", "mypy.ini"]
)
def test_file_not_in_the_policy_is_unknown(pr: Pr, path: str) -> None:
    pr.head[path] = "x = 1\n"

    judgement = pr.judge()

    assert blocked(judgement)["G1"] == [f"unlisted:{path}"]
    assert judgement.results[0].status is Status.UNKNOWN


def test_listed_files_pass_and_settings_need_approval(pr: Pr) -> None:
    pr.head |= {"docs/b.md": "x\n", "setup.cfg": "", ".github/workflows/ci.yml": "x\n"}

    judgement = pr.judge()

    assert blocked(judgement) == {}
    assert "테스트와 빌드 설정이 바뀌었습니다: setup.cfg" in approvals(judgement)
    assert "CI 설정이 바뀌었습니다: .github/workflows/ci.yml" in approvals(judgement)


def test_deleted_record_is_shown(pr: Pr) -> None:
    pr.base[".sdlc/exceptions/E-1.toml"] = waiver("G4:x")
    pr.head[".sdlc/exceptions/E-1.toml"] = None

    assert "지운 기록: .sdlc/exceptions/E-1.toml" in notes(pr.judge())


# --- G2 ---


def test_failed_tests_block_and_cannot_be_waived(pr: Pr) -> None:
    pr.tests[Variant.HEAD] = {"add": "passed", "zero": "passed", "extra": "failure"}
    pr.exit_codes[Variant.HEAD, "pytest"] = 1
    pr.head[".sdlc/exceptions/E-1.toml"] = waiver("G2:failed:api::m::extra")

    judgement = pr.judge()

    assert blocked(judgement) == {"G2": ["failed:api::m::extra"]}
    assert "예외를 둘 수 없는 항목입니다: E-1" in notes(judgement)


def waiver(problem: str, expires: str = "2027-01-01") -> str:
    return (
        f'id = "E-1"\nproblems = ["{problem}"]\nreason = "r"\n'
        f'requested_by = "kim"\nexpires = {expires}\n'
    )


@pytest.mark.parametrize("command", ["pytest", "lint"])
def test_failed_command_without_failed_tests_blocks(pr: Pr, command: str) -> None:
    pr.exit_codes[Variant.HEAD, command] = 1

    assert blocked(pr.judge()) == {"G2": [f"api:command:{command}"]}


def test_broken_build_is_a_failure(pr: Pr) -> None:
    pr.exit_codes[Variant.HEAD, "build"] = 1

    judgement = pr.judge()

    results = {result.gate: result.status for result in judgement.results}
    assert results["G2"] is Status.FAIL
    assert results["G3"] is Status.UNKNOWN


def test_missing_results_and_timeouts_are_unknown(pr: Pr) -> None:
    pr.tests[Variant.HEAD] = None
    pr.exit_codes[Variant.HEAD, "pytest"] = None

    results = {result.gate: result.status for result in pr.judge().results}

    assert results["G2"] is results["G3"] is results["G4"] is Status.UNKNOWN


def test_no_tests_at_all_is_unknown(pr: Pr) -> None:
    pr.tests[Variant.HEAD] = {}

    assert blocked(pr.judge())["G2"] == ["api"]


def test_newly_skipped_test_blocks(pr: Pr) -> None:
    for variant in Variant:
        pr.tests[variant] = {"add": "passed", "zero": "passed", "slow": "skipped"}
    head = pr.tests[Variant.HEAD]
    assert head is not None
    head.update(zero="skipped", slow="passed")

    # 건너뛴 테스트의 수는 그대로여도 새로 건너뛴 것은 막는다.
    assert blocked(pr.judge())["G2"] == ["skipped:api::m::zero"]


def test_removed_test_blocks_unless_declared(pr: Pr) -> None:
    pr.head["tests/test_a.py"] = "new"
    pr.tests[Variant.HEAD] = {"add": "passed"}
    base, head = pr.commit()
    pr.collect(base, head)
    first = judge(pr.project.repo, base, head, pr.evidence, TODAY)
    assert blocked(first) == {"G2": ["removed:api::m::zero"]}

    removed = '[[removed_tests]]\ntest = "api::m::zero"\nreason = "겹친다"\n'
    head = pr.project.commit({".sdlc/work/W-1.toml": WORK.format(kind="refactor") + removed})
    pr.collect(base, head)
    second = judge(pr.project.repo, base, head, pr.evidence, TODAY)
    assert blocked(second) == {}
    assert "지운 테스트: api::m::zero (이유: 겹친다)" in approvals(second)


def test_fewer_cases_of_a_test_are_shown(pr: Pr) -> None:
    cases = {"zero[1]": "passed", "zero[2]": "passed", "add": "passed"}
    pr.tests = {variant: dict(cases) for variant in Variant}
    head = pr.tests[Variant.HEAD]
    assert head is not None
    del head["zero[2]"]
    pr.head["tests/test_a.py"] = "new"

    judgement = pr.judge()

    assert blocked(judgement) == {}
    assert "경우가 줄어든 테스트: api::m::zero (2개 → 1개)" in notes(judgement)


# --- G3 ---


def change_behaviour(pr: Pr) -> None:
    pr.head["tests/test_a.py"] = "new"
    pr.tests[Variant.OLD_TESTS] = {"add": "failure", "zero": "passed"}


def test_broken_existing_test_blocks(pr: Pr) -> None:
    change_behaviour(pr)

    assert blocked(pr.judge()) == {"G3": ["api::m::add"]}


@pytest.mark.parametrize("result", ["skipped", None])
def test_existing_test_that_stops_running_blocks(pr: Pr, result: str | None) -> None:
    pr.head["tests/test_a.py"] = "new"
    pr.tests[Variant.OLD_TESTS] = {"zero": "passed"} | ({"add": result} if result else {})

    assert blocked(pr.judge()) == {"G3": ["api::m::add"]}


def test_existing_test_may_break_when_its_requirement_changes(pr: Pr) -> None:
    change_behaviour(pr)
    pr.head[".sdlc/requirements.toml"] = REQUIREMENTS + "revision = 2\n"

    judgement = pr.judge()

    assert blocked(judgement) == {}
    assert "요구사항 변경으로 깨진 기존 테스트: api::m::add (R-1)" in approvals(judgement)
    assert "바뀐 요구사항: R-1 revision (1 → 2)" in approvals(judgement)


def test_editing_other_fields_of_a_requirement_does_not_excuse(pr: Pr) -> None:
    change_behaviour(pr)
    pr.head[".sdlc/requirements.toml"] = REQUIREMENTS.replace("더하기", "더하기!")

    assert blocked(pr.judge()) == {"G3": ["api::m::add"]}


def test_linking_a_broken_test_to_a_new_requirement_does_not_excuse(pr: Pr) -> None:
    change_behaviour(pr)
    new = '[[requirements]]\nid = "R-2"\ntitle = "t"\nsource = "s"\nrevision = 9\n'
    pr.head[".sdlc/requirements.toml"] = REQUIREMENTS + new
    pr.head[".sdlc/trace.toml"] = TRACE + '"R-2" = ["api::m::add"]\n'

    assert blocked(pr.judge()) == {"G3": ["api::m::add"]}


def test_tests_removed_with_their_feature_pass_when_declared(pr: Pr) -> None:
    trace = '[links]\n"R-1" = ["api::m::add"]\n"R-2" = ["api::m::rate"]\n'
    feature = '[[requirements]]\nid = "R-2"\ntitle = "t"\nsource = "s"\n'
    pr.base |= {
        ".sdlc/requirements.toml": REQUIREMENTS + feature,
        ".sdlc/trace.toml": trace,
        "tests/test_rate.py": "x",
    }
    pr.head |= {
        ".sdlc/requirements.toml": REQUIREMENTS,
        ".sdlc/trace.toml": TRACE,
        "tests/test_rate.py": None,
        ".sdlc/work/W-1.toml": WORK.format(kind="refactor")
        + "".join(
            f'[[removed_tests]]\ntest = "api::m::{name}"\nreason = "기능을 없앴다"\n'
            for name in ("rate", "rate_zero")
        ),
    }
    base = {"add": "passed", "zero": "passed", "rate": "passed", "rate_zero": "passed"}
    pr.tests[Variant.BASE] = base

    judgement = pr.judge()

    assert blocked(judgement) == {}
    assert "PR 코드에서 돌리지 않은 테스트: api::m::rate_zero" in approvals(judgement)
    assert "지운 테스트 파일: tests/test_rate.py" in notes(judgement)

    # 요구사항이 그대로면 지웠다고 적어도 돌려야 한다.
    before = pr.project.git("rev-parse", "HEAD~1")
    after = pr.project.commit({".sdlc/requirements.toml": REQUIREMENTS + feature})
    pr.collect(before, after)
    again = judge(pr.project.repo, before, after, pr.evidence, TODAY)
    assert blocked(again)["G3"] == ["api::m::rate", "api::m::rate_zero"]


def test_edited_existing_test_is_shown(pr: Pr) -> None:
    pr.base["tests/test_a.py"] = "one\ntwo\nthree\n"
    pr.head["tests/test_a.py"] = "one\n2\n"

    judgement = pr.judge()

    assert blocked(judgement) == {}
    assert "고친 기존 테스트: tests/test_a.py (지우거나 바꾼 줄 2개)" in notes(judgement)


def test_unrelated_requirement_change_does_not_excuse(pr: Pr) -> None:
    pr.head["tests/test_a.py"] = "new"
    pr.tests[Variant.OLD_TESTS] = {"add": "passed", "zero": "failure"}
    pr.head[".sdlc/requirements.toml"] = REQUIREMENTS + "revision = 2\n"

    assert blocked(pr.judge()) == {"G3": ["api::m::zero"]}


def test_old_tests_that_cannot_run_are_unknown(pr: Pr) -> None:
    pr.head["tests/test_a.py"] = "new"
    pr.exit_codes[Variant.OLD_TESTS, "build"] = 1

    judgement = pr.judge()

    assert blocked(judgement) == {"G3": ["api"]}
    assert judgement.results[2].status is Status.UNKNOWN


# --- G4 ---


def add_lines(pr: Pr, covered: int, total: int) -> None:
    pr.head["src/a.py"] = CODE + "".join(f"x{n} = {n}\n" for n in range(total))
    lines = {n: True for n in range(1, 101)}
    lines |= {3 + n: n < covered for n in range(total)}
    pr.covered[Variant.HEAD]["src/a.py"] = lines


@pytest.mark.parametrize(("covered", "ok"), [(8, True), (7, False)])
def test_changed_line_threshold(pr: Pr, covered: int, ok: bool) -> None:
    add_lines(pr, covered, 10)
    pr.covered[Variant.BASE]["src/a.py"] = {n: n > 3 for n in range(100)}

    assert blocked(pr.judge()) == ({} if ok else {"G4": ["api:lines"]})


@pytest.mark.parametrize(("covered", "ok"), [(7, True), (6, False)])
def test_changed_branch_threshold(pr: Pr, covered: int, ok: bool) -> None:
    add_lines(pr, 1, 1)
    pr.branches = "".join(f"BRDA:3,0,{n},{int(n < covered)}\n" for n in range(10))

    assert blocked(pr.judge()) == ({} if ok else {"G4": ["api:branches"]})


@pytest.mark.parametrize(("missed", "ok"), [(1, True), (2, False)])
def test_total_coverage_may_not_drop(pr: Pr, missed: int, ok: bool) -> None:
    pr.covered[Variant.BASE]["src/a.py"] = {n: True for n in range(1, 101)}
    pr.covered[Variant.HEAD]["src/a.py"] = {n: n > missed for n in range(1, 101)}

    assert blocked(pr.judge()) == ({} if ok else {"G4": ["api:total"]})


def test_changed_file_missing_from_coverage_is_unknown(pr: Pr) -> None:
    pr.head["src/b.py"] = "x = 1\n"

    judgement = pr.judge()

    assert blocked(judgement) == {"G4": ["missing:src/b.py"]}
    assert judgement.results[3].status is Status.UNKNOWN


def test_excluded_file_is_not_measured(pr: Pr) -> None:
    pr.head["src/main.py"] = "x = 1\n"

    assert blocked(pr.judge()) == {}


@pytest.mark.parametrize(
    "comment",
    [
        "# pragma: no cover",
        "# PRAGMA NO COVER",
        "/* v8 ignore next */",
        "/*istanbul  ignore else*/",
        "// node:coverage disable",
        "TYPE_CHECKING = True",
        "TYPE_CHECKING: bool = True",
        "from x import y as TYPE_CHECKING",
        "@lombok.Generated",
        "@\n    GeneratedCode",
        "@/* a */ Generated",
        "@interface GeneratedValue {}",
        "/* v8\n   ignore next */",
        "/* v8\ufeffignore next */",
        "if ((import.meta as { vitest?: unknown }).vitest) {",
        "//# sourceMappingURL=data:application/json;base64,e30=",
        "def f():\n    ...\n    return 1",
    ],
)
def test_coverage_ignore_comment_blocks(pr: Pr, comment: str) -> None:
    pr.head["src/a.py"] = f"{CODE}{comment}\n"

    assert blocked(pr.judge()) == {"G4": ["ignored:src/a.py"]}


@pytest.mark.parametrize(
    "line",
    [
        "@GeneratedValue",
        "# @generated",
        "if TYPE_CHECKING:",
        "from typing import TYPE_CHECKING",
        "def f() -> None: ...",
        "class P:\n    def f(self) -> None:\n        ...\n\n    def g(self) -> None: ...",
        "# 시험은 이렇게 돌린다. vitest run",
        "@interface Marker {}",
    ],
)
def test_text_that_does_not_stop_measuring_passes(pr: Pr, line: str) -> None:
    pr.head["src/a.py"] = f"{CODE}{line}\n"

    assert blocked(pr.judge()) == {}


def test_uncalled_function_on_one_line_is_not_covered(pr: Pr) -> None:
    pr.head["src/a.py"] = CODE + "def sub(a, b): return a - b\n"
    pr.covered[Variant.HEAD]["src/a.py"] = dict.fromkeys(range(1, 999), True)
    pr.branches = "FN:3,sub\nFNDA:0,sub\n"

    assert blocked(pr.judge()) == {"G4": ["api:lines"]}


@pytest.mark.parametrize(
    ("line", "ok"),
    [
        ("export const total = (items: number[]): number => { return items.length; };", False),
        ("const f = async (a: (b: string) => void) => a('');", False),
        ("const f = x => x;", False),
        ("Function<A, B> f = a -> b(a);", False),
        ("await body.cancel().catch(() => undefined);", True),
        ("const names = items.map((item) => item.name);", True),
        ("const total = (a + b) * items.filter((item) => item > 1).length;", True),
        ("return value.orElseThrow(() -> new IllegalStateException());", True),
        ("<button onClick={() => close()}>", True),
    ],
)
def test_uncalled_function_without_a_name(pr: Pr, line: str, ok: bool) -> None:
    """변수에 넣은 함수는 불러야 한다. 다른 코드에 든 짧은 함수는 그 줄이 실행되면 된다."""
    pr.head["src/a.py"] = f"{CODE}{line}\n"
    pr.covered[Variant.HEAD]["src/a.py"] = dict.fromkeys(range(1, 999), True)
    pr.branches = "FN:3,(anonymous_0)\nFNDA:0,(anonymous_0)\n"

    assert blocked(pr.judge()) == ({} if ok else {"G4": ["api:lines"]})


@pytest.mark.parametrize("old", ["tests/helper.py", "src/main.py"])
def test_file_moved_into_the_measured_code_counts_as_new(pr: Pr, old: str) -> None:
    text = "".join(f"x{n} = {n}\n" for n in range(20))
    pr.base[old] = text
    pr.head |= {old: None, "src/b.py": text}
    large = {"src/a.py": dict.fromkeys(range(1, 9999), True)}
    pr.covered = {variant: dict(large) for variant in Variant}
    pr.covered[Variant.HEAD]["src/b.py"] = dict.fromkeys(range(1, 21), False)

    assert blocked(pr.judge()) == {"G4": ["api:lines"]}


def test_long_unmeasured_code_is_shown(pr: Pr) -> None:
    pr.head["src/a.py"] = CODE + "LABELS = {\n" + "    'a': 1,\n" * 12 + "}\n" + "# x\n" * 20

    judgement = pr.judge()

    assert blocked(judgement) == {}
    assert "커버리지가 재지 않은 구간: src/a.py:3-36" in notes(judgement)


def test_java_file_without_code_needs_no_coverage(pr: Pr) -> None:
    pr.base[".sdlc/policy.toml"] = POLICY.replace('"src/**/*.py"', '"src/**"')
    pr.head["src/package-info.java"] = "package x;\n"

    assert blocked(pr.judge()) == {}


# --- G5 ---


@pytest.mark.parametrize(
    ("requirements", "trace"),
    [
        (REQUIREMENTS, "[links]\n"),
        (REQUIREMENTS, '[links]\n"R-1" = ["api::m::add", "api::m::none"]\n'),
        (REQUIREMENTS, '[links]\n"R-1" = ["api::m::ad"]\n'),
        (REQUIREMENTS, '[links]\n"R-1" = []\n'),
        ("", '[links]\n"R-1" = ["api::m::add"]\n'),
    ],
)
def test_unverified_requirement_blocks(pr: Pr, requirements: str, trace: str) -> None:
    pr.head[".sdlc/requirements.toml"] = requirements
    pr.head[".sdlc/trace.toml"] = trace

    assert blocked(pr.judge()) == {"G5": ["R-1"]}


def test_every_case_of_a_linked_test_must_pass(pr: Pr) -> None:
    for variant in Variant:
        pr.tests[variant] = {"add[1]": "passed", "add[2]": "skipped", "zero": "passed"}

    assert blocked(pr.judge()) == {"G5": ["R-1"]}


def test_dropped_link_is_shown(pr: Pr) -> None:
    pr.base[".sdlc/trace.toml"] = '[links]\n"R-1" = ["api::m::add", "api::m::zero"]\n'
    pr.head[".sdlc/trace.toml"] = TRACE

    judgement = pr.judge()

    assert blocked(judgement) == {}
    assert "R-1의 연결에서 뺀 테스트: api::m::zero" in notes(judgement)


def test_postponed_requirement_needs_approval(pr: Pr) -> None:
    pr.head[".sdlc/requirements.toml"] = REQUIREMENTS + 'status = "planned"\n'

    judgement = pr.judge()

    assert blocked(judgement) == {}
    assert "바뀐 요구사항: R-1 status (active → planned)" in approvals(judgement)


def test_planned_requirement_blocks_only_releases(pr: Pr) -> None:
    planned = '[[requirements]]\nid = "R-2"\ntitle = "t"\nsource = "s"\nstatus = "planned"\n'
    pr.head[".sdlc/requirements.toml"] = REQUIREMENTS + planned
    base, head = pr.commit()
    pr.collect(base, head)
    assert blocked(judge(pr.project.repo, base, head, pr.evidence, TODAY)) == {}

    head = pr.project.commit({".sdlc/releases/1.0.toml": ""})
    pr.collect(base, head)
    release = judge(pr.project.repo, base, head, pr.evidence, TODAY)
    assert blocked(release) == {"R3": ["R-2"]}


# --- G6, G8 ---


def test_only_new_high_findings_block(pr: Pr) -> None:
    pr.base["src/a.py"] = CODE + "eval(x)\n"
    pr.head["src/a.py"] = "# 줄이 밀린다\n" + CODE + "eval(x)\neval(x)\nexec(y)\n"
    pr.covered[Variant.HEAD]["src/a.py"] = dict.fromkeys(range(1, 7), True)
    pr.findings["semgrep", "base"] = [finding("eval", "src/a.py", 3)]
    pr.findings["semgrep", "head"] = [
        finding("eval", "src/a.py", 4),
        finding("eval", "src/a.py", 5),
        finding("style", "src/a.py", 6, level="warning"),
    ]

    judgement = pr.judge()

    [key] = blocked(judgement)["G6"]
    assert key.startswith("eval|src/a.py|")
    assert "새로 생긴 보통 이하 항목: style (src/a.py:6)" in notes(judgement)


def test_finding_in_a_renamed_file_is_not_new(pr: Pr) -> None:
    pr.base["src/a.py"] = CODE + "eval(x)\n"
    pr.head |= {"src/a.py": None, "src/b.py": CODE + "eval(x)\n"}
    pr.covered[Variant.HEAD] = {"src/b.py": {1: True}}
    pr.findings["semgrep", "base"] = [finding("eval", "src/a.py", 3)]
    pr.findings["semgrep", "head"] = [finding("eval", "src/b.py", 3)]

    assert blocked(pr.judge()) == {}


@pytest.mark.parametrize(("score", "ok"), [("6.9", True), ("7.0", False)])
def test_severity_score_wins_over_level(pr: Pr, score: str, ok: bool) -> None:
    pr.rules["semgrep"] = [{"id": "r", "properties": {"security-severity": score}}]
    pr.findings["semgrep", "head"] = [finding("r", "src/a.py")]

    assert (blocked(pr.judge()) == {}) is ok


def test_dismissed_finding_passes_with_a_note(pr: Pr) -> None:
    pr.findings["semgrep", "head"] = [finding("eval", "src/a.py")]
    base, head = pr.commit()
    pr.collect(base, head)
    [key] = blocked(judge(pr.project.repo, base, head, pr.evidence, TODAY))["G6"]

    record = DEFECT.format(kind="vulnerability", status="false_positive")
    record += f'verified_by = "lee"\nfingerprints = ["{key}"]\n'
    head = pr.project.commit({".sdlc/defects/D-1.toml": record})
    pr.collect(base, head)
    judgement = judge(pr.project.repo, base, head, pr.evidence, TODAY)

    assert blocked(judgement) == {}
    assert "오탐이나 낮은 심각도로 처리한 항목: eval" in approvals(judgement)

    # 승인받은 것은 한 곳이다. 똑같은 줄이 하나 더 생기면 막는다.
    pr.findings["semgrep", "head"] *= 2
    pr.collect(base, head)
    again = judge(pr.project.repo, base, head, pr.evidence, TODAY)
    assert blocked(again).keys() == {"G6"}
    assert "똑같은 항목이 2곳 있습니다" in notes(again)


def test_listing_shows_what_is_left_and_its_defect_record(pr: Pr) -> None:
    def listed(files: dict[str, str | None]) -> list[dict[str, Any]]:
        commit = pr.project.commit(files)
        pr.collect(commit, commit)
        return list_findings(pr.project.repo, commit, pr.evidence)

    pr.findings["semgrep", "head"] = [finding("eval", "src/a.py")] * 2
    pr.warnings = ["Syntax error at line src/a.py:3"]
    first, second, warning, *_ = listed(pr.base)
    assert (first["place"], first["high"], first["defect"]) == ("src/a.py:1", True, "")
    assert warning == {"tool": "semgrep", "warning": pr.warnings[0]}

    record = DEFECT.format(kind="vulnerability", status="false_positive")
    record += f'verified_by = "lee"\nfingerprints = ["{first["id"]}"]\n'
    first, second, *_ = listed({".sdlc/defects/D-1.toml": record})
    # 오탐으로 승인한 것은 한 곳이다.
    assert (first["defect"], first["dismissed"], second["dismissed"]) == ("D-1", True, False)


def test_unanalysed_changed_file_is_unknown(pr: Pr) -> None:
    pr.head["src/a.py"] = CODE + "x = 1\n"
    pr.warnings = ["Syntax error at line src/a.py:3", "Syntax error at line src/other.py:1"]

    assert blocked(pr.judge()) == {"G6": ["incomplete"]}


def test_code_the_scanner_cannot_read_is_unknown(pr: Pr) -> None:
    pr.head["tests/helper.mts"] = "x\n"

    assert blocked(pr.judge()) == {"G6": ["unsupported:tests/helper.mts"]}


def test_vulnerable_dependency_is_matched_by_package(pr: Pr) -> None:
    def vulnerable(version: str, name: str = "lodash") -> dict[str, Any]:
        text = f"Package '{name}@{version}' is vulnerable to 'CVE-1' (also known as 'x')."
        return finding("CVE-1", "package-lock.json", 0, text, level="warning")

    pr.findings["osv-scanner", "base"] = [vulnerable("4.0.0")]
    pr.findings["osv-scanner", "head"] = [vulnerable("4.0.1"), vulnerable("4.0.1", "@x/lodash")]

    # 버전만 다른 기존 항목은 새것이 아니다.
    assert blocked(pr.judge()) == {"G8": ["CVE-1|package-lock.json|@x/lodash"]}


def test_lockfile_that_downloads_another_version_is_unknown(pr: Pr) -> None:
    package = {
        "version": "4.17.21",
        "resolved": "https://registry.npmjs.org/lodash/-/lodash-4.17.15.tgz",
    }
    pr.head["package-lock.json"] = json.dumps({"packages": {"node_modules/lodash": package}})

    judgement = pr.judge()

    assert blocked(judgement) == {"G8": ["lockfile:lodash@4.17.21"]}
    assert judgement.results[7].status is Status.UNKNOWN


# --- G7 ---


def test_secret_in_any_commit_blocks(pr: Pr) -> None:
    base = pr.project.commit(pr.base)
    leaked = pr.project.commit({"config.txt": "key=AAAA\n"})
    head = pr.project.commit({"config.txt": None, **pr.head})
    pr.findings["gitleaks", "head"] = [finding("key", "config.txt", commit=leaked)] * 2
    pr.collect(base, head)

    judgement = judge(pr.project.repo, base, head, pr.evidence, TODAY)

    assert len(blocked(judgement)["G7"]) == 1
    assert "AAAA" not in as_markdown(judgement) + as_json(judgement)


def test_secret_already_in_the_base_is_not_new(pr: Pr) -> None:
    pr.base["config.txt"] = "key=AAAA\n"
    base, head = pr.commit()
    pr.findings["gitleaks", "head"] = [finding("key", "config.txt", commit=head)]
    pr.collect(base, head)

    assert blocked(judge(pr.project.repo, base, head, pr.evidence, TODAY)) == {}


def test_secret_that_came_from_an_older_base_is_not_new(pr: Pr) -> None:
    git = pr.project.git
    fork = pr.project.commit(pr.base)
    pr.project.commit({"config.txt": "key=AAAA\n"})
    old = git("rev-parse", "HEAD")
    base = pr.project.commit({"config.txt": None})
    git("checkout", "--quiet", "-b", "work", fork)
    pr.project.commit(pr.head)
    git("merge", "--quiet", "--no-edit", old)
    merge = git("rev-parse", "HEAD")
    git("merge", "--quiet", "--no-edit", base)
    head = git("rev-parse", "HEAD")
    pr.findings["gitleaks", "head"] = [finding("key", "config.txt", commit=merge)]
    pr.collect(base, head)

    assert blocked(judge(pr.project.repo, base, head, pr.evidence, TODAY)) == {}


def test_secret_removed_from_the_base_may_not_come_back_through_a_merge(pr: Pr) -> None:
    git = pr.project.git
    pr.project.commit(pr.base)
    old = pr.project.commit({"config.txt": "key=AAAA\n"})
    base = pr.project.commit({"config.txt": None})
    parent = pr.project.commit(pr.head)
    pr.project.commit({"config.txt": "key=AAAA\n"})
    tree = git("rev-parse", "HEAD^{tree}")
    head = git("commit-tree", tree, "-p", parent, "-p", old, "-m", "merge")
    pr.findings["gitleaks", "head"] = [finding("key", "config.txt", commit=head)]
    pr.collect(base, head)

    assert blocked(judge(pr.project.repo, base, head, pr.evidence, TODAY)).keys() == {"G7"}


def test_line_copied_from_another_file_of_the_base_is_not_a_new_secret(pr: Pr) -> None:
    pr.base["tests/test_a.py"] = "SECRET = 'test-only'\n"
    pr.head["tests/test_b.py"] = "import a\nSECRET = 'test-only'\nSECRET = 'other'\n"
    base, head = pr.commit()
    found = [finding("key", "tests/test_b.py", line, commit=head) for line in (2, 3)]
    pr.findings["gitleaks", "head"] = found
    pr.collect(base, head)

    assert len(blocked(judge(pr.project.repo, base, head, pr.evidence, TODAY))["G7"]) == 1


# --- G9 ---


def test_proved_fix_passes_and_shows_why_the_old_code_failed(pr: Pr) -> None:
    pr.fix()

    judgement = pr.judge()

    assert blocked(judgement) == {}
    assert "D-1: api::m::new이(가) 수정 전 코드에서 실패한 이유: 3 != 4" in approvals(judgement)


@pytest.mark.parametrize(
    ("old", "new"), [('severity = "high"', 'severity = "low"'), ('"confirmed"', '"unverified"')]
)
def test_changed_defect_needs_approval(pr: Pr, old: str, new: str) -> None:
    record = DEFECT.format(kind="vulnerability", status="confirmed")
    pr.base[".sdlc/defects/D-1.toml"] = record
    pr.head[".sdlc/defects/D-1.toml"] = record.replace(old, new)

    judgement = pr.judge()

    assert blocked(judgement) == {}
    assert "바뀐 결함 기록: D-1" in approvals(judgement)


@pytest.mark.parametrize(
    ("before", "after", "status"),
    [
        ("passed", "passed", Status.FAIL),
        ("skipped", "passed", Status.FAIL),
        (None, "passed", Status.UNKNOWN),
        ("failure", None, Status.FAIL),
    ],
)
def test_unproved_fix_blocks(pr: Pr, before: str | None, after: str | None, status: Status) -> None:
    pr.fix()
    old = {"add": "passed", "zero": "passed"}
    pr.tests[Variant.NEW_TESTS] = old | ({"new": before} if before else {})
    pr.tests[Variant.HEAD] = old | ({"new": after} if after else {})

    judgement = pr.judge()

    assert blocked(judgement) == {"G9": ["D-1"]}
    assert judgement.results[8].status is status


def test_fix_whose_tests_do_not_build_on_the_base_is_unknown(pr: Pr) -> None:
    pr.fix()
    pr.exit_codes[Variant.NEW_TESTS, "build"] = 1

    judgement = pr.judge()

    assert blocked(judgement) == {"G9": ["D-1"]}
    assert judgement.results[8].status is Status.UNKNOWN


def test_closing_a_defect_needs_proof_in_any_kind_of_work(pr: Pr) -> None:
    pr.fix()
    pr.head[".sdlc/work/W-1.toml"] = WORK.format(kind="chore")
    pr.tests[Variant.NEW_TESTS] = pr.tests[Variant.HEAD]

    assert blocked(pr.judge()) == {"G9": ["D-1"]}


def test_deleting_a_defect_record_blocks(pr: Pr) -> None:
    pr.base[".sdlc/defects/D-1.toml"] = DEFECT.format(kind="bug", status="confirmed")
    pr.head[".sdlc/defects/D-1.toml"] = None

    assert blocked(pr.judge()) == {"G9": ["deleted:D-1"]}


# --- G10 ---

RULE = ".sdlc/rules/d-1.yaml"


def fix_vulnerability(pr: Pr) -> None:
    pr.fix("vulnerability")
    record = DEFECT.format(kind="vulnerability", status="closed")
    pr.head[".sdlc/defects/D-1.toml"] = record + 'rule = "d-1.yaml"\n'
    pr.head[RULE] = "rules: []"
    pr.rules["semgrep"] = [{"id": "recurrence-head.d-1.x"}]
    pr.findings["semgrep", "base"] = [finding("recurrence-head.d-1.x", "src/a.py")]


def test_vulnerability_fix_with_a_working_rule_passes(pr: Pr) -> None:
    fix_vulnerability(pr)

    assert blocked(pr.judge()) == {}


def test_rule_must_exist_find_the_old_code_and_not_the_new(pr: Pr) -> None:
    fix_vulnerability(pr)
    pr.findings["semgrep", "head"] = pr.findings.pop(("semgrep", "base"))
    keys = blocked(pr.judge())["G10"]
    assert keys[0].startswith("d-1|src/a.py|")
    assert keys[1] == "D-1"


def test_vulnerability_fix_without_a_rule_blocks(pr: Pr) -> None:
    fix_vulnerability(pr)
    pr.head[RULE] = ""
    del pr.head[RULE]
    pr.rules = {}
    pr.findings = {}

    assert blocked(pr.judge()) == {"G10": ["D-1"]}


def test_rule_that_was_not_executed_is_unknown(pr: Pr) -> None:
    pr.base[RULE] = "rules: []"

    judgement = pr.judge()

    assert blocked(judgement) == {"G10": [f"unexecuted:{RULE}"]}
    assert judgement.results[9].status is Status.UNKNOWN


def test_deleting_a_rule_blocks(pr: Pr) -> None:
    pr.base[RULE] = "rules: []"
    pr.head[RULE] = None
    pr.rules["semgrep"] = [{"id": "recurrence-base.d-1.x"}]

    assert blocked(pr.judge()) == {"G10": [f"deleted:{RULE}"]}


# --- G11 ---


@pytest.mark.parametrize(
    ("work", "files", "key"),
    [
        (None, {}, "work"),
        (WORK.format(kind="chore").replace("standard", "autonomous"), {}, "mode"),
        (WORK.format(kind="refactor"), {"src/auth.py": "# x\n"}, "sensitive"),
        (WORK.format(kind="feature"), {}, "requirement"),
        (WORK.format(kind="bug"), {}, "defect"),
        (WORK.format(kind="feature") + 'requirements = ["R-9"]\n', {}, "reference"),
        (WORK.format(kind="chore"), {"src/a.py": "# x\n" + CODE}, "kind"),
    ],
)
def test_bad_work_record_blocks(
    pr: Pr, work: str | None, files: dict[str, str | None], key: str
) -> None:
    pr.head = {**files, "README.md": "x"}
    if work:
        pr.head[".sdlc/work/W-1.toml"] = work
    pr.covered[Variant.HEAD]["src/auth.py"] = {}

    assert blocked(pr.judge()) == {"G11": [key]}


def test_sensitive_change_in_manual_mode_passes(pr: Pr) -> None:
    pr.head = {
        "src/auth.py": "# x\n",
        ".sdlc/work/W-1.toml": WORK.format(kind="refactor").replace("standard", "manual"),
    }
    pr.covered[Variant.HEAD]["src/auth.py"] = {}

    assert blocked(pr.judge()) == {}


def test_two_work_records_block(pr: Pr) -> None:
    pr.head[".sdlc/work/W-2.toml"] = WORK.format(kind="chore").replace("W-1", "W-2")

    assert blocked(pr.judge()) == {"G11": ["work"]}


def test_checkpoints_are_shown(pr: Pr) -> None:
    skipped = '[[checkpoints]]\nname = "계획"\nresult = "skipped"\n'
    confirmed = '[[checkpoints]]\nname = "설계"\nresult = "confirmed"\nnote = "8초 만에 답함"\n'
    work = WORK.format(kind="chore").replace("standard", "manual")
    pr.head[".sdlc/work/W-1.toml"] = work + skipped + confirmed

    shown = notes(pr.judge())
    assert "확인 지점 계획: 건너뜀" in shown
    assert "확인 지점 설계: 확인함 (8초 만에 답함)" in shown
    assert "기록이 없습니다" not in shown


def test_manual_mode_without_checkpoints_is_shown(pr: Pr) -> None:
    pr.head[".sdlc/work/W-1.toml"] = WORK.format(kind="chore").replace("standard", "manual")

    judgement = pr.judge()
    assert blocked(judgement) == {}
    assert "단계마다 사람이 확인했는지 적은 기록이 없습니다" in notes(judgement)


# --- 예외 ---


def test_waiver_applies_until_it_expires(pr: Pr) -> None:
    pr.head["lib/b.py"] = "x = 1\n"
    pr.head[".sdlc/exceptions/E-1.toml"] = waiver("G1:unlisted:lib/b.py")
    base, head = pr.commit()
    pr.collect(base, head)

    today = judge(pr.project.repo, base, head, pr.evidence, TODAY)
    assert blocked(today) == {}
    assert "예외 E-1 적용 (2027-01-01까지)" in approvals(today)

    tomorrow = judge(pr.project.repo, base, head, pr.evidence, TODAY + datetime.timedelta(days=1))
    assert blocked(tomorrow) == {"G1": ["unlisted:lib/b.py"]}
    assert "만료된 예외라 적용하지 않았습니다: E-1" in notes(tomorrow)


def test_waiver_of_an_earlier_change_does_not_cover_a_new_one(pr: Pr) -> None:
    pr.base[".sdlc/exceptions/E-1.toml"] = waiver("G4:api:lines")
    add_lines(pr, 0, 1)

    judgement = pr.judge()

    assert blocked(judgement) == {"G4": ["api:lines"]}
    assert "예전 PR의 예외라 적용하지 않았습니다: E-1" in notes(judgement)


@pytest.mark.parametrize("expires", ["2026-06-30", "2099-12-31"])
def test_old_waiver_does_not_hide_a_valid_one(pr: Pr, expires: str) -> None:
    pr.base[".sdlc/exceptions/E-1.toml"] = waiver("G4:api:lines", expires)
    pr.head[".sdlc/exceptions/E-2.toml"] = waiver("G4:api:lines").replace("E-1", "E-2")
    add_lines(pr, 7, 10)
    pr.covered[Variant.BASE]["src/a.py"] = {n: n > 3 for n in range(100)}

    judgement = pr.judge()

    assert blocked(judgement) == {}
    assert "예외 E-2 적용" in approvals(judgement)


def test_waiver_of_a_lasting_problem_stays_until_it_expires(pr: Pr) -> None:
    pr.base[".sdlc/trace.toml"] = "[links]\n"
    pr.base[".sdlc/exceptions/E-1.toml"] = waiver("G5:R-1")

    assert blocked(pr.judge()) == {}


# --- 릴리스 ---


def test_release_needs_no_open_vulnerability_or_expired_waiver(pr: Pr) -> None:
    pr.base[".sdlc/defects/D-1.toml"] = DEFECT.format(kind="vulnerability", status="unverified")
    pr.base[".sdlc/exceptions/E-1.toml"] = waiver("G4:x", "2026-12-31")
    for target in ("base", "head"):
        pr.findings["semgrep", target] = [finding("eval", "src/a.py")] * 2
    pr.head = {
        ".sdlc/releases/1.0.toml": "",
        ".sdlc/work/W-1.toml": WORK.format(kind="release"),
    }

    judgement = pr.judge()

    assert judgement.release
    found = blocked(judgement)
    assert found.keys() == {"R1", "R2"}
    assert found["R1"][0] == "D-1"
    assert found["R1"][1].startswith("eval|src/a.py|")
    assert (len(found["R1"]), found["R2"]) == (2, ["E-1"])
    assert "릴리스 막힘: R1 남은 취약점, R2 만료된 예외" in as_markdown(judgement)


def test_release_cannot_hide_behind_a_name(pr: Pr) -> None:
    planned = '[[requirements]]\nid = "R-2"\ntitle = "t"\nsource = "s"\nstatus = "planned"\n'
    pr.base[".sdlc/requirements.toml"] = REQUIREMENTS + planned
    pr.base[".sdlc/releases/1.0.toml"] = 'x = "같은 내용"\n'
    base, head = pr.commit()

    renamed: dict[str, str | None] = {
        ".sdlc/releases/1.0.toml": None,
        ".sdlc/releases/1.1.toml": 'x = "같은 내용"\n',
    }
    only_record: dict[str, str | None] = {".sdlc/work/W-1.toml": WORK.format(kind="release")}
    for files in (renamed, only_record):
        pr.project.git("reset", "--quiet", "--hard", head)
        release = pr.project.commit(files)
        pr.collect(base, release)
        judgement = judge(pr.project.repo, base, release, pr.evidence, TODAY)
        assert blocked(judgement) == {"R3": ["R-2"]}


# --- 보고서 ---


def test_text_from_the_pr_cannot_shape_the_report(pr: Pr) -> None:
    name = "x | [y](http://z) &lt;b&gt; @team"
    pr.tests[Variant.HEAD] = {"add": "passed", "zero": "passed", name: "failure"}

    report = as_markdown(pr.judge())

    assert r"x \| \[y\](http://z) \<b\> \@team" in report


def test_long_reports_are_cut(pr: Pr) -> None:
    pr.tests[Variant.HEAD] = {f"t{n}": "failure" for n in range(50)}

    report = as_markdown(pr.judge())

    assert "그 밖에" in report
    assert len(report.splitlines()) < 100


def test_notes_are_cut_for_each_gate(pr: Pr) -> None:
    pr.base |= {f"tests/test_{n}.py": "old" for n in range(30)}
    pr.head |= {f"tests/test_{n}.py": "new" for n in range(30)}
    checkpoint = '[[checkpoints]]\nname = "계획"\nresult = "skipped"\n'
    pr.head[".sdlc/work/W-1.toml"] = WORK.format(kind="refactor") + checkpoint

    report = as_markdown(pr.judge())

    assert "그 밖에 10건" in report
    assert "확인 지점 계획: 건너뜀" in report


def test_approvals_are_never_cut(pr: Pr) -> None:
    pr.head["tests/test_a.py"] = "new"
    old = {f"t{n}": "passed" for n in range(50)} | {"add": "passed"}
    pr.tests = {variant: dict(old) for variant in Variant}
    pr.tests[Variant.HEAD] = {"add": "passed"}
    removed = "".join(
        f'[[removed_tests]]\ntest = "api::m::t{n}"\nreason = "r"\n' for n in range(50)
    )
    pr.head[".sdlc/work/W-1.toml"] = WORK.format(kind="refactor") + removed

    report = as_markdown(pr.judge())

    assert "### 승인이 필요한 것" in report
    assert report.count("지운 테스트: api::m::t") == 50
