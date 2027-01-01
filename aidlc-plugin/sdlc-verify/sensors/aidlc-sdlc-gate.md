---
id: sdlc-gate
kind: deterministic
command: bun {{HARNESS_DIR}}/tools/aidlc-sensor-sdlc-gate.ts
default_severity: blocking
description: Runs sdlc-gate on the working tree and fails when a merge criterion is not met
category: quality-gate
fire_on: gate
matches: "**/build-and-test/build-and-test-summary.md"
input_schema:
  output_path: string
  stage_slug: string
output_schema:
  pass: boolean
  findings: string[]
  findings_count: number
  report: string
timeout_seconds: 900
---

# sdlc-gate

지금 작업 폴더의 내용을 `sdlc-gate check`로 검사한다. 기준을 어긴 항목이 있거나, 등록하지 않은 기능 요구사항이 있으면 승인 단계를 막는다. 게이트를 실행할 수 없어도 막는다.

`SDLC_GATE_HOME`(하네스의 `gate` 폴더)과 `SDLC_GATE_TOOLS`(점검 도구 폴더)가 필요하다. `aidlc-plugin/install.sh`가 설정한다.
