---
target: code-generation
plugin: sdlc-verify
fragments:
  - anchor: after-step:2
    order: 200
---

## fragment: after-step:2

### Step 2a (sdlc-verify): 결함을 고치는 계획

작업 기록의 `kind`가 `bug`나 `vulnerability`면 계획을 아래 순서로 세운다.

1. **재현 테스트를 먼저 쓴다.** 고치기 전 코드에서 돌려 **결함 때문에** 실패하는 것을 확인하고, 그 메시지를 `code-summary.md`에 남긴다. 게이트가 이 테스트를 수정 전 코드에 다시 돌리므로, 원래 있던 함수나 API만 부르고 새로 만들 함수는 부르지 않는다.
2. **원인을 고치는 가장 작은 수정**을 한다. 이미 있는 확인 함수가 있으면 그것을 쓴다. 검사를 끄거나, 경고만 숨기거나, 테스트를 약하게 만드는 것은 수정이 아니다.
3. 재현 테스트와 기존 테스트를 모두 돌린다. 실패하면 결함 기록의 `patch_attempts`를 1 올린다. **두 번 실패하면 멈추고** 시도한 것과 막힌 이유를 사람에게 설명한다.
