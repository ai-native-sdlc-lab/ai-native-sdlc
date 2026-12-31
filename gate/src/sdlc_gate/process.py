"""명령 하나를 실행하고 종료 코드와 시각을 남긴다."""

import os
import signal
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

COMMAND_NOT_FOUND = 127


@dataclass(frozen=True)
class Finished:
    exit_code: int | None  # 시간이 초과되면 None
    started: str
    ended: str


def execute(
    argv: Sequence[str],
    folder: Path,
    log: Path,
    timeout: float,
    env: Mapping[str, str] | None = None,
) -> Finished:
    """folder에서 실행하고 출력을 log에 덧붙인다. 시간이 초과되면 자식 프로세스까지 끝낸다."""
    log.parent.mkdir(parents=True, exist_ok=True)
    started = _now()
    with log.open("ab") as output:
        output.write(f"$ {' '.join(argv)}\n".encode())
        output.flush()
        try:
            process = subprocess.Popen(
                argv,
                cwd=folder,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                env={**os.environ, "CI": "1", **(env or {})},
                start_new_session=True,
            )
        except OSError as error:
            output.write(f"실행할 수 없습니다: {error}\n".encode())
            return Finished(COMMAND_NOT_FOUND, started, _now())
        exit_code: int | None
        try:
            exit_code = process.wait(timeout)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
            output.write(f"{timeout}초를 넘겨 중단했습니다\n".encode())
            exit_code = None
    return Finished(exit_code, started, _now())


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")
