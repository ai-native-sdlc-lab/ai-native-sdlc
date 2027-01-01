# sdlc-verify

[AI-DLC](https://github.com/awslabs/aidlc-workflows)로 진행하는 개발(수동 모드)을 품질 게이트에 잇는 플러그인이다. AI-DLC의 파일은 고치지 않고 공식 플러그인 방식으로 더한다.

| AI-DLC 단계 | 더하는 것 |
|---|---|
| 요구사항 분석 | 작업 기록과 요구사항을 `.sdlc/`에 등록하게 한다 |
| 코드 생성 | 결함을 고칠 때는 재현 테스트를 먼저 쓰고, 두 번 실패하면 멈추게 한다 |
| 빌드와 테스트 | 결함을 고쳤으면 수정을 모르는 새 에이전트가 재점검하고, 회귀 테스트와 재발 방지 규칙을 남긴다. 요구사항과 테스트를 잇게 하고, 승인을 요청하기 직전에 `sdlc-gate`를 돌려 기준을 어기면 막는다 |

막는 센서는 **에이전트가 쓴 결과 문서를 읽지 않는다.** 지금 작업 폴더의 내용으로 테스트와 점검을 다시 실행한다. AI-DLC가 정한 기능 요구사항 중 등록하지 않은 것이 있어도 막는다.

단계마다 사람이 승인했는지, AI에 맡겼는지는 `sdlc-verify-checkpoints.ts`가 AI-DLC의 승인 기록에서 읽어 작업 기록에 옮긴다. 게이트는 그 내용을 PR의 판정에 보여 준다.

센서는 문제를 일찍 알리는 용도다. 개발자 PC에서 돌기 때문에 우회할 수 있다고 가정한다. 병합은 PR의 CI가 막는다.

## 설치

프로젝트의 `.gitignore`에 `.claude/`를 넣고 실행한다. 리눅스에서 시험했다.

```sh
aidlc-plugin/install.sh <프로젝트 폴더>
```

- AI-DLC 2.12.0, test-pro 0.1.1, Bun 1.5.0, 점검 도구를 하네스의 `.tools/`에 내려받아 해시를 확인한다. 시스템과 홈 폴더에는 설치하지 않는다.
- 이 PC에만 필요한 설정은 프로젝트의 `.claude/settings.local.json`에 쓴다. 에이전트의 `git push`와 `gh`를 막는 설정도 들어 있다.
- 저장소에는 AI-DLC의 기록(`aidlc/`)만 넣는다. 질문에 답한 내용이 그대로 남으므로, 공개 저장소라면 개인정보를 적지 않는다. 게이트가 이 파일들을 알아보도록 정책의 `other_paths`에 먼저 더한다. 예는 [asset-desk의 정책](../samples/asset-desk/.sdlc/policy.toml)을 본다.

## 사용

프로젝트 폴더에서 Claude Code를 연다.

| 할 일 | 입력 |
|---|---|
| 기능 만들기 | `/aidlc classic <만들 것>` |
| [점검](../claude-plugin/)에서 찾은 취약점 고치기 | `/aidlc security-patch VULN-0001을 고쳐 주세요.` |

## 개발

```sh
cd sdlc-verify && ../../.tools/bun/bun test
```

이 시험은 아직 CI에 넣지 않았다.

## 직접 만든 것과 가져온 것

`sdlc-verify/`와 `install.sh`는 직접 만들었다. AI-DLC와 test-pro는 AWS가 MIT-0으로 공개한 것을 그대로 내려받아 쓰며 이 저장소에 넣지 않는다.
