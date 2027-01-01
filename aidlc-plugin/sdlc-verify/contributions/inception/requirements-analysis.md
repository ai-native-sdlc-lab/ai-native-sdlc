---
target: requirements-analysis
plugin: sdlc-verify
fragments:
  - anchor: after-step:10
    order: 100
---

## fragment: after-step:10

### Step 10a (sdlc-verify): `.sdlc/`에 작업과 요구사항 등록

품질 게이트는 `.sdlc/`의 기록만 읽는다. 값은 영어로, 제목은 대화에 쓰는 언어로 적는다.

1. **작업 기록.** `.sdlc/work/`에 이 작업의 파일이 없으면 다음 번호로 하나 만든다. 한 작업에 하나만 둔다.

   ```toml
   id = "WORK-0002"
   title = "무엇을 하는 작업인지 한 줄"
   kind = "feature"        # feature, bug, vulnerability, refactor, chore
   mode = "manual"         # AI-DLC로 진행하는 작업은 항상 manual
   requirements = ["REQ-009"]
   ```

2. **요구사항.** 기능 작업이면 `requirements.md`의 최상위 기능 요구사항(`FR1`, `FR2` 등)마다 `.sdlc/requirements.toml`에 하나씩 더한다. `FR1.1` 같은 하위 항목과 `NFR`은 등록하지 않는다. `source`는 저장소 기준 경로에 `#`과 ID를 붙여 적는다. 게이트 센서가 빠진 것이 없는지 이 값으로 확인한다. 아직 테스트가 없으므로 `status`는 `planned`로 둔다.

   ```toml
   [[requirements]]
   id = "REQ-009"
   title = "요구사항 한 줄"
   source = "aidlc/spaces/default/intents/<작업 폴더>/inception/requirements-analysis/requirements.md#FR1"
   status = "planned"
   ```

3. **바뀌는 요구사항.** 새 기능 때문에 이미 등록된 요구사항의 뜻이 바뀌면 그 항목의 `revision`을 올린다. 요구사항 승인을 요청할 때 어떤 항목이 왜 바뀌는지 함께 말한다.

4. **결함.** 버그나 취약점을 고치는 작업은 `kind`를 `bug`나 `vulnerability`로 하고, `requirements` 대신 `defects = ["VULN-0001"]`처럼 결함 ID를 적는다. 새 요구사항은 등록하지 않는다.
   - 기록은 `.sdlc/defects/`에 있다. 점검에서 남긴 근거와 재현 방법이 `$(git rev-parse --git-dir)/sdlc-scan/`에 있으면 함께 읽는다. 기록이 없으면 사람에게 `/sdlc:scan`을 먼저 돌릴지 묻는다.
   - 커밋에는 **이 작업이 고치는 결함의 기록만** 넣는다. 다른 결함의 기록이 작업 폴더에 있으면 그대로 두고, 저장소에 올리지 않는다. 고치지 않은 취약점을 먼저 공개하는 셈이 되기 때문이다.
   - `requirements.md`에는 무엇이 막혀야 하는지와 무엇이 그대로여야 하는지를 적는다. 점검한 쪽의 설명을 그대로 믿지 말고 코드에서 다시 확인한다.
