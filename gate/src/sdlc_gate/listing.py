"""한 커밋에 남아 있는 점검 결과를 모두 보여 준다. 판정이 아니라 점검할 때 쓴다."""

from collections import Counter
from pathlib import Path
from typing import Any

from sdlc_gate.case import load_evidence
from sdlc_gate.evidence import EvidenceError
from sdlc_gate.findings import dismissed, is_high, items
from sdlc_gate.gitrepo import Repo
from sdlc_gate.records import read_policy, read_records
from sdlc_gate.scanning import OSV, SEMGREP


def list_findings(repo: Repo, commit: str, folder: Path) -> list[dict[str, Any]]:
    """점검 결과와, 결함 기록에서 이미 다룬 항목인지. 이름(id)은 결함 기록의 fingerprints에 쓴다."""
    tree = repo.tree(commit)
    policy, records = read_policy(tree), read_records(tree)
    scans = load_evidence(folder, commit, commit, policy, [], False).scans
    approved = dismissed(records)
    recorded = {
        name: defect.id for defect in records.defects.values() for name in defect.fingerprints
    }
    seen: Counter[str] = Counter()
    result = []
    for tool in (SEMGREP, OSV):
        scan = scans.get((tool, "head"))
        if scan is None:
            raise EvidenceError(f"{tool} 점검 결과가 없습니다")
        for item in items(scan.findings, tree):
            seen[item.fingerprint] += 1
            result.append(
                {
                    "tool": tool,
                    "id": item.fingerprint,
                    "place": item.place,
                    "high": is_high(item.finding, policy),
                    "message": item.finding.message,
                    "defect": recorded.get(item.fingerprint, ""),
                    "dismissed": seen[item.fingerprint] <= approved[item.fingerprint],
                }
            )
        result += [{"tool": tool, "warning": warning} for warning in scan.warnings]
    return result
