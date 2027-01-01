import json
from pathlib import Path
from typing import Any

from session_usage import AFTER, measure


def row(at: str, kind: str, content: Any, **more: Any) -> dict[str, Any]:
    message = {"content": content, **more.pop("message", {})}
    return {"type": kind, "timestamp": f"2027-01-01T00:{at}Z", "message": message, **more}


def answer(at: str, name: str, output: int, content: Any = "") -> dict[str, Any]:
    usage = {"input_tokens": 1, "output_tokens": output}
    return row(at, "assistant", content, message={"id": name, "model": "opus", "usage": usage})


def write(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")


HUMAN = {"origin": {"kind": "human"}}


def test_waiting_is_split_from_work(tmp_path: Path) -> None:
    ask = [{"type": "tool_use", "name": "AskUserQuestion", "id": "q"}]
    reply = [{"type": "tool_result", "tool_use_id": "q"}]
    write(
        tmp_path / "chat.jsonl",
        [
            row("00:00", "user", "시작", **HUMAN),
            answer("01:00", "a", 10, ask),
            row("03:00", "user", reply),  # 질문에 2분 뒤 답했다
            answer("04:00", "b", 20),
            row("05:00", "user", "자동 요약", isCompactSummary=True),  # 사람의 말이 아니다
            answer("06:00", "c", 30),
            row("09:00", "user", "고마워", **HUMAN),  # 3분 뒤 말했다
            answer("10:00", "d", 40),
        ],
    )
    report = measure(tmp_path)
    assert report["waits"] == [120, 180]
    assert (report["ai_seconds"], report["waiting_seconds"]) == (300, 300)


def test_request_written_on_several_lines_counts_once_and_helpers_are_added(tmp_path: Path) -> None:
    write(tmp_path / "chat.jsonl", [answer("00:00", "a", 10), answer("00:01", "a", 10)])
    write(tmp_path / "chat/subagents/helper.jsonl", [answer("00:01", "b", 5)])
    assert measure(tmp_path)["tokens"]["opus"]["output_tokens"] == 15


def test_stages_follow_units_and_returns(tmp_path: Path) -> None:
    events = [
        ("01:00", "STAGE_COMPLETED", "design", ""),
        ("03:00", "UNIT_COMPLETED", "code", ""),
        ("03:10", "STAGE_COMPLETED", "code", ""),  # 단위가 끝난 뒤 한꺼번에 적은 완료
        ("05:00", "GATE_REJECTED", "code", "**Moved From**: test\n"),
        ("06:00", "UNIT_COMPLETED", "code", ""),
        ("08:00", "STAGE_COMPLETED", "test", ""),
    ]
    audit = tmp_path / "record/audit/clone.md"
    audit.parent.mkdir(parents=True)
    audit.write_text(
        "\n---\n".join(
            f"**Timestamp**: 2027-01-01T00:{at}Z\n**Event**: {event}\n**Stage**: {stage}\n{more}"
            for at, event, stage, more in events
        ),
        encoding="utf-8",
    )
    write(tmp_path / "chats/chat.jsonl", [answer("00:00", "a", 1), answer("09:00", "b", 2)])
    stages = measure(tmp_path / "chats", tmp_path / "record")["stages"]
    assert {name: part["ai_seconds"] for name, part in stages.items()} == {
        "design": 60,
        "code": 180,
        "test": 240,
        AFTER: 60,
    }
