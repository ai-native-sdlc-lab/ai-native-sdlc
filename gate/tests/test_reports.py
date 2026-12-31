import json

import pytest

from sdlc_gate.reports import (
    Outcome,
    ReportError,
    read_failures,
    read_jacoco,
    read_junit,
    read_lcov,
    read_sarif,
    without_parameters,
)


def test_junit_outcomes() -> None:
    xml = b"""<testsuites><testsuite>
      <testcase classname="m" name="ok"/>
      <testcase classname="m" name="bad"><failure message="x"/></testcase>
      <testcase classname="m" name="broken"><error/></testcase>
      <testcase classname="m" name="later"><skipped/></testcase>
    </testsuite></testsuites>"""

    assert read_junit("api", [xml]) == {
        "api::m::ok": Outcome.PASSED,
        "api::m::bad": Outcome.FAILED,
        "api::m::broken": Outcome.FAILED,
        "api::m::later": Outcome.SKIPPED,
    }


def test_failure_messages() -> None:
    content = b"""<testsuite>
      <testcase classname="m" name="a"><failure message="1 !=&#10; 2">trace</failure></testcase>
      <testcase classname="m" name="b"><error>boom</error></testcase>
      <testcase classname="m" name="c"/></testsuite>"""

    assert read_failures("s", [content]) == {"s::m::a": "1 != 2", "s::m::b": "boom"}


@pytest.mark.parametrize("order", [("", "<failure/>"), ("<failure/>", "")])
def test_repeated_test_keeps_the_worst_outcome(order: tuple[str, str]) -> None:
    files = [
        f'<testsuite><testcase classname="m" name="t">{body}</testcase></testsuite>'.encode()
        for body in order
    ]

    assert read_junit("s", files) == {"s::m::t": Outcome.FAILED}


@pytest.mark.parametrize(
    "content",
    [
        b"not xml",
        b"",
        b'<!DOCTYPE a [<!ENTITY x "y">]><a>&x;</a>',
        '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE a [<!ENTITY x "y">]><a>&x;</a>'.encode(
            "utf-16"
        ),
        b'<!DOCTYPE a [<!ENTITY x SYSTEM "file:///etc/passwd">]><a>&x;</a>',
    ],
)
def test_unsafe_or_broken_xml_is_rejected(content: bytes) -> None:
    with pytest.raises(ReportError):
        read_junit("s", [content])


@pytest.mark.parametrize(
    ("test", "expected"),
    [
        ("api::m::t[1-201]", "api::m::t"),
        ("api::m::t[a::b]", "api::m::t"),
        ("s::C::t(long, long)[2]", "s::C::t(long, long)"),
        ("api::m::t", "api::m::t"),
        ("web::App.test.tsx::[중요] 표시", "web::App.test.tsx::[중요] 표시"),
    ],
)
def test_parameters_are_removed_from_names(test: str, expected: str) -> None:
    assert without_parameters(test) == expected


def test_lcov_paths_lines_and_branches() -> None:
    content = (
        b"SF:app/a.py\nDA:1,3\nDA:2,0\nBRDA:1,0,0,1\nBRDA:1,0,1,-\nBRDA:1,0,2,0\nend_of_record\n"
    )

    file = read_lcov(content, "backend")["backend/app/a.py"]

    assert file.lines == {1: True, 2: False}
    assert file.branches == {1: (1, 3)}


def test_jacoco_paths_lines_and_branches() -> None:
    content = b"""<!DOCTYPE report PUBLIC "-//JACOCO//DTD Report 1.1//EN" "report.dtd">
    <report name="r"><package name="com/x"><sourcefile name="A.java">
      <line nr="3" mi="0" ci="4" mb="1" cb="3"/><line nr="4" mi="2" ci="0" mb="0" cb="0"/>
    </sourcefile></package></report>"""

    file = read_jacoco(content, "src/main/java")["src/main/java/com/x/A.java"]

    assert file.lines == {3: True, 4: False}
    assert file.branches == {3: (3, 4)}


def test_first_line_of_an_uncalled_function_is_not_covered() -> None:
    lcov = b"SF:a\nFN:1,f\nFN:2,3,g\nFN:4,g\nFNDA:2,f\nFNDA:0,g\nFNDA:1,g\n"
    lcov += b"DA:1,1\nDA:2,1\nDA:3,0\nDA:4,1\nend_of_record\n"
    assert read_lcov(lcov, "")["a"].lines == {1: True, 2: False, 3: False, 4: True}

    jacoco = b"""<report><package name="p"><class name="p/A" sourcefilename="A.java">
      <method name="f" line="1"><counter type="METHOD" missed="1" covered="0"/></method>
      <method name="g" line="2"><counter type="METHOD" missed="0" covered="1"/></method>
    </class><sourcefile name="A.java"><line nr="1" mi="1" ci="1" mb="0" cb="0"/>
      <line nr="2" mi="0" ci="1" mb="0" cb="0"/></sourcefile></package></report>"""
    assert read_jacoco(jacoco, "")["p/A.java"].lines == {1: False, 2: True}


def test_line_with_an_uncalled_unnamed_function_stays_covered() -> None:
    file = read_lcov(b"SF:a\nFN:1,(anonymous_0)\nFNDA:0,(anonymous_0)\nDA:1,1\n", "")["a"]

    assert (file.lines, file.uncalled_unnamed) == ({1: True}, {1})


def test_empty_or_broken_coverage_is_rejected() -> None:
    with pytest.raises(ReportError):
        read_lcov(b"", "")
    with pytest.raises(ReportError):
        read_lcov(b"SF:a\nDA:x,1\n", "")
    with pytest.raises(ReportError):
        read_lcov(b"SF:a\nFNDA:0,f\n", "")
    with pytest.raises(ReportError):
        read_jacoco(b"<report/>", "")
    with pytest.raises(ReportError):
        read_jacoco(
            b'<r><package name="p"><sourcefile name="A"><line/></sourcefile></package></r>', ""
        )


def test_sarif_findings_rules_and_warnings() -> None:
    region = {"startLine": 4, "endLine": 6}
    location = {"physicalLocation": {"artifactLocation": {"uri": "./src/a.py"}, "region": region}}
    result = {"ruleId": "r1", "message": {"text": "문제"}, "locations": [location]}
    run = {
        "tool": {
            "driver": {
                "rules": [{"id": "r1", "properties": {"security-severity": "8.6"}}, {"id": "r2"}]
            }
        },
        "invocations": [{"toolExecutionNotifications": [{"message": {"text": "건너뜀"}}]}],
        "results": [
            {**result, "partialFingerprints": {"commitSha": "abc"}},
            {**result, "ruleId": "r2"},
        ],
    }

    scan = read_sarif(json.dumps({"runs": [run]}).encode())

    first, second = scan.findings
    assert (first.path, first.line, first.end_line) == ("src/a.py", 4, 6)
    assert (first.severity, first.commit, first.level) == (8.6, "abc", "warning")
    assert second.severity is None
    assert sorted(scan.rules) == ["r1", "r2"]
    assert scan.warnings == ("건너뜀",)


@pytest.mark.parametrize("content", [b"", b"[]", b'{"runs": [{}]}', b'{"runs": [{"tool": 1}]}'])
def test_broken_sarif_is_rejected(content: bytes) -> None:
    with pytest.raises(ReportError):
        read_sarif(content)
