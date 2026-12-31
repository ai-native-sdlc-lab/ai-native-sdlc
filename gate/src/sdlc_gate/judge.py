"""증거와 정책으로 PR 하나를 판정한다. PR의 코드는 실행하지 않는다."""

import datetime
from dataclasses import dataclass, replace
from pathlib import Path

from sdlc_gate import __version__
from sdlc_gate.case import Case, changed_works, defects_to_prove, load_evidence
from sdlc_gate.checks import CHECKS, RELEASE_CHECKS, Problem, Result, Status, is_release
from sdlc_gate.fields import RecordError
from sdlc_gate.gitrepo import Repo
from sdlc_gate.records import Waiver, read_policy, read_records

# 프로젝트의 상태를 보는 검사. 병합한 뒤에도 문제가 남으므로 예외가 만료될 때까지 이어진다.
# 다른 검사는 변경을 보므로, 그 변경과 함께 승인받은 예외만 쓴다.
_LASTING = ("G5", "G10", "R1", "R3")


@dataclass(frozen=True)
class Judgement:
    base: str
    head: str
    release: bool
    results: tuple[Result, ...]
    tool_version: str = __version__

    @property
    def passed(self) -> bool:
        return all(result.status is Status.PASS for result in self.results)


def judge(repo: Repo, base: str, head: str, evidence: Path, today: datetime.date) -> Judgement:
    before, after = repo.tree(base), repo.tree(head)
    try:
        policy = read_policy(before)  # PR이 기준을 스스로 바꾸지 못하게 기본 브랜치의 정책을 쓴다
    except RecordError as error:
        problem = Problem("policy", f"기본 브랜치의 정책: {error}", Status.UNKNOWN, waivable=False)
        return Judgement(base, head, False, (Result("G1", "증거", "정책 없음", (problem,)),))

    changes = repo.changes(base, head)
    old_records, new_records = read_records(before), read_records(after)
    proves_fix = bool(
        defects_to_prove(changed_works(changes, new_records), old_records, new_records)
    )
    case = Case(
        repo=repo,
        base=before,
        head=after,
        changes=changes,
        policy=policy,
        before=old_records,
        after=new_records,
        evidence=load_evidence(evidence, base, head, policy, changes, proves_fix),
        today=today,
    )
    release = is_release(case)
    results = [check(case) for check in (*CHECKS, *(RELEASE_CHECKS if release else ()))]
    waivers = list(new_records.waivers.values())
    written = {change.new for change in changes}
    return Judgement(
        base, head, release, tuple(_waive(r, waivers, written, today) for r in results)
    )


def _waive(
    result: Result, waivers: list[Waiver], written: set[str | None], today: datetime.date
) -> Result:
    """예외가 있는 문제를 승인할 것으로 옮긴다. 예외 파일은 두 역할의 승인이 있어야 병합된다."""
    remaining, approvals, notes = [], list(result.approvals), list(result.notes)
    for problem in result.problems:
        name = f"{result.gate}:{problem.key}"
        unusable = []
        for waiver in (w for w in waivers if name in w.problems):
            if not problem.waivable:
                unusable.append(f"예외를 둘 수 없는 항목입니다: {waiver.id}")
            elif waiver.expires < today:
                unusable.append(
                    f"만료된 예외라 적용하지 않았습니다: {waiver.id} ({waiver.expires})"
                )
            elif result.gate not in _LASTING and waiver.path not in written:
                unusable.append(f"예전 PR의 예외라 적용하지 않았습니다: {waiver.id}")
            else:
                approvals.append(f"예외 {waiver.id} 적용 ({waiver.expires}까지): {problem.message}")
                break
        else:
            remaining.append(problem)
            notes += unusable
    return replace(
        result, problems=tuple(remaining), approvals=tuple(approvals), notes=tuple(notes)
    )
