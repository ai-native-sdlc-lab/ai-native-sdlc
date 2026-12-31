import { afterEach, beforeEach, expect, test } from "bun:test";
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { check, snapshot, unregistered } from "../tools/aidlc-sensor-sdlc-gate.ts";

const RECORD = "aidlc/spaces/default/intents/extend";
const ANALYSIS = `${RECORD}/inception/requirements-analysis`;
const SUMMARY = `${RECORD}/construction/build-and-test/build-and-test-summary.md`;
const environment = { ...process.env };
let folder: string;
let repo: string;

function git(...args: string[]): string {
  const done = Bun.spawnSync(["git", "-c", "user.name=t", "-c", "user.email=t@localhost", ...args], { cwd: repo });
  if (!done.success) throw new Error(done.stderr.toString());
  return done.stdout.toString().trim();
}

function write(path: string, content: string): void {
  mkdirSync(dirname(join(repo, path)), { recursive: true });
  writeFileSync(join(repo, path), content);
}

/** uv 대신 실행되어 정해진 판정을 남긴다. 받은 인자는 calls에 적는다. */
function fakeGate(code: number, judgement?: object): void {
  const bin = join(folder, "bin");
  mkdirSync(bin, { recursive: true });
  const save = judgement ? `cat > "$out/judgement.json" <<'JSON'\n${JSON.stringify(judgement)}\nJSON` : "";
  const script = `#!/bin/sh\necho "$@" > "${folder}/calls"\nfor out; do :; done\n${save}\necho 보고서\nexit ${code}\n`;
  writeFileSync(join(bin, "uv"), script);
  chmodSync(join(bin, "uv"), 0o755);
  process.env.PATH = `${bin}:${environment.PATH}`;
  process.env.SDLC_GATE_HOME = "/gate";
}

const PASSED = { passed: true, results: [{ gate: "G2", title: "테스트", status: "pass", problems: [] }] };

beforeEach(() => {
  folder = mkdtempSync(join(tmpdir(), "sensor-test-"));
  repo = join(folder, "repo");
  mkdirSync(repo);
  git("init", "--quiet", "--initial-branch=main");
  write("app.py", "one\n");
  write(".gitignore", "ignored/\n");
  write(".sdlc/requirements.toml", '[[requirements]]\nid = "REQ-001"\nsource = "README.md"\n');
  git("add", "--all");
  git("commit", "--quiet", "-m", "처음");
  git("update-ref", "refs/remotes/origin/main", "HEAD");
  git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main");
  write(SUMMARY, "# 요약\n");
});

afterEach(() => {
  process.env = { ...environment };
  rmSync(folder, { recursive: true, force: true });
});

function startFeature(kind = "feature"): void {
  write(".sdlc/work/WORK-0002.toml", `id = "WORK-0002"\nkind = "${kind}"\n`);
  const ids = [
    { id: "FR1", kind: "functional" },
    { id: "FR1.1", kind: "functional", of: "FR1" },
    { id: "FR2", kind: "functional" },
    { id: "NFR1", kind: "non-functional" },
  ];
  write(`${ANALYSIS}/traceability.json`, JSON.stringify({ stage: "requirements-analysis", ids }));
}

function register(...ids: string[]): void {
  const entries = ids.map((id) => `[[requirements]]\nid = "REQ-${id}"\nsource = "${ANALYSIS}/requirements.md#${id}"\n`);
  write(".sdlc/requirements.toml", entries.join("\n"));
}

test("커밋하지 않은 변경, 새 파일, 지운 파일을 담고 저장소는 바꾸지 않는다", () => {
  write("app.py", "two\n");
  write("new.py", "new\n");
  write("ignored/secret", "x\n");
  rmSync(join(repo, ".sdlc/requirements.toml"));
  git("add", "new.py");
  const before = [git("status", "--porcelain"), git("rev-parse", "HEAD"), git("for-each-ref")];

  const commit = snapshot(repo);

  expect(git("show", `${commit}:app.py`)).toBe("two");
  const files = git("ls-tree", "-r", "--name-only", commit).split("\n");
  expect(files).toContain("new.py");
  expect(files).not.toContain("ignored/secret");
  expect(files).not.toContain(".sdlc/requirements.toml");
  expect(git("rev-parse", `${commit}^`)).toBe(before[1]);
  expect([git("status", "--porcelain"), git("rev-parse", "HEAD"), git("for-each-ref")]).toEqual(before);
});

test("바뀐 것이 없으면 지금 커밋을 그대로 쓴다", () => {
  rmSync(join(repo, "aidlc"), { recursive: true });
  expect(snapshot(repo)).toBe(git("rev-parse", "HEAD"));
});

test("등록하지 않은 최상위 기능 요구사항만 찾는다", () => {
  startFeature();
  register("FR1");
  const found = unregistered(repo, join(repo, RECORD), "origin/main", snapshot(repo));
  expect(found).toHaveLength(1);
  expect(found[0]).toContain("FR2");
});

test("결함을 고치는 작업에는 새 요구사항을 요구하지 않는다", () => {
  startFeature("bug");
  expect(unregistered(repo, join(repo, RECORD), "origin/main", snapshot(repo))).toEqual([]);
});

test("판정이 통과이고 요구사항을 모두 등록했으면 통과한다", () => {
  startFeature();
  register("FR1", "FR2");
  fakeGate(0, PASSED);
  const result = check(join(repo, SUMMARY));
  expect(result).toMatchObject({ pass: true, findings: [], findings_count: 0 });
  expect(readFileSync(result.report, "utf-8")).toBe("보고서\n");
  expect(readFileSync(join(folder, "calls"), "utf-8")).toContain(`--base ${git("rev-parse", "HEAD")}`);
  expect(git("status", "--porcelain", "-uall")).not.toContain("sdlc-gate");
});

test("판정이 통과여도 등록하지 않은 요구사항이 있으면 막는다", () => {
  startFeature();
  fakeGate(0, PASSED);
  expect(check(join(repo, SUMMARY))).toMatchObject({ pass: false, findings_count: 2 });
});

test("막힌 판정의 이유를 보여 준다", () => {
  const problems = [{ message: "바뀐 줄의 40%만 실행했습니다" }];
  fakeGate(1, { passed: false, results: [{ gate: "G4", title: "커버리지", status: "fail", problems }] });
  const result = check(join(repo, SUMMARY));
  expect(result.pass).toBe(false);
  expect(result.findings).toEqual(["G4 커버리지: 바뀐 줄의 40%만 실행했습니다"]);
});

test("게이트를 실행하지 못하면 예전 결과를 쓰지 않고 실패한다", () => {
  fakeGate(0, PASSED);
  const { report } = check(join(repo, SUMMARY));
  fakeGate(2);
  expect(() => check(join(repo, SUMMARY))).toThrow("종료 코드 2");
  expect(existsSync(join(dirname(report), "judgement.json"))).toBe(false);
  delete process.env.SDLC_GATE_HOME;
  expect(() => check(join(repo, SUMMARY))).toThrow("SDLC_GATE_HOME");
});
