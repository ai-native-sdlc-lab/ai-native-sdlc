"""판정 결과를 JSON과 마크다운으로 만든다."""

import json
import re
from typing import Any

from sdlc_gate.checks import Problem, Result, Status
from sdlc_gate.judge import Judgement

_STATUS = {Status.PASS: "통과", Status.FAIL: "실패", Status.UNKNOWN: "평가 못 함"}
_MAX_ITEMS = 20  # 검사 하나에서 보여 줄 수


def as_json(judgement: Judgement) -> str:
    content = {
        "passed": judgement.passed,
        "release": judgement.release,
        "base": judgement.base,
        "head": judgement.head,
        "tool_version": judgement.tool_version,
        "results": [_result(result) for result in judgement.results],
    }
    return json.dumps(content, ensure_ascii=False, indent=2) + "\n"


def _result(result: Result) -> dict[str, Any]:
    return {
        "gate": result.gate,
        "title": result.title,
        "status": result.status,
        "summary": result.summary,
        "problems": [
            {
                "id": f"{result.gate}:{problem.key}",
                "status": problem.status,
                "message": problem.message,
                "waivable": problem.waivable,
            }
            for problem in result.problems
        ],
        "approvals": list(result.approvals),
        "notes": list(result.notes),
    }


def as_markdown(judgement: Judgement) -> str:
    target = "릴리스" if judgement.release else "병합"
    blocked = [result for result in judgement.results if result.status is not Status.PASS]
    if blocked:
        gates = ", ".join(f"{result.gate} {result.title}" for result in blocked)
        lines = [f"## {target} 막힘: {gates}"]
    else:
        lines = [f"## {target} 기준 통과", "", "사람의 승인이 남아 있습니다."]
    lines += ["", "| 검사 | 결과 | 내용 |", "|---|---|---|"]
    lines += [
        f"| {result.gate} {result.title} | {_STATUS[result.status]} | {_text(result.summary)} |"
        for result in judgement.results
    ]
    if blocked:
        lines += ["", "### 해결할 것", ""]
        for result in blocked:
            lines += _limited([_problem(result.gate, problem) for problem in result.problems])
    approvals = [(result.gate, text) for result in judgement.results for text in result.approvals]
    if approvals:  # 못 보고 승인하는 일이 없게 줄이지 않는다
        lines += ["", "### 승인이 필요한 것", ""]
        lines += [f"- {gate} {_text(text)}" for gate, text in approvals]
    if any(result.notes for result in judgement.results):
        lines += ["", "### 검토할 때 확인할 것", ""]
        for result in judgement.results:
            lines += _limited([f"- {result.gate} {_text(note)}" for note in result.notes])
    lines += ["", f"기준 `{judgement.base[:10]}` · 대상 `{judgement.head[:10]}`"]
    return "\n".join(lines) + "\n"


def _problem(gate: str, problem: Problem) -> str:
    line = f"- **{gate}** {_text(problem.message)}"
    return f"{line} (예외 이름: `{gate}:{problem.key}`)" if problem.waivable else line


def _limited(lines: list[str]) -> list[str]:
    hidden = len(lines) - _MAX_ITEMS
    return [*lines[:_MAX_ITEMS], f"- 그 밖에 {hidden}건"] if hidden > 0 else lines


def _text(value: str) -> str:
    """테스트 이름처럼 PR에서 온 글이 표나 링크를 만들지 못하게 한다."""
    return re.sub(r"([\\|<>\[\]@!*])", r"\\\1", re.sub(r"\s+", " ", value))
