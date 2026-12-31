import io
import json
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from sdlc_gate.github import MAX_BYTES, outcome, publish, untrusted

WORKFLOW = "org/harness/.github/workflows/gate-test.yml"
HEAD = "a" * 40


def run(**changes: Any) -> dict[str, Any]:
    called = [{"path": f"{WORKFLOW}@main", "sha": "good"}]
    return {"event": "pull_request", "referenced_workflows": called, **changes}


def check(run: dict[str, Any], jobs: int = 1) -> str | None:
    return untrusted(run, {"total_count": jobs}, WORKFLOW, lambda sha: sha == "good")


def test_harness_workflow_alone_is_trusted() -> None:
    assert check(run()) is None


@pytest.mark.parametrize(
    ("changes", "jobs"),
    [
        ({"event": "push"}, 1),
        ({"referenced_workflows": []}, 1),
        ({"referenced_workflows": None}, 1),
        ({"referenced_workflows": [{"path": "org/other/x.yml@main", "sha": "good"}]}, 1),
        ({"referenced_workflows": [{"path": f"{WORKFLOW}@evil", "sha": "evil"}]}, 1),
        ({"referenced_workflows": [*run()["referenced_workflows"]] * 2}, 2),
        ({}, 2),  # 하네스를 부르는 척하면서 다른 작업이 증거를 올린다
        ({}, 0),
    ],
)
def test_other_runs_are_not_trusted(changes: dict[str, Any], jobs: int) -> None:
    assert check(run(**changes), jobs)


def judged(folder: Path, report: str = "## 병합 기준 통과\n\n내용\n", **content: Any) -> Path:
    judgement = {"passed": True, "head": HEAD, **content}
    (folder / "judgement.json").write_text(json.dumps(judgement))
    (folder / "report.md").write_text(report)
    return folder


def test_outcome_follows_judgement(tmp_path: Path) -> None:
    assert outcome(judged(tmp_path), HEAD) == ("success", "병합 기준 통과", "\n내용\n")
    assert outcome(judged(tmp_path, passed=False), HEAD)[0] == "failure"


@pytest.mark.parametrize("passed", ["true", 1, None])
def test_only_true_passes(tmp_path: Path, passed: object) -> None:
    assert outcome(judged(tmp_path, passed=passed), HEAD)[0] == "failure"


def test_missing_or_other_judgement_fails(tmp_path: Path) -> None:
    assert outcome(tmp_path, HEAD)[0] == "failure"
    assert outcome(judged(tmp_path), "b" * 40)[0] == "failure"
    (tmp_path / "judgement.json").write_text("[]")
    assert outcome(tmp_path, HEAD)[0] == "failure"
    judged(tmp_path)
    (tmp_path / "report.md").unlink()
    assert outcome(tmp_path, HEAD)[0] == "failure"


def test_report_is_never_cut(tmp_path: Path) -> None:
    letters = MAX_BYTES // len("가".encode())
    fits = judged(tmp_path, "제목\n" + "가" * letters)
    assert outcome(fits, HEAD)[0] == "success"
    conclusion, _, summary = outcome(judged(tmp_path, "제목\n" + "가" * (letters + 1)), HEAD)
    assert conclusion == "failure"
    assert "가가" not in summary


def test_publish_posts_check_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[urllib.request.Request] = []

    def urlopen(request: urllib.request.Request, timeout: float) -> io.BytesIO:
        sent.append(request)
        return io.BytesIO(b"{}")

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    monkeypatch.setenv("GITHUB_API_URL", "https://api.example")
    monkeypatch.setenv("GITHUB_REPOSITORY", "org/project")
    monkeypatch.setenv("GITHUB_TOKEN", "token")

    assert publish(judged(tmp_path), HEAD, "https://run") == "success: 병합 기준 통과"
    assert sent[0].full_url == "https://api.example/repos/org/project/check-runs"
    assert isinstance(sent[0].data, bytes)
    body = json.loads(sent[0].data)
    assert (body["name"], body["head_sha"], body["conclusion"]) == ("quality-gate", HEAD, "success")
