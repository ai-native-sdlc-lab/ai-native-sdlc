"""GitHub Actions에서 판정할 때만 쓰는 기능. 증거의 출처를 확인하고, 판정을 검사 결과로 올린다."""

import json
import os
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

CHECK_NAME = "quality-gate"
MAX_BYTES = 65_535  # 문서에는 글자 수라고 적혀 있지만 GitHub는 바이트로 센다


class GitHubError(Exception):
    pass


def call(path: str, body: dict[str, Any] | None = None) -> Any:
    """현재 저장소의 API를 부른다. body가 있으면 POST다."""
    url = f"{os.environ['GITHUB_API_URL']}/repos/{os.environ['GITHUB_REPOSITORY']}/{path}"
    request = urllib.request.Request(
        url,
        data=None if body is None else json.dumps(body).encode(),
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        detail = error.read().decode(errors="replace")[:500]
        raise GitHubError(f"{path}: HTTP {error.code} {detail}") from error
    except (OSError, ValueError) as error:
        raise GitHubError(f"{path}: {error}") from error


def verify_run(run_id: int, workflow: str, is_released: Callable[[str], bool]) -> None:
    run = call(f"actions/runs/{run_id}")
    jobs = call(f"actions/runs/{run_id}/jobs?per_page=100")
    if reason := untrusted(run, jobs, workflow, is_released):
        raise GitHubError(f"증거를 만든 실행을 믿을 수 없습니다: {reason}")


def untrusted(
    run: dict[str, Any], jobs: dict[str, Any], workflow: str, is_released: Callable[[str], bool]
) -> str | None:
    """증거가 하네스의 테스트 워크플로에서만 나왔는지 본다. 아니면 이유를 돌려준다.

    다른 브랜치로 여는 PR은 그 브랜치의 워크플로로 돈다. 같은 커밋에 꾸민 증거를 붙이는 길이므로,
    작업이 하네스의 워크플로 하나뿐이어야 받아들인다.
    """
    if run["event"] != "pull_request":
        return f"PR이 아니라 {run['event']}(으)로 실행됐습니다"
    called = run.get("referenced_workflows") or []
    if [item["path"].split("@")[0] for item in called] != [workflow]:
        return "하네스의 테스트 워크플로만 불러야 합니다"
    if not is_released(called[0]["sha"]):
        return "하네스의 기본 브랜치에 없는 버전을 불렀습니다"
    if jobs["total_count"] != 1:
        return f"작업이 하나여야 하는데 {jobs['total_count']}개입니다"
    return None


def publish(folder: Path, commit: str, url: str) -> str:
    """판정을 검사 결과로 올리고 결론을 돌려준다."""
    conclusion, title, summary = outcome(folder, commit)
    call(
        "check-runs",
        {
            "name": CHECK_NAME,
            "head_sha": commit,
            "status": "completed",
            "conclusion": conclusion,
            "details_url": url,
            "output": {"title": title, "summary": summary},
        },
    )
    return f"{conclusion}: {title}"


def outcome(folder: Path, commit: str) -> tuple[str, str, str]:
    """(결론, 제목, 내용). 판정이 없거나 온전히 보여 줄 수 없으면 실패로 올린다."""
    try:
        judgement = json.loads((folder / "judgement.json").read_text())
        heading, _, report = (folder / "report.md").read_text().partition("\n")
        passed, head = judgement["passed"], judgement["head"]
    except (OSError, ValueError, KeyError, TypeError):
        return "failure", "판정을 끝내지 못했습니다", "실행 기록에서 이유를 확인하세요."
    if head != commit:
        return "failure", "다른 커밋의 판정입니다", f"판정한 커밋은 `{head}`입니다."
    if len(report.encode()) > MAX_BYTES:  # 승인할 것을 잘라 내면 못 보고 승인하게 된다
        text = "승인이 필요한 것을 모두 보여 줄 수 없습니다. PR을 나누세요."
        return "failure", "보고서가 GitHub의 크기 제한을 넘었습니다", text
    return "success" if passed is True else "failure", heading.removeprefix("## "), report
