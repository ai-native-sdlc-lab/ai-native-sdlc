---
target: build-and-test
plugin: sdlc-verify
adds:
  sensors:
    - sdlc-gate
fragments:
  - anchor: after-step:9
    order: 200
  - anchor: in:Sensors
    order: 200
---

## fragment: after-step:9

### Step 9c (sdlc-verify): 요구사항과 테스트를 잇기

1. 이번 작업이 등록한 요구사항마다 그것을 확인하는 테스트를 `.sdlc/trace.toml`의 `[links]`에 적는다. 이름은 이미 있는 항목의 형식(`묶음::클래스::이름`, 매개변수 제외)을 따른다. 실제로 있는 테스트만 적고, 테스트가 있는 요구사항은 `.sdlc/requirements.toml`에서 `status = "planned"`를 지운다.
2. 이미 있던 테스트를 지웠다면 작업 기록에 `[[removed_tests]]`로 `test`와 `reason`을 적는다.

### Step 9d (sdlc-verify): 고친 결함을 재점검하고 기억시키기

작업 기록의 `kind`가 `bug`나 `vulnerability`일 때만 한다.

1. **재점검.** 이 수정을 모르는 새 서브에이전트에게 맡긴다. 저장소 경로, 결함의 유형과 위치만 주고 **어떻게 고쳤는지와 지금까지의 결론은 주지 않는다.** 코드를 고치지 말고 임시 폴더에서 재현하게 하며, 아래를 답하게 한다.
   - 같은 결함이 아직 있는가
   - 입력, 호출 순서, 역할을 바꿔 우회할 수 있는가
   - 같은 유형의 문제가 다른 곳에도 있는가
   - 수정 때문에 새로 생긴 문제가 있는가

   남은 문제가 있으면 코드 생성으로 돌아가 고친다. 다른 곳의 같은 문제는 함께 고칠지 사람에게 묻는다.
2. **회귀 테스트.** 결함 기록의 `regression_tests`에 재현 테스트를 적는다. 이름의 형식은 `trace.toml`과 같다.
3. **재발 방지 규칙.** 취약점이면 `.sdlc/rules/<결함 ID 소문자>.yaml`에 Semgrep 규칙을 하나 만들고 결함 기록의 `rule`에 파일 이름을 적는다.
   - 이번에 틀린 함수 이름이 아니라 **틀린 방식**을 찾게 쓴다. 다른 함수에 같은 실수를 해도 걸려야 한다.
   - 수정 전 코드에서는 걸리고, 수정한 코드에서는 한 곳도 걸리지 않아야 한다. 수정 전 코드는 `git show origin/HEAD:<파일>`로 임시 폴더에 꺼내 확인한다. 도구는 `$SDLC_GATE_TOOLS/bin/semgrep scan --metrics=off --config <규칙> <폴더>`다.
   - 같은 실수를 한 다른 함수를 임시 폴더에 하나 만들어 그것도 걸리는지 확인한다. 저장소 밖의 파일은 편집 도구로 쓰지 못할 수 있으니 셸로 만든다.
4. **결함 기록.** `status`를 `closed`로 바꾼다. `severity`와 `kind`는 바꾸지 않는다. 재점검 결과와 규칙을 시험한 결과는 `test-results.md`에 적는다.

### Step 9e (sdlc-verify): 게이트를 미리 돌리기

1. 게이트를 돌린다. 지금 작업 폴더의 내용을 검사하며, 커밋이나 브랜치는 바꾸지 않는다.

   ```sh
   bun {{HARNESS_DIR}}/tools/aidlc-sensor-sdlc-gate.ts --output-path <record>/construction/build-and-test/build-and-test-summary.md
   ```

2. `findings`가 있으면 원인을 고치고 다시 돌린다. 테스트를 지우거나 약하게 만들거나, `.sdlc/policy.toml`을 바꾸거나, 예외를 만들어서 통과시키지 않는다. 기준을 지킬 수 없으면 사람에게 이유를 설명하고 묻는다.
3. 출력의 `report`가 가리키는 보고서에서 `승인이 필요한 것`을 모두 `test-results.md`에 옮기고, 승인을 요청할 때 그대로 보여 준다.

## fragment: in:Sensors

`sdlc-gate`(sdlc-verify)는 승인 단계를 열기 직전에 게이트를 다시 실행한다. **이 단계에서 쓴 문서는 읽지 않고** 테스트와 점검을 직접 돌린 결과로 판단하므로, 문서를 고쳐서는 통과할 수 없다. 최종 판정은 PR의 CI가 다시 한다.
