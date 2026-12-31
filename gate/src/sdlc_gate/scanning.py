"""점검 도구를 실행하고 결과(SARIF)를 증거로 남긴다. 검사 대상의 코드는 실행하지 않는다.

PR 안의 주석이나 설정 파일로 결과를 숨기지 못하게 하는 옵션을 도구마다 켠다.
"""

import json
import re
import shutil
import subprocess
import tempfile
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlparse

from sdlc_gate import __version__
from sdlc_gate.evidence import SCANS, Manifest, ScanRun, StoredFile, store, write_manifest
from sdlc_gate.gitrepo import Repo, Tree
from sdlc_gate.process import Finished, execute
from sdlc_gate.records import RULES, Policy, files_in, rule_name

SEMGREP = "semgrep"
GITLEAKS = "gitleaks"
OSV = "osv-scanner"
REQUIRED = ((SEMGREP, "base"), (SEMGREP, "head"), (OSV, "base"), (OSV, "head"), (GITLEAKS, "head"))
SUCCESS_CODES = {SEMGREP: (0,), GITLEAKS: (0,), OSV: (0, 1)}  # OSV는 취약점이 있으면 1

BASE_RULES = "recurrence-base"
HEAD_RULES = "recurrence-head"

_NODE_MODULE = re.compile(rb"""(['"])node:([a-z_0-9/]+)\1""")
_SCRIPT = re.compile(r"\.[cm]?[jt]sx?$")
_SKIPPED_PATHS = re.compile(r"(?ms)^(\[allowlist\]\n(?:(?!^\[).)*?)^paths = \[\n.*?^\]\n")
_TIMEOUT = 600


class MissingTools(Exception):
    pass


@dataclass(frozen=True)
class Tools:
    """install.sh로 설치한 폴더."""

    folder: Path

    def path(self, tool: str) -> str:
        return str(self.folder / "bin" / tool)

    @property
    def rules(self) -> Path:
        return self.folder / "semgrep-rules"

    @property
    def gitleaks_config(self) -> Path:
        return self.folder / "gitleaks.toml"

    def check(self) -> None:
        files = [*(Path(self.path(t)) for t in (SEMGREP, GITLEAKS, OSV)), self.gitleaks_config]
        if not all(file.is_file() for file in files) or not self.rules.is_dir():
            raise MissingTools(f"{self.folder}에 점검 도구가 없습니다. gate/tools/install.sh 참고")


def run_scans(repo: Repo, base: str, head: str, policy: Policy, tools: Tools, out: Path) -> None:
    tools.check()
    with tempfile.TemporaryDirectory(prefix="sdlc-gate-") as name, ThreadPoolExecutor() as pool:
        work = Path(name)
        trees = {"base": repo.tree(base), "head": repo.tree(head)}
        for target, tree in trees.items():
            tree.extract(work / target)
            for file in (work / target).rglob("*"):
                if _SCRIPT.search(file.name) and file.is_file() and not file.is_symlink():
                    file.write_bytes(_drop_node_prefix(file.read_bytes()))
        configs = _semgrep_configs(policy, tools, trees, work / "rules")

        jobs = [pool.submit(_semgrep, tools, work, target, configs, out) for target in trees]
        jobs += [pool.submit(_osv, tools, work, target, out) for target in trees]
        jobs.append(pool.submit(_gitleaks, tools, repo, work, base, head, out))
        runs = tuple(job.result() for job in jobs)
    write_manifest(out, SCANS, Manifest(base, head, __version__, runs))


def _semgrep_configs(
    policy: Policy, tools: Tools, trees: dict[str, Tree], folder: Path
) -> list[Path]:
    """제공 규칙과 재발 방지 규칙. PR이 규칙을 지우거나 고쳐도 원래 규칙은 그대로 돌린다."""
    configs = []
    for name in policy.semgrep_rules:
        source = tools.rules / name
        if not source.is_dir():
            raise MissingTools(f"Semgrep 규칙 폴더가 없습니다: {name}")
        configs.append(source)
    for target, tree in trees.items():
        for path in files_in(tree, RULES, ".yaml"):
            content = tree.read(path) or b""
            if target == "head" and content == trees["base"].read(path):
                continue
            # 규칙마다 폴더를 나누면 결과의 규칙 이름에서 어느 파일인지 알 수 있다.
            store(
                folder,
                f"recurrence-{target}/{rule_name(path)}/rule.yaml",
                _drop_node_prefix(content),
            )
    return configs + sorted(folder.glob("recurrence-*"))


def _drop_node_prefix(content: bytes) -> bytes:
    """제공 규칙은 `child_process`만 알고 `node:child_process`는 모른다.

    점검용 사본과 재발 방지 규칙에서 `node:`를 떼어 같은 모듈로 보게 한다. 줄 번호는 그대로다.
    """
    return _NODE_MODULE.sub(rb"\1\2\1", content)


def _semgrep(tools: Tools, work: Path, target: str, configs: Sequence[Path], out: Path) -> ScanRun:
    result = work / f"semgrep-{target}.sarif"
    argv = [
        tools.path(SEMGREP), "scan", "--metrics=off", "--disable-version-check",
        "--disable-nosem", "--no-git-ignore", "--x-ignore-semgrepignore-files",
        "--max-target-bytes=0", "--quiet", "--sarif", f"--output={result}",
        *(f"--config={config}" for config in configs), ".",
    ]  # fmt: skip
    env = {"SEMGREP_SEND_METRICS": "off", "HOME": str(work)}
    done = execute(argv, work / target, _log(out, SEMGREP, target), _TIMEOUT, env)
    prefixes = [_dotted(tools.rules), _dotted(work / "rules")]
    return _record(tools, SEMGREP, target, done, result, work / target, out, prefixes)


def _dotted(folder: Path) -> str:
    """Semgrep은 규칙 파일의 경로를 점으로 이어 규칙 이름 앞에 붙인다."""
    return str(folder).strip("/").replace("/", ".") + "."


def _osv(tools: Tools, work: Path, target: str, out: Path) -> ScanRun:
    result = work / f"osv-{target}.sarif"
    config = work / f"osv-{target}.toml"
    config.touch()  # 빈 설정을 지정하면 검사 대상 안의 osv-scanner.toml을 읽지 않는다
    argv = [
        tools.path(OSV), "scan", "source", "--recursive", "--no-ignore", "--no-resolve",
        "--allow-no-lockfiles", f"--config={config}", "--format=sarif",
        f"--output-file={result}", str(work / target),
    ]  # fmt: skip
    done = execute(argv, work, _log(out, OSV, target), _TIMEOUT)
    return _record(tools, OSV, target, done, result, work / target, out)


type Version = tuple[str, str, bytes]  # 커밋, 경로, 내용


def _gitleaks(tools: Tools, repo: Repo, work: Path, base: str, head: str, out: Path) -> ScanRun:
    """PR의 커밋들이 쓴 파일을 모두 온전한 내용으로 검사한다.

    커밋마다 바뀐 줄만 보면 두 커밋에 나눠 넣은 키를 놓친다. 파일로 풀어 검사하면 Gitleaks가
    PDF나 압축 파일처럼 보이는 것을 건너뛴다. 그래서 임시 저장소의 한 커밋에 모두 넣는다.
    """
    versions = list(repo.written_files(base, head))
    folder = work / "versions"
    _commit_versions(versions, folder)
    result = work / "gitleaks.sarif"
    config = work / "gitleaks.toml"
    config.write_text(_search_every_path(tools.gitleaks_config.read_text()))
    argv = [
        tools.path(GITLEAKS), "git", "--no-banner", "--redact", "--exit-code=0",
        "--ignore-gitleaks-allow", f"--config={config}", "--report-format=sarif",
        f"--report-path={result}", "--log-opts=--text versions", str(folder),
    ]  # fmt: skip
    done = execute(argv, work, _log(out, GITLEAKS, "head"), _TIMEOUT)
    if result.is_file():
        _restore_origin(result, versions)
    return _record(tools, GITLEAKS, "head", done, result, work, out)


def _commit_versions(versions: list[Version], folder: Path) -> None:
    """파일을 `번호/원래 경로`로 넣는다. NUL을 빼면 UTF-16으로 쓴 영문과 숫자도 읽힌다."""
    parts = [b"commit refs/heads/versions\ncommitter x <x@example.invalid> 0 +0000\ndata 0\n"]
    for number, (_, path, content) in enumerate(versions):
        name = f"{number}/{path}".encode("utf-8", "surrogateescape")
        for character, escaped in ((b"\\", b"\\\\"), (b'"', b'\\"'), (b"\n", b"\\n")):
            name = name.replace(character, escaped)
        text = content.replace(b"\0", b"")
        parts.append(b'M 100644 inline "%s"\ndata %d\n%s\n' % (name, len(text), text))
    subprocess.run(["git", "init", "--quiet", "--bare", str(folder)], check=True)
    command = ["git", "-C", str(folder), "fast-import", "--quiet"]
    subprocess.run(command, input=b"".join(parts), check=True, capture_output=True)


def _restore_origin(result: Path, versions: list[Version]) -> None:
    """임시 저장소의 경로와 커밋을 원래 것으로 되돌린다."""
    report = json.loads(result.read_bytes())
    for run in report["runs"]:
        for found in run.get("results") or []:
            location = found["locations"][0]["physicalLocation"]["artifactLocation"]
            number = location["uri"].split("/", 1)[0]
            commit, location["uri"], _ = versions[int(number)]
            found["partialFingerprints"] = {"commitSha": commit}
    result.write_text(json.dumps(report))


def _search_every_path(config: str) -> str:
    """Gitleaks의 기본 설정은 그림, 잠금 파일 같은 경로를 건너뛴다. 그 목록만 뺀다."""
    changed, count = _SKIPPED_PATHS.subn(r"\1", config, count=1)
    if count != 1:
        raise MissingTools(
            "Gitleaks 설정의 형식이 다릅니다. gate/tools/install.sh로 다시 설치하세요"
        )
    return changed


def _record(
    tools: Tools,
    tool: str,
    target: str,
    done: Finished,
    result: Path,
    tree: Path,
    out: Path,
    prefixes: Sequence[str] = (),
) -> ScanRun:
    stored: StoredFile | None = None
    if done.exit_code in SUCCESS_CODES[tool] and result.is_file():
        stored = store(
            out, f"scans/{tool}-{target}.sarif", _tidy(result.read_bytes(), tree, prefixes)
        )
    return ScanRun(
        tool=tool,
        version=_version(tools, tool),
        target=target,
        exit_code=done.exit_code,
        started=done.started,
        finished=done.ended,
        result=stored,
    )


def _tidy(content: bytes, tree: Path, prefixes: Sequence[str]) -> bytes:
    """실행한 PC의 경로를 떼고, 판정에 필요 없는 값을 지운다.

    작성자의 이름과 이메일, 다시 배포할 수 없는 규칙 본문이 증거에 남지 않게 한다.
    """

    def short(rule: str) -> str:
        return next((rule.removeprefix(p) for p in prefixes if rule.startswith(p)), rule)

    report = json.loads(content)
    for run in report["runs"]:
        driver = run["tool"]["driver"]
        driver["rules"] = [
            {
                "id": short(rule["id"]),
                "defaultConfiguration": rule.get("defaultConfiguration") or {},
                "properties": {
                    key: value
                    for key, value in (rule.get("properties") or {}).items()
                    if key == "security-severity"
                },
            }
            for rule in driver.get("rules") or []
        ]
        for result in run.get("results") or []:
            result["ruleId"] = short(result["ruleId"])
            marks = result.get("partialFingerprints") or {}
            result["partialFingerprints"] = {k: v for k, v in marks.items() if k == "commitSha"}
            for location in result["locations"]:
                artifact = location["physicalLocation"]["artifactLocation"]
                artifact["uri"] = _relative(artifact["uri"], tree)
    return json.dumps(report, ensure_ascii=False).encode()


def _relative(uri: str, tree: Path) -> str:
    path = Path(unquote(urlparse(uri).path) if uri.startswith("file://") else uri)
    return str(path.relative_to(tree) if path.is_relative_to(tree) else path)


def _version(tools: Tools, tool: str) -> str:
    log = Path(tempfile.mkdtemp(prefix="sdlc-gate-"))
    try:
        env = {"SEMGREP_ENABLE_VERSION_CHECK": "0", "HOME": str(log)}
        execute([tools.path(tool), "--version"], log, log / "version", 60, env)
        found = re.search(r"\d+\.\d+\.\d+", (log / "version").read_text().split("\n", 1)[1])
        return found.group() if found else ""
    finally:
        shutil.rmtree(log)


def _log(out: Path, tool: str, target: str) -> Path:
    return out / "logs" / f"{tool}-{target}.log"
