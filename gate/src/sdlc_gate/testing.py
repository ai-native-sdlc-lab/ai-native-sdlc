"""기본 브랜치와 PR의 코드를 임시 폴더에 풀어 테스트를 실행하고 증거를 남긴다."""

import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from sdlc_gate import __version__
from sdlc_gate.evidence import (
    TESTS,
    Execution,
    Manifest,
    StoredFile,
    TestRun,
    Variant,
    commands_for,
    required_runs,
    store,
    write_manifest,
)
from sdlc_gate.gitrepo import Change, Repo, Tree
from sdlc_gate.process import execute
from sdlc_gate.records import Policy, Suite, matches

_CODE = {Variant.OLD_TESTS: Variant.HEAD, Variant.NEW_TESTS: Variant.BASE}


def run_tests(
    repo: Repo,
    base: str,
    head: str,
    policy: Policy,
    changes: list[Change],
    proves_fix: bool,
    removed_tests: set[str],
    out: Path,
) -> None:
    """removed_tests는 없앤 기능의 테스트 파일이다. PR의 코드에서 돌릴 수 없으므로 뺀다."""
    runs = required_runs(policy, changes, proves_fix)
    own = [(variant, suite) for variant, suite in runs if variant not in _CODE]
    swapped = [(variant, suite) for variant, suite in runs if variant in _CODE]
    trees = {Variant.BASE: repo.tree(base), Variant.HEAD: repo.tree(head)}

    with tempfile.TemporaryDirectory(prefix="sdlc-gate-") as name, ThreadPoolExecutor() as pool:
        folders = {variant: Path(name) / variant for variant in trees}
        for variant, tree in trees.items():
            tree.extract(folders[variant])

        def run(item: tuple[Variant, Suite]) -> TestRun:
            variant, suite = item
            return _run(variant, suite, folders[_CODE.get(variant, variant)], out)

        results = list(pool.map(run, own))
        # 같은 폴더에서 테스트 파일만 상대편 것으로 바꿔 다시 실행한다.
        for variant, suite in swapped:
            code = _CODE[variant]
            tests = Variant.BASE if code is Variant.HEAD else Variant.HEAD
            skipped = removed_tests if variant is Variant.OLD_TESTS else set()
            _replace_tests(suite, folders[code], trees[code], trees[tests], skipped)
        results += pool.map(run, swapped)
    write_manifest(out, TESTS, Manifest(base, head, __version__, tuple(results)))


def _run(variant: Variant, suite: Suite, tree: Path, out: Path) -> TestRun:
    folder = tree / suite.dir
    label = f"{variant}/{suite.name}"
    for pattern in (*suite.clean, suite.junit, suite.coverage):
        for path in folder.glob(pattern):
            _remove(path)

    executions: list[Execution] = []
    for phase, argv in commands_for(variant, suite):
        done = execute(argv, folder, out / "logs" / f"{label}.log", suite.timeout_seconds)
        executions.append(Execution(phase, argv, done.exit_code, done.started, done.ended))
        if executions[-1].stops_run:
            return TestRun(variant, suite.name, tuple(executions), (), ())
    return TestRun(
        variant=variant,
        suite=suite.name,
        executions=tuple(executions),
        junit=_keep(folder, suite.junit, out, f"{label}/junit"),
        coverage=_keep(folder, suite.coverage, out, f"{label}/coverage"),
    )


def _keep(folder: Path, pattern: str, out: Path, label: str) -> tuple[StoredFile, ...]:
    return tuple(
        store(out, f"{label}/{path.name}", path.read_bytes())
        for path in sorted(folder.glob(pattern))
        if path.is_file()
    )


def _replace_tests(
    suite: Suite, folder: Path, current: Tree, wanted: Tree, skipped: set[str]
) -> None:
    for path in current.files:
        if matches(path, suite.tests):
            _remove(folder / path)
    for path in wanted.files:
        if matches(path, suite.tests) and path not in skipped:
            target = folder / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(wanted.read(path) or b"")


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)
