# 2단계: 기존 도구 분석

분석일: 2026-12-31 · 기준: `HARNESS_KICKOFF.md` 10장 2단계

네 저장소의 문서와 코드를 읽기만 했고, 설치하거나 실행하지 않았다. "동작한다"는 표현은 문서와 코드에 그렇게 되어 있다는 뜻이며, 실제 동작은 3단계에서 확인한다.

## 1. 결론

- **AI-DLC를 기반으로 쓰는 방향은 유지한다.** 플러그인으로 단계, 센서, 범위, 규칙을 더할 수 있고 핵심 파일을 고칠 필요가 없다.
- **직접 만들 범위는 줄어든다.** 막는 센서, 커밋 출처 검증, 보안 패치 흐름의 뼈대가 AI-DLC에 이미 있다.
- **가장 중요한 빈틈은 결과를 AI가 적는다는 점이다.** AI-DLC와 test-pro의 테스트 결과, 커버리지, 추적표는 에이전트가 작성한 파일이다. 실제 실행 결과로 판정하는 일은 우리가 만들어야 한다.
- **품질 게이트는 새로운 아이디어가 아니다.** `agentic_sdlc_gates`와 `AISdlc`가 상당 부분을 이미 구현했다. 우리의 차별점은 취약점 발견부터 재발 방지까지 잇는 흐름과 효과 측정이다.

## 2. 분석한 버전

| 저장소 | 버전·커밋 | 라이선스 |
|---|---|---|
| awslabs/aidlc-workflows | v2.12.0 (2026-12-09), `a278ff752ef08068e491adaebd191767e4e203d9` | MIT-0 |
| └ plugins/test-pro | 0.1.1 (위 커밋에 포함) | MIT-0 |
| LordPotter7/AISdlc | 0.2.0, `1d781345ac144b98eda78d4c116e13051c631f75` | Apache-2.0 |
| trackmind-ai/sdlc-atlas | `f0345c7aa6a842542f6a70d1592838c3a306d3e0` | MIT |
| minw0607/agentic_sdlc_gates | `2da08e49463f38f02f0bf3ad959aaffa3f7b67c1` | `pyproject.toml`에 MIT, LICENSE 파일 없음 |

**고정할 버전으로 v2.12.0을 제안한다.** 분석 시점의 최신 안정 버전이다. 이후에는 거의 날마다 나오는 미리보기 버전만 있다.

## 3. 확정한 구분

| 영역 | 지시서 | 확정 | 우리가 할 일 |
|---|---|---|---|
| 단계 진행, 사람 승인, 상태·감사 기록 | 사용 | **사용** | 없음. 승인자의 신원 확인은 GitHub가 맡는다 |
| 추적표, 분기 커버리지, 경계값 테스트 | 사용 | **사용 + 확장** | 에이전트가 적은 결과를 실제 실행 결과와 대조한다 |
| 팀 협업, 세션 관리 | 우선 사용 | **사용** | 7단계에서 세션 3개로 시험한 뒤 보완 여부를 정한다 |
| 강제 품질 게이트 | 직접 개발 | **직접 개발 (범위 축소)** | 언어에 상관없는 판정기와 CI. 커밋 출처 검증은 AI-DLC 것을 쓴다 |
| AI 자율점검 | 내 도구 연결 | **어댑터만 직접 개발** | 입출력 형식과 공개 대체 도구 연결 |
| 취약점 패치와 재발 방지 | 직접 개발 | **확장** | `security-patch` 흐름에 재현 증명, 재점검, 규칙 등록을 더한다 |
| 역할별 화면과 승인 분리 | 직접 개발 | **직접 개발** | AI-DLC의 JSON 요약과 CI 기록을 읽어 HTML을 만든다 |
| 국내 SI 산출물 | 직접 개발 | **직접 개발 (변환만)** | 내용은 새로 쓰지 않고 기존 기록을 양식에 맞춘다 |
| 효과 측정 | 직접 개발 | **직접 개발** | AI-DLC는 단계별 토큰 사용량을 로컬에 기록한다. 다만 기본 Claude Code와 같은 기준으로 비교하려면 Claude Code 기록을 쓴다 (3단계에서 코드를 보고 정정) |
| Jira, Confluence | 선택 | **선택** | 변경 없음 |

## 4. 영역별 근거

### 단계 진행, 승인, 감사 기록

- 5개 국면, 33개 단계가 있고 범위(scope)에 따라 일부만 실행한다. 기본 범위 `classic`은 18개, `bugfix`는 9개, `security-patch`는 10개다. [범위 문서][scopes]
- 승인에는 사람의 실제 메시지가 필요하고, 환경 변수로만 이 검사를 끌 수 있다. [단계 문서][stages]
- 승인자 이름은 `git config user.name` 값이다. 문서도 "서명이나 신원 증명이 아니다"라고 밝힌다. [감사 문서][audit] 역할별 승인의 근거로는 쓸 수 없다.

### test-pro

- 분기 커버리지, 경계값, API 정상·오류 테스트, 추적표를 `build-and-test` 단계에 더한다. [README][testpro]
- 결과 파일 두 개를 **에이전트가 직접 작성**하고 센서는 그 값을 읽는다. 테스트를 실행하거나 커버리지 도구의 출력과 대조하지 않는다. [단계 지시][tp-bt]
- 추적표에 요구사항이 하나도 없으면 센서는 통과로 답한다. 결과 파일을 쓰지 않으면 센서가 확인할 것이 없어 누락도 알리지 않는다. [센서 코드][tp-sensor] 이는 지시서 4장의 "검사가 실행되지 않으면 막는다"와 반대다.
- 센서 두 개는 모두 참고용이다. README는 "막는 센서가 아직 없다"고 하지만, AI-DLC 본체에는 2.6.72(2026-08-24)부터 있다. README가 오래된 것이다.

### 막는 센서

- 승인 시점에 실행되는 센서는 `blocking`으로 선언할 수 있다. 문제 발견, 도구 없음, 시간 초과를 모두 실패로 처리한다. [센서 문서][sensors]
- 사람이 "Override blocking sensors"를 고르면 넘어갈 수 있고, 개발자 PC에서만 실행된다. 개발자에게 일찍 알려주는 용도로 쓰고 **최종 강제는 CI가 맡는다.**

### 커밋 출처 검증

- `aidlc attest resolve`는 PR의 각 파일이 검토받은 내용과 같은지 확인하고, 조건에 어긋나면 종료 코드 3을 낸다. 보호된 브랜치의 기록만 믿도록 지정할 수도 있다. [출처 검증 문서][attest]
- **한계:** 작업 단위(Unit)별 검토 기록이 필요하다. `bugfix`와 `security-patch`는 작업 단위를 나누지 않아 이 기록이 생기지 않는다. [코드 생성 단계][codegen] 따라서 패치 PR에는 그대로 쓸 수 없을 것으로 보이며, 3단계에서 확인한다.

### 품질 게이트: agentic_sdlc_gates

이 프로젝트와 가장 비슷하다. PR에서 비밀키, 취약한 의존성, 테스트, 커버리지, 요구사항 추적을 검사하고 하나의 필수 검사로 병합을 막는다.

| 배울 점 | 근거 |
|---|---|
| 실행하지 못한 검사를 통과가 아닌 "평가 못 함"으로 처리하고 막는다 | [`gates/report.py`][g-report] |
| GitHub는 건너뛴 작업을 통과로 보므로, 색이 아니라 결과 파일을 읽는 최종 판정 작업을 둔다 | [`factory-gates.yml`][g-flow] |
| 게이트 코드와 기준을 PR이 아니라 기준 브랜치와 고정 버전에서 가져온다 | [`reusable-workflow.md`][g-reuse] |
| PR의 테스트를 실행하는 작업과 그 결과를 판정하는 작업을 나눈다 | 위와 같음 |

그대로 쓰지 않는 이유:

- 테스트와 의존성 검사가 Python(pytest, `uv.lock`) 전용이다. 우리 샘플에는 Java와 TypeScript도 있다.
- 정적 분석, 취약점 확인과 패치, 재발 방지, 역할별 승인, 예외 만료가 없다.
- LICENSE 파일이 없어 **설계만 참고하고 코드는 가져오지 않는다.** 필요하면 저작자에게 먼저 확인한다.

### 증거 기록: AISdlc

- 저장소 밖에 있는 실행기가 검사를 직접 실행하고 명령, 종료 코드, 출력 해시, 커밋을 기록한다. 구현한 쪽이 만들 수 없는 숨긴 테스트를 함께 돌려 차이를 보고한다. 검토자는 구현자와 다른 모델 계열이어야 한다. [검증 문서][a-verify]
- 지시서의 원칙 2·3·4와 생각이 같다. **숨긴 테스트와 다른 모델의 검토는 자율점검의 "확인" 단계에 참고한다.**
- 증거에 서명이 없고 CI 연동은 제거됐다고 문서가 밝힌다. 병합을 막는 장치와 취약점 패치 흐름은 찾지 못했다.

### 승인 훅: sdlc-atlas

- 승인된 명세가 없으면 코드 수정을 막는다. 다만 훅이 `Edit`과 `Write` 도구만 검사하고, `.claude/gate-off` 파일을 만들면 꺼진다. [훅 설정][t-hooks]
- 개발자가 도구 설치를 거절하면 그 검사는 "건너뜀"으로 기록되고 계속 진행된다. [게이트 스크립트][t-gates] 우리 원칙과는 맞지 않는다.
- 보안 에이전트가 발견한 항목을 다른 인스턴스로 다시 확인하고, 확신 점수가 낮으면 버린다. 진짜 취약점도 AI 판단으로 버려질 수 있으므로, 심각도가 높은 항목은 사람이 승인해야 버릴 수 있게 한다.

### 취약점 패치

- `security-patch`는 요구사항 분석, 보안 요구사항, 코드 생성, 테스트, 배포를 잇는다. 취약점을 재현하는 회귀 테스트를 쓰라는 지시도 있다. [범위 정의][secpatch], [코드 생성 단계][codegen]
- 이 범위에서는 지원 에이전트가 기본으로 꺼져 있어 보안 담당 에이전트가 참여하지 않는다. 보안 테스트 지시서도 가장 상세한 깊이에서만 만든다. [테스트 단계][bt]
- 다음은 찾지 못했고 우리가 더한다.
  1. 점검 도구의 결과를 하나의 형식으로 받는 입구
  2. 재현 테스트가 **수정 전 실패, 수정 후 통과**했다는 실행 증명
  3. 우회 가능성과 새 취약점의 재점검
  4. 같은 유형을 막는 정적 규칙 등록 (AI-DLC의 학습 기능은 주로 글로 된 규칙을 남긴다)

### 팀 협업

- 작업 단위 하나는 한 사람만 맡을 수 있고, 충돌이 나거나 자동 병합 결과가 검토본과 다르면 병합을 거절한다. [팀 문서][team]
- 서로 다른 작업이 같은 파일을 고치는 것은 미리 막지 않고 사람이 판단하게 한다. 7단계에서 이 상황을 시험한다.

### 화면과 산출물

- 상태와 진행 요약은 터미널용이고, `aidlc engine runtime summary --json`으로 같은 수치를 받을 수 있다. [세션 문서][session] 역할별 화면은 없다.
- AISdlc의 화면은 별도 Windows 앱이라 가져오지 않는다.

| 우리 산출물 | 가져올 기록 |
|---|---|
| 요구사항 정의서 | `requirements.md`, `stories.md` |
| 설계서 | `components.md`, `decisions.md`, `functional-spec.md`, `contract-summary.md` |
| 테스트 계획서·케이스 | `unit-test-instructions.md`, test-pro의 경계값·API 문서 |
| 테스트 결과서 | **CI의 실행 기록** (에이전트가 쓴 `test-results.md`는 쓰지 않는다) |
| 요구사항 추적표 | `traceability.json`과 CI의 테스트 결과를 대조한 값 |
| 결함 목록, 보안점검 결과서 | 직접 만드는 취약점·결함 기록 |

## 5. 지시서에서 고칠 내용

사용자 승인을 받아 2026-12-31에 아래 내용을 `HARNESS_KICKOFF.md`에 반영했다.

| 위치 | 현재 | 제안 |
|---|---|---|
| 1장 | 내 기존 프로젝트 약 10개로 측정 | 샘플 3개로 개발하고 공개 오픈소스로 측정 |
| 2장 | 출발점인 구분표 | 이 문서 3장의 표 |
| 3장 | 플러그인 센서는 참고용으로 취급 | 막는 센서도 쓰되, 우회할 수 있으므로 최종 강제는 CI가 맡음 |
| 3장 | 안정 버전 하나를 고정 | v2.12.0과 커밋 해시를 명시 |
| 5장 2단계 | 새 서브에이전트가 확정·오탐으로 분류 | 심각도가 높은 항목을 오탐으로 닫으려면 사람 승인 필요 |
| 8장 | 비용 지표 | 토큰 수와 실행 시간 (구독이라 건별 청구 금액이 없음) |
| 8장 | 유지보수 준비도 실험 | 가상 이력을 쓰는 시연으로 한정 (`project-survey.md` 8장) |

## 6. 3단계에서 확인할 것

모두 확인했고 답은 [trial-results.md](trial-results.md)에 있다. `classic`의 시간과 사용량만 재지 않았다.

1. **실험의 자동 실행.** 초기화를 뺀 모든 단계에 사람의 승인이 필요하다. `bugfix` 범위만 써도 한 번에 6번이고, B와 C를 합해 42회 실행하면 252번이다. 사람 확인을 끄는 설정을 B와 C에 똑같이 적용할 수 있는지, 그래도 비교가 공정한지 확인한다.
2. **시간과 사용량.** 작은 예제를 `bugfix`와 `classic`으로 실행해 구독 한도 안에서 실험할 수 있는지 잰다.
3. **플러그인의 막는 센서.** 우리 플러그인이 넣은 센서가 실제로 승인을 막는지 확인한다.
4. **`attest`의 적용 범위.** 작업 단위가 없는 흐름에서 어떤 결과가 나오는지 확인한다.
5. **설치 방식.** 전역 `aidlc` 명령을 설치하는 방법과 프로젝트에 파일을 복사하는 방법이 있다. 복사 방식은 전역 설정을 바꾸지 않지만 Bun이 필요하다. 이 PC(arm64 Linux)용 실행 파일도 배포된다. 어느 쪽이든 설치 전에 승인을 받는다.
6. **`claude` 명령.** 이 PC의 터미널에서 찾을 수 없으므로 먼저 해결해야 한다.

## 7. 확인하지 못한 것

- AI-DLC와 test-pro를 뺀 세 저장소의 실제 동작, 그리고 네 저장소의 자체 테스트 통과 여부
- AI-DLC의 전체 코드. 문서, 단계 정의, test-pro, 관련 도구의 해당 부분만 읽었다.
- "찾지 못했다"고 쓴 기능은 문서와 코드 검색 결과이며, 없다고 증명한 것은 아니다.

[scopes]: https://github.com/awslabs/aidlc-workflows/blob/a278ff752ef08068e491adaebd191767e4e203d9/docs/guide/05-scopes-and-depth.md
[stages]: https://github.com/awslabs/aidlc-workflows/blob/a278ff752ef08068e491adaebd191767e4e203d9/docs/guide/04-phases-and-stages.md
[audit]: https://github.com/awslabs/aidlc-workflows/blob/a278ff752ef08068e491adaebd191767e4e203d9/docs/guide/10-state-and-audit.md
[testpro]: https://github.com/awslabs/aidlc-workflows/blob/a278ff752ef08068e491adaebd191767e4e203d9/plugins/test-pro/README.md
[tp-bt]: https://github.com/awslabs/aidlc-workflows/blob/a278ff752ef08068e491adaebd191767e4e203d9/plugins/test-pro/contributions/construction/build-and-test.md
[tp-sensor]: https://github.com/awslabs/aidlc-workflows/blob/a278ff752ef08068e491adaebd191767e4e203d9/plugins/test-pro/tools/aidlc-sensor-requirement-coverage.ts
[sensors]: https://github.com/awslabs/aidlc-workflows/blob/a278ff752ef08068e491adaebd191767e4e203d9/docs/harness-engineering/06-sensors.md
[attest]: https://github.com/awslabs/aidlc-workflows/blob/a278ff752ef08068e491adaebd191767e4e203d9/docs/reference/20-commit-provenance.md
[codegen]: https://github.com/awslabs/aidlc-workflows/blob/a278ff752ef08068e491adaebd191767e4e203d9/core/aidlc-common/stages/construction/code-generation.md
[bt]: https://github.com/awslabs/aidlc-workflows/blob/a278ff752ef08068e491adaebd191767e4e203d9/core/aidlc-common/stages/construction/build-and-test.md
[secpatch]: https://github.com/awslabs/aidlc-workflows/blob/a278ff752ef08068e491adaebd191767e4e203d9/core/scopes/aidlc-security-patch.md
[team]: https://github.com/awslabs/aidlc-workflows/blob/a278ff752ef08068e491adaebd191767e4e203d9/docs/guide/workshop-mode.md
[session]: https://github.com/awslabs/aidlc-workflows/blob/a278ff752ef08068e491adaebd191767e4e203d9/docs/guide/11-session-management.md
[g-report]: https://github.com/minw0607/agentic_sdlc_gates/blob/2da08e49463f38f02f0bf3ad959aaffa3f7b67c1/gates/report.py
[g-flow]: https://github.com/minw0607/agentic_sdlc_gates/blob/2da08e49463f38f02f0bf3ad959aaffa3f7b67c1/.github/workflows/factory-gates.yml
[g-reuse]: https://github.com/minw0607/agentic_sdlc_gates/blob/2da08e49463f38f02f0bf3ad959aaffa3f7b67c1/docs/reusable-workflow.md
[a-verify]: https://github.com/LordPotter7/AISdlc/blob/1d781345ac144b98eda78d4c116e13051c631f75/docs/verification.md
[t-hooks]: https://github.com/trackmind-ai/sdlc-atlas/blob/f0345c7aa6a842542f6a70d1592838c3a306d3e0/plugins/sdlc-atlas/hooks/hooks.json
[t-gates]: https://github.com/trackmind-ai/sdlc-atlas/blob/f0345c7aa6a842542f6a70d1592838c3a306d3e0/plugins/sdlc-atlas/platform/scripts/run-gates.sh
