"""명령줄 도구. 종료 코드는 통과 0, 막힘 1, 실행할 수 없음 2다."""

import argparse
import datetime
import json
import os
import sys
from pathlib import Path

from sdlc_gate import __version__
from sdlc_gate.case import changed_works, defects_to_prove, removed_with_requirement
from sdlc_gate.evidence import EvidenceError
from sdlc_gate.fields import RecordError
from sdlc_gate.github import GitHubError, publish, verify_run
from sdlc_gate.gitrepo import GitError, Repo
from sdlc_gate.judge import judge
from sdlc_gate.listing import list_findings
from sdlc_gate.records import read_policy, read_records
from sdlc_gate.report import as_json, as_markdown
from sdlc_gate.scanning import MissingTools, Tools, run_scans
from sdlc_gate.testing import run_tests


def main(argv: list[str] | None = None) -> int:
    options = _parser().parse_args(argv)
    try:
        return _run(options)
    except (GitError, RecordError, MissingTools, GitHubError, EvidenceError) as error:
        print(f"sdlc-gate: {error}", file=sys.stderr)
        return 2


def _run(options: argparse.Namespace) -> int:
    if options.command == "verify-run":
        harness = Repo(options.harness)
        main = harness.commit("refs/remotes/origin/HEAD")
        verify_run(options.run_id, options.workflow, lambda sha: harness.contains(main, sha))
        return 0
    if options.command == "publish":
        print(publish(options.judgement, options.commit, options.url))
        return 0
    repo = Repo(options.repo)
    if options.command == "findings":
        commit = repo.commit(options.commit)
        policy = read_policy(repo.tree(commit))
        run_scans(repo, commit, commit, policy, Tools(options.tools.resolve()), options.evidence)
        found = list_findings(repo, commit, options.evidence)
        print(json.dumps(found, ensure_ascii=False, indent=2))
        return 0
    base, head = repo.commit(options.base), repo.commit(options.head)
    out: Path = options.evidence
    if options.command in ("test", "scan", "check"):
        policy = read_policy(repo.tree(base))
        if options.command in ("test", "check"):
            changes = repo.changes(base, head)
            before, after = read_records(repo.tree(base)), read_records(repo.tree(head))
            fixes = defects_to_prove(changed_works(changes, after), before, after)
            removed = removed_with_requirement(changes, before, after)
            run_tests(repo, base, head, policy, changes, bool(fixes), removed, out)
        # 테스트는 PR의 코드를 실행하므로, 그 코드가 점검 결과를 고치지 못하게 나중에 점검한다.
        if options.command in ("scan", "check"):
            run_scans(repo, base, head, policy, Tools(options.tools.resolve()), out)
    if options.command in ("test", "scan"):
        return 0
    result = out / "judgement.json"
    result.unlink(missing_ok=True)  # 판정하다 멈춰도 예전 결과가 남지 않게 한다
    judgement = judge(repo, base, head, out, datetime.datetime.now(datetime.UTC).date())
    result.write_text(as_json(judgement))
    print(as_markdown(judgement), end="")
    return 0 if judgement.passed else 1


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sdlc-gate", description="PR 하나를 검사하고 판정한다")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, text in (
        ("test", "테스트를 실행해 증거를 남긴다"),
        ("scan", "점검 도구를 실행해 증거를 남긴다"),
        ("judge", "증거를 읽어 판정한다"),
        ("check", "위의 세 가지를 차례로 한다"),
    ):
        command = commands.add_parser(name, help=text)
        command.add_argument("--repo", type=Path, default=Path())
        command.add_argument("--base", required=True, help="기본 브랜치")
        command.add_argument("--head", default="HEAD", help="판정할 커밋")
        command.add_argument("--evidence", type=Path, required=True, help="증거를 둘 폴더")
        if name in ("scan", "check"):
            _add_tools(command)
    listing = commands.add_parser("findings", help="한 커밋에 남아 있는 점검 결과를 모두 보여 준다")
    listing.add_argument("--repo", type=Path, default=Path())
    listing.add_argument("--commit", default="HEAD")
    listing.add_argument("--evidence", type=Path, required=True, help="점검 결과를 둘 폴더")
    _add_tools(listing)
    verify = commands.add_parser("verify-run", help="GitHub: 증거를 만든 실행을 확인한다")
    verify.add_argument("--run-id", type=int, required=True)
    verify.add_argument("--workflow", required=True, help="<소유자>/<저장소>/<워크플로 경로>")
    verify.add_argument("--harness", type=Path, required=True, help="하네스 저장소의 전체 기록")
    post = commands.add_parser("publish", help="GitHub: 판정을 검사 결과로 올린다")
    post.add_argument("--judgement", type=Path, required=True, help="judge의 결과를 둔 폴더")
    post.add_argument("--commit", required=True)
    post.add_argument("--url", required=True, help="실행 기록의 주소")
    return parser


def _add_tools(command: argparse.ArgumentParser) -> None:
    tools = os.environ.get("SDLC_GATE_TOOLS")
    command.add_argument(
        "--tools",
        type=Path,
        default=tools,
        required=tools is None,
        help="점검 도구를 설치한 폴더 (환경 변수 SDLC_GATE_TOOLS)",
    )
