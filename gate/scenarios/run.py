"""샘플의 사본에 변경을 만들어 `sdlc-gate check`를 실행하고, 예상한 게이트만 막는지 확인한다.

사용법: uv run python scenarios/run.py --tools ../.tools [이름의 일부 ...]
필요한 것: uv, npm, Docker, 네트워크
"""

import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from scenarios import SCENARIOS, SETTLEMENT, Scenario

ROOT = Path(__file__).resolve().parents[2]
WORKERS = 6
IGNORED = shutil.ignore_patterns(
    ".git",
    "node_modules",
    ".venv",
    ".m2",
    "target",
    "dist",
    "__pycache__",
    ".*_cache",
    ".coverage",
    "*.db",
)


def git(folder: Path, *args: str) -> str:
    command = ["git", "-C", str(folder), *args]
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout.strip()


def commit(folder: Path, message: str) -> None:
    git(folder, "add", "--all")
    git(folder, "commit", "--quiet", "--allow-empty", "--message", message)


def prepare(scenario: Scenario, repo: Path) -> None:
    shutil.copytree(ROOT / "samples" / scenario.sample, repo, ignore=IGNORED)
    git(repo, "init", "--quiet", "--initial-branch=main")
    git(repo, "config", "user.name", "scenario")
    git(repo, "config", "user.email", "scenario@example.invalid")
    scenario.base(repo)
    commit(repo, "base")
    git(repo, "switch", "--quiet", "--create", "work")
    for edit in scenario.commits:
        edit(repo)
        commit(repo, "change")
    if scenario.later:
        git(repo, "switch", "--quiet", "main")
        scenario.later(repo)
        commit(repo, "later")


def gate(command: str, repo: Path, evidence: Path, tools: Path) -> subprocess.CompletedProcess[str]:
    argv = [sys.executable, "-m", "sdlc_gate", command, f"--repo={repo}", "--base=main",
            "--head=work", f"--evidence={evidence}"]  # fmt: skip
    if command == "check":
        argv.append(f"--tools={tools}")
    return subprocess.run(argv, capture_output=True, text=True)


def verify(scenario: Scenario, folder: Path, tools: Path) -> list[tuple[str, bool, str]]:
    """(이름, 예상대로인지, 설명)의 목록. 증거를 조작한 경우도 하나씩 판정한다."""
    repo, evidence = folder / "repo", folder / "evidence"
    started = time.monotonic()
    prepare(scenario, repo)
    done = gate("check", repo, evidence, tools)
    label = f"[{scenario.sample}] {scenario.name}"
    if done.returncode not in (0, 1):
        return [(label, False, f"실행 오류: {done.stderr.strip()[-500:]}")]
    judgement = json.loads((evidence / "judgement.json").read_text())
    blocked = {r["gate"]: r for r in judgement["results"] if r["status"] != "pass"}
    seen = ", ".join(f"{gate} {r['status']}" for gate, r in blocked.items()) or "통과"
    ok = blocked.keys() == scenario.blocked and scenario.expected_note in done.stdout
    ok = ok and (done.returncode == 0) == (not scenario.blocked)
    detail = f"{seen} ({time.monotonic() - started:.0f}초)"
    if not ok:
        detail += f", 예상 {sorted(scenario.blocked) or '통과'}\n{done.stdout}"
    rows = [(label, ok, detail)]

    for name, tamper in scenario.tampers.items():
        copy = folder / "tampered"
        shutil.copytree(evidence, copy)
        tamper(copy)
        again = gate("judge", repo, copy, tools)
        stopped = "G1 증거 | 평가 못 함" in again.stdout and again.returncode == 1
        rows.append((f"[{scenario.sample}] 증거 조작: {name}", stopped, "G1 unknown"))
        shutil.rmtree(copy)
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tools", type=Path, required=True)
    parser.add_argument("names", nargs="*")
    options = parser.parse_args()
    chosen = [s for s in SCENARIOS if not options.names or any(n in s.name for n in options.names)]
    os.environ.setdefault("M2_REPO", str(ROOT / "samples" / SETTLEMENT / ".m2"))

    started = time.monotonic()
    with (
        tempfile.TemporaryDirectory(prefix="scenario-") as name,
        ThreadPoolExecutor(WORKERS) as pool,
    ):
        jobs = [
            pool.submit(verify, scenario, Path(name) / str(index), options.tools.resolve())
            for index, scenario in enumerate(chosen)
        ]
        rows = [row for job in jobs for row in job.result()]
    for label, ok, detail in rows:
        print(f"{'예상대로' if ok else '다름    '}  {label}: {detail}")
    passed = sum(ok for _, ok, _ in rows)
    print(f"\n{len(rows)}건 중 {passed}건이 예상대로 ({time.monotonic() - started:.0f}초)")
    print(datetime.datetime.now().astimezone().isoformat(timespec="seconds"))
    return 0 if passed == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
