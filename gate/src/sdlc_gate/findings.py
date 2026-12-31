"""점검 결과를 기본 브랜치와 비교해 새로 생긴 것을 가린다."""

import hashlib
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

from sdlc_gate.gitrepo import Change, Tree
from sdlc_gate.records import DefectStatus, Policy, Records
from sdlc_gate.reports import Finding

_PACKAGE = re.compile(r"^Package '(.+?)@[^@']*' is vulnerable")


@dataclass(frozen=True)
class Item:
    finding: Finding
    fingerprint: str  # 줄 번호가 밀려도 그대로인 이름. 결함 기록이 이 값으로 가리킨다

    @property
    def place(self) -> str:
        line = f":{self.finding.line}" if self.finding.line else ""
        return f"{self.finding.path}{line}"


def fingerprint(finding: Finding, tree: Tree, path: str | None = None) -> str:
    """규칙, 경로, 내용으로 만든 이름. 의존성은 내용 대신 패키지 이름을 쓴다."""
    package = _PACKAGE.match(finding.message)
    if package:
        anchor = package.group(1)
    else:
        content = tree.text(finding.path, finding.line, finding.end_line).strip()
        anchor = hashlib.sha256(content.encode()).hexdigest()[:12]
    return f"{finding.rule}|{path or finding.path}|{anchor}"


def items(findings: Iterable[Finding], tree: Tree) -> list[Item]:
    return [Item(finding, fingerprint(finding, tree)) for finding in findings]


def new_items(
    before: Iterable[Finding],
    after: Iterable[Finding],
    base: Tree,
    head: Tree,
    changes: list[Change],
) -> list[Item]:
    """after에서 before보다 늘어난 항목. 이름만 바뀐 파일은 같은 파일로 본다."""
    renamed = {c.old: c.new for c in changes if c.old and c.new and c.old != c.new}
    known = Counter(fingerprint(f, base, renamed.get(f.path)) for f in before)
    result = []
    for item in items(after, head):
        if known[item.fingerprint] > 0:
            known[item.fingerprint] -= 1
        else:
            result.append(item)
    return result


def dismissed(records: Records) -> Counter[str]:
    """오탐으로 닫았거나 심각도를 낮춘 항목과 그 수. 이 기록은 품질관리자가 승인해야 병합된다.

    똑같은 줄이 더 생기면 승인받은 수를 넘으므로 다시 막힌다.
    """
    return Counter(
        fingerprint
        for defect in records.defects.values()
        if defect.status is DefectStatus.FALSE_POSITIVE
        or (defect.status is DefectStatus.CONFIRMED and not defect.severity.is_high)
        for fingerprint in defect.fingerprints
    )


def is_high(finding: Finding, policy: Policy) -> bool:
    if finding.severity is not None:
        return finding.severity >= policy.high_severity
    if _PACKAGE.match(finding.message):
        return True  # 악성 패키지처럼 점수가 없는 의존성 취약점은 심각하다고 본다
    return policy.level_severity.get(finding.level, policy.high_severity) >= policy.high_severity
