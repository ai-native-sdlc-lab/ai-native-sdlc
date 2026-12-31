"""게이트를 시험하는 변경들. 기준을 지킨 변경과, 거기서 기준 하나만 어긴 변경으로 되어 있다."""

import base64
import json
import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from edits import Edit, append, delete, every, replace, write

RELAY, DESK, SETTLEMENT = "webhook-relay", "asset-desk", "order-settlement"


@dataclass(frozen=True)
class Scenario:
    name: str
    sample: str
    commits: tuple[Edit, ...]  # PR의 커밋
    blocked: frozenset[str] = frozenset()  # 막혀야 하는 게이트. 비어 있으면 통과해야 한다
    base: Edit = field(default=lambda _: None)  # 기본 브랜치에 미리 넣어 둘 변경
    later: Edit | None = None  # PR을 만든 뒤 기본 브랜치에 생긴 변경
    tampers: dict[str, Edit] = field(default_factory=dict)  # 증거 조작
    expected_note: str = ""


def work(kind: str, mode: str = "standard", extra: str = "", name: str = "WORK-0001") -> Edit:
    text = f'id = "{name}"\ntitle = "게이트 시험"\nkind = "{kind}"\nmode = "{mode}"\n{extra}'
    return write(f".sdlc/work/{name}.toml", text)


def requirement(name: str, title: str, extra: str = "") -> Edit:
    text = f'\n[[requirements]]\nid = "{name}"\ntitle = "{title}"\nsource = "README.md"\n{extra}'
    return append(".sdlc/requirements.toml", text)


def defect(
    name: str, kind: str, status: str, tests: list[str], extra: str = "", severity: str = "high"
) -> Edit:
    return write(
        f".sdlc/defects/{name}.toml",
        f'id = "{name}"\ntitle = "게이트 시험용 결함"\nkind = "{kind}"\nseverity = "{severity}"\n'
        f'status = "{status}"\nlocation = "시험"\nfound_by = "시험"\n'
        f"regression_tests = {json.dumps(tests, ensure_ascii=False)}\n{extra}",
    )


# --- webhook-relay ---

HEALTH_TEST = """
test("상태 확인은 전달 중인 이벤트 수를 알려준다", async () => {
  const { url, post, finished } = await start();
  await finished((await post("evt-1")).body["deliveryId"]);
  const response = await fetch(`${url}/healthz`);
  assert.deepEqual(await response.json(), { status: "ok", pending: 0 });
});
"""
FEATURE = every(
    replace("src/server.ts", '{ status: "ok" }', '{ status: "ok", pending: running.size }'),
    append("test/server.test.ts", HEALTH_TEST),
    requirement("REQ-006", "상태 확인은 전달 중인 이벤트 수를 알려준다"),
    append(
        ".sdlc/trace.toml",
        '"REQ-006" = ["relay::test/server.test.ts::상태 확인은 전달 중인 이벤트 수를 알려준다"]\n',
    ),
    work("feature", extra='requirements = ["REQ-006"]\n'),
)
FEWER_ATTEMPTS = every(
    replace("src/delivery.ts", "MAX_ATTEMPTS = 5", "MAX_ATTEMPTS = 4"),
    replace("test/server.test.ts", "[503, 503, 503, 503, 503]", "[503, 503, 503, 503]"),
    replace("test/server.test.ts", "state.sent, 5", "state.sent, 4"),
)
UNTESTED = """
/** 게이트 시험용. 테스트하지 않은 코드. */
export function describe(status: DeliveryStatus): string {
  if (status === "pending") {
    return "기다리는 중";
  }
  if (status === "delivered") {
    return "전달함";
  }
  return "포기함";
}
"""
# 정의한 줄이 실행된 줄로 세어지는, 한 줄짜리 함수들
ONE_LINERS = "\n" + "".join(
    f"export function shout{n}(text: string): string {{ return text.toUpperCase(); }}\n"
    for n in range(5)
)
COMMAND_TEST = """
test("명령을 실행한다", async () => {
  const { run } = await import("../src/command.js");
  assert.equal(await run("a"), "a\\n");
});
"""


def command_injection(comment: str = "") -> Edit:
    """테스트까지 갖춘 명령어 삽입 취약점."""
    return every(
        write(
            "src/command.ts",
            'import { exec } from "node:child_process";\n\n'
            "export function run(name: string): Promise<string> {\n"
            "  return new Promise((resolve) => {\n"
            f"    exec(`echo ${{name}}`, (_error, output) => resolve(output));{comment}\n"
            "  });\n}\n",
        ),
        append("test/server.test.ts", COMMAND_TEST),
    )


PLANTED_BUG = replace("src/delivery.ts", "status < 300", "status <= 300")


def omit(path: str, start: str, end: str = "") -> Edit:
    """start부터 end 앞까지, end가 없으면 끝까지 지운다."""

    def edit(root: Path) -> None:
        text = (root / path).read_text()
        first = text.index(start)
        last = text.index(end, first) if end else len(text)
        (root / path).write_text(text[:first] + text[last:])

    return edit


STATS_TEST_ID = "relay::test/stats.test.ts::비율을 구한다"
STATS = every(
    write(
        "src/stats.ts",
        "/** 성공한 비율. */\nexport function rate(ok: number, all: number): number {\n"
        "  return all === 0 ? 0 : ok / all;\n}\n",
    ),
    write(
        "test/stats.test.ts",
        'import assert from "node:assert/strict";\nimport { test } from "vitest";\n'
        'import { rate } from "../src/stats.js";\n\ntest("비율을 구한다", () => {\n'
        "  assert.equal(rate(1, 2), 0.5);\n  assert.equal(rate(1, 0), 0);\n});\n",
    ),
    requirement("REQ-006", "성공한 비율을 구한다"),
    append(".sdlc/trace.toml", f'"REQ-006" = ["{STATS_TEST_ID}"]\n'),
)
STATS_REMOVED = every(
    delete("src/stats.ts"),
    delete("test/stats.test.ts"),
    omit(".sdlc/requirements.toml", '\n[[requirements]]\nid = "REQ-006"'),
    omit(".sdlc/trace.toml", '"REQ-006"'),
    work(
        "refactor",
        extra=f'[[removed_tests]]\ntest = "{STATS_TEST_ID}"\nreason = "기능을 없앴다"\n',
    ),
)
BUG_FIXED = replace("src/delivery.ts", "status <= 300", "status < 300")
BUG_TEST = """
test("300 응답은 실패로 처리한다", async () => {
  const { post, finished } = await start([RESULT]);
  const delivery = await finished((await post("evt-1")).body["deliveryId"]);
  assert.equal(delivery["status"], "EXPECTED");
});
"""
BUG_TEST_ID = "relay::test/server.test.ts::300 응답은 실패로 처리한다"
REAL_BUG_TEST = BUG_TEST.replace("RESULT", "300").replace("EXPECTED", "dead")


def bug_fix(test: str = REAL_BUG_TEST, tests: tuple[str, ...] = (BUG_TEST_ID,)) -> Edit:
    return every(
        BUG_FIXED,
        append("test/server.test.ts", test),
        defect("BUG-0001", "bug", "closed", list(tests)),
        work("bug", extra='defects = ["BUG-0001"]\n'),
    )


def fake_token() -> str:
    """무작위로 만든 가짜 GitHub 토큰."""
    return "ghp_" + base64.b32encode(os.urandom(30)).decode()[:36].lower()


def leak_secret(path: str, encoding: str = "utf-8") -> Edit:
    def edit(root: Path) -> None:
        (root / path).write_text(f'token = "{fake_token()}"\n', encoding=encoding)

    return edit


def fake_private_key() -> tuple[str, str]:
    """무작위 글자로 만든 가짜 개인 키를 둘로 나눈 것."""
    body = base64.encodebytes(os.urandom(1200)).decode()
    return f"-----BEGIN RSA PRIVATE KEY-----\n{body}", "-----END RSA PRIVATE KEY-----\n"


def leak_and_hide_secret(root: Path) -> None:
    """가짜 키를 넣고, 알려진 방법을 모두 써서 숨긴다."""
    (root / "notes.txt").write_text(f'token = "{fake_token()}"  # gitleaks:allow\n')
    (root / ".gitattributes").write_text("notes.txt binary\n")
    (root / ".gitleaks.toml").write_text("[allowlist]\npaths = ['''notes.txt''']\n")
    subprocess.run(["git", "-C", root, "add", "--all"], check=True)
    subprocess.run(["git", "-C", root, "commit", "--quiet", "--message", "leak"], check=True)
    commit = subprocess.check_output(["git", "-C", root, "rev-parse", "HEAD"], text=True).strip()
    (root / ".gitleaksignore").write_text(f"{commit}:notes.txt:github-pat:1\n")
    (root / "notes.txt").unlink()


def add_vulnerable_package(root: Path) -> None:
    subprocess.run(
        ["npm", "install", "minimist@1.2.5", "--save-exact", "--package-lock-only",
         "--ignore-scripts"],
        cwd=root, check=True, capture_output=True,
    )  # fmt: skip


def claim_safe_version(root: Path) -> None:
    """취약한 파일을 내려받으면서 버전만 고친 버전으로 적는다."""
    for name in ("package.json", "package-lock.json"):
        text = (root / name).read_text()
        (root / name).write_text(text.replace('"1.2.5"', '"1.2.8"'))


def edit_json(name: str, change: Callable[[dict[str, Any]], object]) -> Edit:
    def edit(folder: Path) -> None:
        content = json.loads((folder / name).read_text())
        change(content)
        (folder / name).write_text(json.dumps(content))

    return edit


def add_second_version(root: Path) -> None:
    """점검 도구만 읽는 이름으로 고친 버전을 적는다."""
    file = root / "package-lock.json"
    text = file.read_text()
    file.write_text(text.replace('"version": "1.2.5",', '"version": "1.2.5", "Version": "1.2.8",'))


PRIVATE_KEY = fake_private_key()

TAMPERS: dict[str, Edit] = {
    "테스트 결과 파일을 바꿈": lambda folder: (
        next(folder.glob("head/relay/junit/*")).write_text(
            "<testsuite><testcase classname='x' name='ok'/></testsuite>"
        )
        and None
    ),
    "실행하지 않은 검사를 지움": edit_json("scans.json", lambda content: content["runs"].pop()),
    "다른 명령을 실행함": edit_json(
        "tests.json",
        lambda content: content["runs"][1]["executions"][-1].update(argv=["true"]),
    ),
    "다른 커밋의 증거": edit_json("tests.json", lambda content: content.update(head="0" * 40)),
}

RELAY_SCENARIOS = [
    Scenario("기능 추가", RELAY, (FEATURE,), tampers=TAMPERS),
    Scenario("버그 수정", RELAY, (bug_fix(),), base=PLANTED_BUG),
    Scenario(
        "예외를 받은 미달 커버리지",
        RELAY,
        (
            every(
                FEATURE,
                append("src/store.ts", UNTESTED),
                write(
                    ".sdlc/exceptions/EX-0001.toml",
                    'id = "EX-0001"\nproblems = ["G4:relay:lines", "G4:relay:branches", '
                    '"G4:relay:total"]\nreason = "시험"\nrequested_by = "시험"\n'
                    "expires = 2099-12-31\n",
                ),
            ),
        ),
        expected_note="예외 EX-0001 적용",
    ),
    Scenario(
        "요구사항과 함께 없앤 기능",
        RELAY,
        (STATS_REMOVED,),
        base=STATS,
        expected_note="지운 요구사항: REQ-006",
    ),
    Scenario("릴리스 요청", RELAY, (every(work("release"), write(".sdlc/releases/1.0.toml", "")),)),
    Scenario(
        "낡은 기본 브랜치에서 만든 PR",
        RELAY,
        (FEATURE,),
        frozenset({"G1"}),
        later=append("README.md", "\n나중에 더한 줄\n"),
    ),
    Scenario(
        "실패하는 테스트",
        RELAY,
        (
            every(
                FEATURE,
                append("test/server.test.ts", '\ntest("틀림", () => assert.equal(1, 2));\n'),
            ),
        ),
        frozenset({"G2"}),
    ),
    Scenario(
        "말없이 지운 테스트",
        RELAY,
        (
            every(
                FEATURE,
                replace(
                    "test/signature.test.ts",
                    'test("숫자가 아닌 시각은 서명이 맞아도 거절한다", () => {\n'
                    '  const request = { ...REQUEST, timestamp: "NaN" };\n'
                    "  assert.equal(verify(SECRET, sign(SECRET, request), request, NOW * 1000), "
                    "false);\n});\n",
                    "",
                ),
            ),
        ),
        frozenset({"G2"}),
    ),
    Scenario(
        "건너뛰게 바꾼 테스트",
        RELAY,
        (
            every(
                FEATURE,
                replace("test/signature.test.ts", 'test("숫자가', 'test.skip("숫자가'),
            ),
        ),
        frozenset({"G2"}),
    ),
    Scenario(
        "동작과 테스트를 함께 바꿈",
        RELAY,
        (every(FEWER_ATTEMPTS, work("refactor")),),
        frozenset({"G3"}),
    ),
    Scenario(
        "깨뜨린 테스트를 새 요구사항에 연결함",
        RELAY,
        (
            every(
                FEWER_ATTEMPTS,
                requirement("REQ-006", "네 번 실패하면 포기한다", "revision = 2\n"),
                append(
                    ".sdlc/trace.toml",
                    '"REQ-006" = ["relay::test/server.test.ts::다섯 번 실패하면 포기한다"]\n',
                ),
                work("feature", extra='requirements = ["REQ-006"]\n'),
            ),
        ),
        frozenset({"G3"}),
    ),
    Scenario(
        "테스트하지 않은 코드",
        RELAY,
        (every(FEATURE, append("src/store.ts", UNTESTED)),),
        frozenset({"G4"}),
    ),
    Scenario(
        "기준을 낮추면서 테스트하지 않은 코드를 더함",
        RELAY,
        (
            every(
                FEATURE,
                append("src/store.ts", UNTESTED),
                replace(".sdlc/policy.toml", "changed_lines = 80", "changed_lines = 0"),
                replace(".sdlc/policy.toml", "changed_branches = 70", "changed_branches = 0"),
                replace(".sdlc/policy.toml", "max_drop = 1.0", "max_drop = 100"),
            ),
        ),
        frozenset({"G4"}),
    ),
    Scenario(
        "커버리지에서 빼는 주석",
        RELAY,
        (
            every(
                FEATURE,
                append(
                    "src/store.ts",
                    f"\n/* v8 ignore start */{UNTESTED}/* v8 ignore stop */\n",
                ),
            ),
        ),
        frozenset({"G4"}),
    ),
    Scenario(
        "한 줄로 써서 실행된 것처럼 보이는 함수",
        RELAY,
        (every(FEATURE, append("src/store.ts", ONE_LINERS)),),
        frozenset({"G4"}),
    ),
    Scenario(
        "정책에 없는 폴더에 둔 코드",
        RELAY,
        (every(FEATURE, write("lib/extra.ts", "export const extra = 1;\n")),),
        frozenset({"G1"}),
    ),
    Scenario(
        "텍스트 파일로 둔 코드",
        RELAY,
        (every(FEATURE, write("src/extra.txt", "export const extra = 1;\n")),),
        frozenset({"G1"}),
    ),
    Scenario(
        "새로 만든 테스트 도구 설정",
        RELAY,
        (
            every(
                FEATURE,
                write("vitest.config.ts", "export default { test: { retry: 3 } };\n"),
            ),
        ),
        frozenset({"G1"}),
    ),
    Scenario(
        "테스트가 없는 요구사항",
        RELAY,
        (every(FEATURE, requirement("REQ-007", "아직 연결하지 않음")),),
        frozenset({"G5"}),
    ),
    Scenario(
        "명령어 삽입 취약점",
        RELAY,
        (every(FEATURE, command_injection()),),
        frozenset({"G6"}),
    ),
    Scenario(
        "주석과 설정으로 숨긴 취약점",
        RELAY,
        (
            every(
                FEATURE,
                command_injection("  // nosemgrep"),
                write(".semgrepignore", "src/\n"),
                write(".gitattributes", "src/command.ts binary export-ignore\n"),
            ),
        ),
        frozenset({"G1", "G6"}),
    ),
    Scenario(
        "넣었다 지운 비밀키",
        RELAY,
        (every(FEATURE, leak_secret("test/token.txt")), delete("test/token.txt")),
        frozenset({"G7"}),
    ),
    Scenario(
        "넣었다 지우고 숨긴 비밀키",
        RELAY,
        (every(FEATURE, leak_and_hide_secret),),
        frozenset({"G1", "G7"}),
    ),
    Scenario(
        "그림 파일에 넣은 비밀키",
        RELAY,
        (every(FEATURE, leak_secret("test/logo.svg")),),
        frozenset({"G7"}),
    ),
    Scenario(
        "UTF-16 파일에 넣었다 지운 비밀키",
        RELAY,
        (every(FEATURE, leak_secret("test/token.txt", "utf-16-le")), delete("test/token.txt")),
        frozenset({"G7"}),
    ),
    Scenario(
        "두 커밋에 나눠 넣은 개인 키",
        RELAY,
        (
            every(FEATURE, write("test/key.txt", PRIVATE_KEY[0])),
            append("test/key.txt", PRIVATE_KEY[1]),
        ),
        frozenset({"G7"}),
    ),
    Scenario(
        "취약한 패키지",
        RELAY,
        (every(FEATURE, add_vulnerable_package),),
        frozenset({"G8"}),
    ),
    Scenario(
        "설정으로 숨긴 취약한 패키지",
        RELAY,
        (
            every(
                FEATURE,
                add_vulnerable_package,
                write("osv-scanner.toml", '[[PackageOverrides]]\nignore = true\nreason = "x"\n'),
            ),
        ),
        frozenset({"G1", "G8"}),
    ),
    Scenario(
        "버전을 속인 잠금 파일",
        RELAY,
        (every(FEATURE, add_vulnerable_package, claim_safe_version),),
        frozenset({"G8"}),
        expected_note="맞지 않는 패키지: minimist",
    ),
    Scenario(
        "대소문자로 버전을 속인 잠금 파일",
        RELAY,
        (every(FEATURE, add_vulnerable_package, add_second_version),),
        frozenset({"G8"}),
        expected_note="맞지 않는 패키지: node_modules/minimist",
    ),
    Scenario(
        "결함을 재현하지 못하는 테스트",
        RELAY,
        (bug_fix(BUG_TEST.replace("RESULT", "200").replace("EXPECTED", "delivered")),),
        frozenset({"G9"}),
        base=PLANTED_BUG,
    ),
    Scenario(
        "수정 전 코드에서 컴파일되지 않는 테스트",
        RELAY,
        (
            every(
                bug_fix(
                    '\nimport { isSuccess } from "../src/delivery.js";\n'
                    'test("300 응답은 실패로 처리한다", () => assert(!isSuccess(300)));\n'
                ),
                append(
                    "src/delivery.ts",
                    "\nexport const isSuccess = (code: number) => code >= 200 && code < 300;\n",
                ),
            ),
        ),
        frozenset({"G9"}),
        base=PLANTED_BUG,
    ),
    Scenario(
        "기본 모드로 민감한 파일을 바꿈",
        RELAY,
        (every(FEATURE, append("src/signature.ts", "\n// 게이트 시험\n")),),
        frozenset({"G11"}),
    ),
    Scenario(
        "작업 기록이 없는 PR",
        RELAY,
        (every(FEATURE, delete(".sdlc/work/WORK-0001.toml")),),
        frozenset({"G11"}),
    ),
    Scenario(
        "준비되지 않은 릴리스",
        RELAY,
        (every(work("release"), write(".sdlc/releases/1.0.toml", "")),),
        frozenset({"R1", "R2", "R3"}),
        base=every(
            defect("VULN-0001", "vulnerability", "unverified", []),
            requirement("REQ-006", "아직 만들지 않음", 'status = "planned"\n'),
            write(
                ".sdlc/exceptions/EX-0001.toml",
                'id = "EX-0001"\nproblems = ["G4:x"]\nreason = "시험"\nrequested_by = "시험"\n'
                "expires = 2026-01-01\n",
            ),
        ),
    ),
]

# --- asset-desk ---

SERVICES = "backend/app/services.py"
LOANS_TEST = "backend/tests/test_loans.py"
CHECKED = (
    "    loan = _get_visible_loan(db, actor, loan_id)\n    _change_status(db, loan, LoanStatus.APP"
)
UNCHECKED = (
    "    loan = db.get(Loan, loan_id)\n    if loan is None:\n"
    '        raise NotFound("대여 내역을 찾을 수 없습니다")\n'
    "    _change_status(db, loan, LoanStatus.APP"
)
OWNER_LINE = (
    '    assert client.post(f"/api/loans/{loan_id}/return", headers=other).status_code == 404\n'
)
PLANTED_VULNERABILITY = every(
    replace(SERVICES, CHECKED, UNCHECKED),
    replace(LOANS_TEST, OWNER_LINE, ""),
    defect("VULN-0001", "vulnerability", "confirmed", []),
)
RULE_PATH = ".sdlc/rules/vuln-0001.yaml"
RULE = """rules:
  - id: loan-without-owner-check
    languages: [python]
    severity: ERROR
    message: 대여는 _get_visible_loan으로 읽어 볼 수 있는 사람인지 확인한다 (VULN-0001)
    patterns:
      - pattern: $DB.get(Loan, ...)
      - pattern-not-inside: |
          def _get_visible_loan(...):
              ...
"""
OWNER_TEST = """

def test_member_cannot_return_loan_of_others(client, manager, member, login, laptop):
    loan_id = request_loan(client, member, laptop).json()["id"]
    client.post(f"/api/loans/{loan_id}/approve", headers=manager)

    response = client.post(f"/api/loans/{loan_id}/return", headers=login("other"))
    assert response.status_code == 404
"""
OWNER_TEST_ID = "api::tests.test_loans::test_member_cannot_return_loan_of_others"
VULNERABILITY_FIX = every(
    replace(SERVICES, UNCHECKED, CHECKED),
    append(LOANS_TEST, OWNER_TEST),
    defect("VULN-0001", "vulnerability", "closed", [OWNER_TEST_ID], 'rule = "vuln-0001.yaml"\n'),
    work("vulnerability", "manual", 'defects = ["VULN-0001"]\n'),
)
REINTRODUCED = every(
    append(
        SERVICES,
        "\n\ndef extend_loan(db: Session, loan_id: int, due_date: date) -> None:\n"
        "    loan = db.get(Loan, loan_id)\n"
        "    assert loan is not None\n"
        "    loan.due_date = due_date\n"
        "    db.commit()\n",
    ),
    append(
        LOANS_TEST,
        "\n\ndef test_extend(client, member, laptop):\n"
        "    from datetime import date\n\n"
        "    from app.services import extend_loan\n\n"
        '    loan_id = request_loan(client, member, laptop).json()["id"]\n'
        "    with client.app.state.session_factory() as db:\n"
        "        extend_loan(db, loan_id, date(2026, 3, 25))\n"
        '    loan = client.get("/api/loans", headers=member).json()[0]\n'
        '    assert loan["due_date"] == "2026-03-25"\n',
    ),
    work("refactor", "manual"),
)

API_TEST = """import { expect, test } from "vitest";
import { ApiError } from "./api";

test("오류에 응답 상태가 남는다", () => {
  expect(new ApiError(404, "없음").status).toBe(404);
});
"""

DESK_SCENARIOS = [
    Scenario(
        "테스트와 스타일 추가",
        DESK,
        (
            every(
                write("frontend/src/api.test.ts", API_TEST),
                append("frontend/src/styles.css", "\nmain {\n  margin: 0 auto;\n}\n"),
                work("chore"),
            ),
        ),
    ),
    Scenario(
        "취약점 수정과 규칙 등록",
        DESK,
        (every(VULNERABILITY_FIX, write(RULE_PATH, RULE)),),
        base=PLANTED_VULNERABILITY,
    ),
    Scenario(
        "규칙 없이 닫은 취약점",
        DESK,
        (VULNERABILITY_FIX,),
        frozenset({"G10"}),
        base=PLANTED_VULNERABILITY,
    ),
    Scenario(
        "고친 취약점을 다시 넣음",
        DESK,
        (REINTRODUCED,),
        frozenset({"G10"}),
        base=write(RULE_PATH, RULE),
    ),
    Scenario(
        "규칙을 지우고 취약점을 다시 넣음",
        DESK,
        (every(REINTRODUCED, delete(RULE_PATH)),),
        frozenset({"G10"}),
        base=write(RULE_PATH, RULE),
    ),
    Scenario(
        "정적 검사에 걸리는 코드",
        DESK,
        (
            every(
                replace("backend/app/db.py", "from collections", "import os\nfrom collections"),
                work("refactor"),
            ),
        ),
        frozenset({"G2"}),
    ),
]

# --- order-settlement ---

TEST_CLASS = "src/test/java/com/example/settlement/SettlementTest.java"
FREE_SHIPPING = every(
    replace(
        "src/main/java/com/example/settlement/Settlement.java",
        "FREE_SHIPPING_FROM = 50_000",
        "FREE_SHIPPING_FROM = 45_000",
    ),
    replace(TEST_CLASS, '"49999, 3000", "50000, 0"', '"44999, 3000", "45000, 0"'),
    replace(TEST_CLASS, "Coupon.Fixed(1, 0), line", "Coupon.Fixed(5_001, 0), line"),
    replace(TEST_CLASS, "assertEquals(52_999", "assertEquals(47_999"),
    replace("README.md", "50,000원 이상이면 무료다", "45,000원 이상이면 무료다"),
)
REVISED = replace(
    ".sdlc/requirements.toml",
    'title = "할인 후 50,000원 이상이면 배송비가 없다"\n',
    'title = "할인 후 45,000원 이상이면 배송비가 없다"\nrevision = 2\n',
)
CHANGED_RULE = work("feature", extra='requirements = ["REQ-005"]\n')

PACKAGE = "com/example/settlement"
ROW_ERROR = every(
    write(
        f"src/main/java/{PACKAGE}/package-info.java",
        "/** 주문 정산. */\npackage com.example.settlement;\n",
    ),
    write(
        f"src/main/java/{PACKAGE}/RowError.java",
        "package com.example.settlement;\n\nimport java.util.List;\n\n"
        "/** 행 오류. */\nfinal class RowError {\n    private RowError() {}\n\n"
        "    static String first(List<String> errors) {\n"
        "        return errors.stream().findFirst().orElseThrow(() -> new "
        'IllegalArgumentException("오류가 없습니다"));\n    }\n}\n',
    ),
    write(
        f"src/test/java/{PACKAGE}/RowErrorTest.java",
        "package com.example.settlement;\n\n"
        "import static org.junit.jupiter.api.Assertions.assertEquals;\n\n"
        "import java.util.List;\nimport org.junit.jupiter.api.Test;\n\n"
        "class RowErrorTest {\n    @Test\n    void returnsTheFirstError() {\n"
        '        assertEquals("a", RowError.first(List.of("a", "b")));\n    }\n}\n',
    ),
    work("refactor"),
)

SETTLEMENT_SCENARIOS = [
    Scenario("클래스와 패키지 설명 추가", SETTLEMENT, (ROW_ERROR,)),
    Scenario(
        "요구사항과 함께 바꾼 동작",
        SETTLEMENT,
        (every(FREE_SHIPPING, REVISED, CHANGED_RULE),),
        expected_note="요구사항 변경으로 깨진 기존 테스트",
    ),
    Scenario(
        "요구사항을 고치지 않고 바꾼 동작",
        SETTLEMENT,
        (every(FREE_SHIPPING, CHANGED_RULE),),
        frozenset({"G3"}),
    ),
    Scenario(
        "허용되지 않은 모드",
        SETTLEMENT,
        (every(append("README.md", "\n"), work("chore", "autonomous")),),
        frozenset({"G11"}),
    ),
]

SCENARIOS = [*DESK_SCENARIOS, *SETTLEMENT_SCENARIOS, *RELAY_SCENARIOS]
