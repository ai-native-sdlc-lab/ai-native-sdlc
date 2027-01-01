# ai-native-sdlc

AI가 코드를 쓰는 개발 과정에서, AI가 무엇을 보고하든 **실행 증거와 사람의 승인으로만 병합되게** 하는 하네스다. 만드는 중이다.

```text
개발자 PC   AI와 개발자가 작업하고 PR을 올린다
    ▼
GitHub ①   PR의 코드로 테스트를 실행하고 증거를 남긴다. 권한과 비밀값이 없다
    ▼
GitHub ②   증거를 읽고 직접 점검해 판정한다. PR의 코드는 실행하지 않는다
    ▼
GitHub ③   역할별로 사람이 승인하고, 사람이 병합한다
```

## 볼 곳

| 위치 | 내용 |
|---|---|
| [docs/design.md](docs/design.md) | 설계: 게이트 기준, 권한, 만들지 않을 것, 남는 위험 |
| [docs/gate-results.md](docs/gate-results.md) | 판정 도구의 시험 결과와 한계 |
| [docs/github-results.md](docs/github-results.md) | 실제 GitHub에서 우회를 시도한 결과 |
| [docs/manual-mode-results.md](docs/manual-mode-results.md) | 기능 하나를 AI-DLC로 만들며 잰 시간과 토큰, 게이트가 막은 것 |
| [gate/](gate/) | 판정 도구 `sdlc-gate`. 표준 라이브러리만 쓰는 Python |
| [aidlc-plugin/](aidlc-plugin/) | AI-DLC로 진행하는 개발을 게이트에 잇는 플러그인 |
| [claude-plugin/](claude-plugin/) | 취약점을 찾고 확인해 기록하는 Claude Code 플러그인 |
| [.github/workflows/](.github/workflows/) | 여러 저장소가 불러 쓰는 테스트, 판정 워크플로 |
| [samples/](samples/) | 게이트를 적용한 샘플 프로젝트 |

샘플 두 개는 다른 저장소에 있다. `git clone --recurse-submodules`로 함께 받는다.

조사와 시험의 기록은 [사전 조사](docs/project-survey.md), [도구 분석](docs/tool-analysis.md), [AI-DLC 시험](docs/trial-results.md)에 있다.

## 읽을 때 알아 둘 것

- 샘플 프로젝트는 이 하네스를 시험하려고 AI로 만든 것이다. 실제 서비스가 아니다.
- 한 사람이 개발자, 품질관리자, 관리자를 모두 맡는다. 팀별 승인 기록은 **모의 역할**이다.
- 문서에 나오는 '지시서'(`HARNESS_KICKOFF.md`)는 작업을 시작할 때 쓴 내부 문서라 이 저장소에 없다.
