"""Claude Code의 대화 기록에서 AI가 일한 시간, 사람을 기다린 시간, 토큰을 잰다.

사용법:
    python session_usage.py <대화 기록 폴더> [AI-DLC 작업 폴더]

사람을 기다린 시간에는 자리를 비운 시간도 들어간다. AI-DLC 작업 폴더를 주면 단계별로도 나눈다.
"""

import argparse
import json
import re
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

TOKENS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
AFTER = "(단계가 끝난 뒤)"

Span = tuple[datetime, datetime]
Request = tuple[datetime, str, dict[str, Any]]


def _rows(path: Path) -> Iterator[dict[str, Any]]:
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row.get("type") in ("user", "assistant") and row.get("timestamp"):
            yield row


def _at(row: dict[str, Any]) -> datetime:
    return datetime.fromisoformat(row["timestamp"])


def _blocks(row: dict[str, Any]) -> list[dict[str, Any]]:
    content = row["message"].get("content")
    return content if isinstance(content, list) else []


def waits(chat: Path) -> Iterator[Span]:
    """사람을 기다린 구간. 질문 상자를 띄우고 답할 때까지와, 답이 끝나고 다음 말을 들을 때까지다."""
    last: datetime | None = None
    asked: dict[str, datetime] = {}
    for row in _rows(chat):
        now = _at(row)
        for block in _blocks(row):
            if block.get("type") == "tool_use" and block.get("name") == "AskUserQuestion":
                asked[block["id"]] = now
            if block.get("type") == "tool_result" and block.get("tool_use_id") in asked:
                yield asked.pop(block["tool_use_id"]), now
        # 대화가 길어져 자동으로 넣은 요약도 사용자의 말처럼 적힌다. 출처로 가린다.
        if last and (row.get("origin") or {}).get("kind") == "human":
            yield last, now
        last = now


def requests(paths: list[Path]) -> list[Request]:
    """AI에 보낸 요청마다 하나. 답 하나가 여러 줄로 나뉘어 같은 사용량을 되풀이해 적는다."""
    found: dict[str, Request] = {}
    for path in paths:
        for row in _rows(path):
            message = row["message"]
            if row["type"] == "assistant" and message.get("usage"):
                found[message["id"]] = (_at(row), message["model"], message["usage"])
    return list(found.values())


def stage_ends(record: Path) -> list[tuple[datetime, str]]:
    """단계가 끝난 시각. 되돌아온 단계는 여러 번 나온다."""
    events = []
    for shard in sorted(record.glob("audit/*.md")):
        for block in shard.read_text(encoding="utf-8").split("\n---\n"):
            event = dict(re.findall(r"^\*\*([^*]+)\*\*: (.*)$", block, re.M))
            if "Event" in event and "Timestamp" in event:
                events.append((datetime.fromisoformat(event["Timestamp"]), event))
    # 작업 단위로 진행한 단계는 끝난 시각을 단위에 적고, 단계의 완료는 나중에 한꺼번에 적는다.
    by_unit = {event.get("Stage") for _, event in events if event["Event"] == "UNIT_COMPLETED"}
    ends = []
    for at, event in events:
        stage = event.get("Stage", "")
        if event["Event"] == "UNIT_COMPLETED" or (
            event["Event"] == "STAGE_COMPLETED" and stage not in by_unit
        ):
            ends.append((at, stage))
        elif event["Event"] == "GATE_REJECTED" and "Moved From" in event:
            ends.append((at, event["Moved From"]))
    return sorted(ends, key=lambda end: end[0])


def _overlap(spans: list[Span], start: datetime, end: datetime) -> timedelta:
    return sum((max(timedelta(), min(b, end) - max(a, start)) for a, b in spans), timedelta())


def measure(folder: Path, record: Path | None = None) -> dict[str, Any]:
    chats = sorted(folder.glob("*.jsonl"))
    if not chats:
        raise SystemExit(f"{folder}에 대화 기록이 없습니다")
    used = requests([*chats, *sorted(folder.glob("*/subagents/**/*.jsonl"))])
    waited = sorted(span for chat in chats for span in waits(chat))
    times = [_at(row) for chat in chats for row in _rows(chat)]
    start, end = min(times), max(times)

    def part(a: datetime, b: datetime) -> dict[str, int]:
        person = _overlap(waited, a, b)
        written = sum(u.get("output_tokens") or 0 for at, _, u in used if a < at <= b)
        return {
            "ai_seconds": round((b - a - person).total_seconds()),
            "waiting_seconds": round(person.total_seconds()),
            "output_tokens": written,
        }

    tokens: dict[str, dict[str, int]] = {}
    for _, model, usage in used:
        total = tokens.setdefault(model, dict.fromkeys(TOKENS, 0))
        for name in TOKENS:
            total[name] += usage.get(name) or 0
    whole = part(start, end)
    report: dict[str, Any] = {
        "started": start.isoformat(),
        "ended": end.isoformat(),
        "ai_seconds": whole["ai_seconds"],
        "waiting_seconds": whole["waiting_seconds"],
        "waits": [round((b - a).total_seconds()) for a, b in waited],
        "tokens": tokens,
    }
    if record:
        stages: dict[str, dict[str, int]] = {}
        previous = start
        for at, stage in [*stage_ends(record), (end, AFTER)]:
            seen = stages.setdefault(stage, {})
            for name, value in part(previous, at).items():
                seen[name] = seen.get(name, 0) + value
            previous = at
        report["stages"] = stages
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("folder", type=Path)
    parser.add_argument("record", type=Path, nargs="?")
    args = parser.parse_args()
    print(json.dumps(measure(args.folder, args.record), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
