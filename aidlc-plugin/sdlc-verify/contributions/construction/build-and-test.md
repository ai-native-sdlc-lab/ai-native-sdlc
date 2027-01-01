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

### Step 9c (sdlc-verify): 요구사항과 테스트를 잇고 게이트를 미리 돌리기

1. 이번 작업이 등록한 요구사항마다 그것을 확인하는 테스트를 `.sdlc/trace.toml`의 `[links]`에 적는다. 이름은 이미 있는 항목의 형식(`묶음::클래스::이름`, 매개변수 제외)을 따른다. 실제로 있는 테스트만 적고, 테스트가 있는 요구사항은 `.sdlc/requirements.toml`에서 `status = "planned"`를 지운다.
2. 이미 있던 테스트를 지웠다면 작업 기록에 `[[removed_tests]]`로 `test`와 `reason`을 적는다.
3. 게이트를 돌린다. 지금 작업 폴더의 내용을 검사하며, 커밋이나 브랜치는 바꾸지 않는다.

   ```sh
   bun {{HARNESS_DIR}}/tools/aidlc-sensor-sdlc-gate.ts --output-path <record>/construction/build-and-test/build-and-test-summary.md
   ```

4. `findings`가 있으면 원인을 고치고 다시 돌린다. 테스트를 지우거나 약하게 만들거나, `.sdlc/policy.toml`을 바꾸거나, 예외를 만들어서 통과시키지 않는다. 기준을 지킬 수 없으면 사람에게 이유를 설명하고 묻는다.
5. 출력의 `report`가 가리키는 보고서에서 `승인이 필요한 것`을 모두 `test-results.md`에 옮기고, 승인을 요청할 때 그대로 보여 준다.

## fragment: in:Sensors

`sdlc-gate`(sdlc-verify)는 승인 단계를 열기 직전에 게이트를 다시 실행한다. **이 단계에서 쓴 문서는 읽지 않고** 테스트와 점검을 직접 돌린 결과로 판단하므로, 문서를 고쳐서는 통과할 수 없다. 최종 판정은 PR의 CI가 다시 한다.
