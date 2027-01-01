# sdlc-gate

PR 하나를 검사하고 병합할 수 있는지 판정한다. 기준은 [설계 문서](../docs/design.md) 5장에 있다. 실행할 때 필요한 Python 패키지는 없다.

## 설치

Python 3.13 이상, [uv](https://docs.astral.sh/uv/), Git이 필요하다. 점검 도구는 정한 버전을 내려받아 해시를 확인하고 한 폴더에만 둔다.

```sh
tools/install.sh ../.tools      # Gitleaks, OSV-Scanner, Semgrep과 규칙 (리눅스)
uv sync
```

## 사용

검사할 프로젝트의 기본 브랜치에 `.sdlc/policy.toml`이 있어야 한다. 예는 [webhook-relay](../samples/webhook-relay/.sdlc/policy.toml)를 본다. 커밋한 내용만 검사한다.

```sh
uv run sdlc-gate check --repo <프로젝트> --base main --evidence <증거 폴더> --tools ../.tools
```

| 명령 | 하는 일 | PR의 코드 실행 |
|---|---|---|
| `test` | 테스트를 돌려 증거를 남긴다 | 예 |
| `scan` | 점검 도구를 돌려 증거를 남긴다 | 아니요 |
| `judge` | 증거를 읽어 판정한다 | 아니요 |
| `check` | 위의 셋을 차례로 한다. 개발자 PC에서만 쓴다 | 예 |
| `findings` | 점검 도구가 지금 코드에서 찾은 것을 모두 JSON으로 보여 준다. `/sdlc:scan`이 쓴다 | 아니요 |

병합을 막는 곳(CI)에서는 `test`와 나머지 둘을 **다른 작업으로 나눈다**. 한곳에서 돌리면 PR의 코드가 뒤에 하는 점검의 결과를 고칠 수 있다.

종료 코드는 통과 0, 막힘 1, 실행할 수 없음 2다. 판정은 증거 폴더의 `judgement.json`에도 남는다.

정책은 바뀔 수 있는 모든 파일을 분류한다. 어디에도 속하지 않는 파일이 바뀌면 "평가 못 함"으로 막는다.

| 항목 | 넣을 것 |
|---|---|
| `sources`, `tests` | 테스트 묶음마다의 코드와 테스트 |
| `coverage_exclude` | 커버리지를 재지 않을 코드와 이유 |
| `settings_paths` | 테스트와 빌드 설정, 잠금 파일 |
| `other_paths` | 문서처럼 코드도 설정도 아닌 파일 |

`scan`은 의존성의 이름과 버전을 OSV.dev로 보낸다. 코드는 보내지 않는다.

## GitHub에 적용하기

병합을 막으려면 조직의 공개 저장소가 필요하다. 조직 소유자로 로그인한 `gh`로 아래를 차례로 실행한다.

```sh
uv run python tools/github_app.py create <조직> work     # 작업용 App: AI의 커밋과 PR
uv run python tools/github_app.py create <조직> judge    # 판정용 App: quality-gate 결과만
uv run python tools/github_repo.py <조직>/<저장소> --project <저장소 폴더>    # 팀, 환경, 병합 규칙
uv run python tools/github_app.py share <조직>/<저장소>  # 판정용 열쇠를 저장소로 옮기고 PC에서 지운다
```

그리고 저장소에 짧은 워크플로 두 개를 둔다. 예는 `webhook-relay`의 `.github/workflows/`를 본다. 하네스의 `main`을 부르므로 게이트를 고치면 모든 저장소에 바로 적용된다. 그래서 하네스에도 규칙을 만든다(`github_repo.py <조직>/<하네스> --check gate`). **태그 보호를 끄면 안 된다.** `main`이라는 태그를 만들면 `@main`이 브랜치 대신 그 태그를 가리킨다.

- `gate-test`: `pull_request`에서 하네스의 `gate-test.yml`을 부른다. **작업은 이것 하나만 둔다.** 다른 작업이 있으면 증거를 믿지 않는다.
- `gate-judge`: `gate-test`가 끝나면 `workflow_run`으로 하네스의 `gate-judge.yml`을 부른다.

정책의 민감 경로나 설정 경로를 바꾸면 `github_repo.py`를 다시 실행한다. 승인할 팀을 정하는 GitHub 규칙은 저장소 설정에 있어서 저절로 바뀌지 않는다.

## 개발

```sh
uv run ruff check . && uv run mypy && uv run pytest
uv run python scenarios/run.py --tools ../.tools    # 샘플로 하는 전체 시험. npm, Docker, 네트워크 필요
```
