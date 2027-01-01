// sdlc-gate 센서. 지금 작업 폴더의 내용을 sdlc-gate로 검사하고 결과를 JSON 한 줄로 낸다.
// 에이전트가 쓴 결과 문서는 읽지 않는다. 실행할 수 없으면 0이 아닌 코드로 끝나고, 승인 단계는 막힌다.
import { spawnSync } from "node:child_process";
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, relative, resolve } from "node:path";
import { update } from "./sdlc-verify-checkpoints.ts";

interface Problem {
  message: string;
}

interface Judgement {
  passed: boolean;
  results: { gate: string; title: string; status: string; problems: Problem[] }[];
}

interface Requirement {
  source?: string;
}

function run(command: string[], cwd: string, env: Record<string, string> = {}, allowed = [0]): string {
  const [program, ...args] = command;
  const result = spawnSync(program, args, {
    cwd,
    env: { ...process.env, ...env },
    encoding: "utf-8",
    maxBuffer: 64 * 1024 * 1024,
  });
  if (result.error) throw result.error;
  if (!allowed.includes(result.status ?? -1)) {
    throw new Error(`${command.slice(0, 4).join(" ")} (종료 코드 ${result.status}): ${result.stderr.trim()}`);
  }
  return result.stdout;
}

const git = (root: string, args: string[], env?: Record<string, string>) => run(["git", ...args], root, env).trim();

/** 커밋하지 않은 변경까지 담은 커밋을 만든다. 브랜치, 인덱스, 작업 폴더는 그대로 둔다. */
export function snapshot(root: string): string {
  const folder = mkdtempSync(join(tmpdir(), "sdlc-gate-"));
  try {
    const index = { GIT_INDEX_FILE: join(folder, "index") };
    const current = resolve(root, git(root, ["rev-parse", "--git-path", "index"]));
    if (existsSync(current)) copyFileSync(current, index.GIT_INDEX_FILE);
    git(root, ["add", "--all"], index);
    const tree = git(root, ["write-tree"], index);
    if (tree === git(root, ["rev-parse", "HEAD^{tree}"])) return git(root, ["rev-parse", "HEAD"]);
    const name = { GIT_AUTHOR_NAME: "sdlc-gate", GIT_COMMITTER_NAME: "sdlc-gate" };
    const mail = { GIT_AUTHOR_EMAIL: "sdlc-gate@localhost", GIT_COMMITTER_EMAIL: "sdlc-gate@localhost" };
    return git(root, ["commit-tree", tree, "-p", "HEAD", "-m", "sdlc-gate: 검사할 내용"], { ...name, ...mail });
  } finally {
    rmSync(folder, { recursive: true, force: true });
  }
}

/** 기능 작업인데 .sdlc/requirements.toml에 등록하지 않은 최상위 기능 요구사항(FR). */
export function unregistered(root: string, record: string, base: string, commit: string): string[] {
  const list = join(record, "inception/requirements-analysis/traceability.json");
  if (!existsSync(list)) return [];
  const works = git(root, ["diff", "--name-only", "--diff-filter=d", base, commit, "--", ".sdlc/work"]);
  const kinds = works.split("\n").filter(Boolean).map((path) => toml(root, path).kind);
  if (!kinds.includes("feature")) return [];

  const ids: { id: string; kind: string; of?: string }[] = JSON.parse(readFileSync(list, "utf-8")).ids;
  const requirements = (toml(root, ".sdlc/requirements.toml").requirements ?? []) as Requirement[];
  const document = relative(root, join(record, "inception/requirements-analysis/requirements.md"));
  const sources = new Set(requirements.map((requirement) => requirement.source));
  return ids
    .filter((item) => item.kind === "functional" && !item.of && !sources.has(`${document}#${item.id}`))
    .map((item) => `등록하지 않은 요구사항: ${item.id}. .sdlc/requirements.toml에 source = "${document}#${item.id}"로 더하세요`);
}

const toml = (root: string, path: string) =>
  Bun.TOML.parse(readFileSync(join(root, path), "utf-8")) as Record<string, unknown>;

export function problems(judgement: Judgement): string[] {
  return judgement.results.flatMap((result) =>
    result.problems.map((problem) => `${result.gate} ${result.title}: ${problem.message}`),
  );
}

export function check(output: string): { pass: boolean; findings: string[]; findings_count: number; report: string } {
  const home = process.env.SDLC_GATE_HOME;
  if (!home) throw new Error("SDLC_GATE_HOME이 없습니다. aidlc-plugin/install.sh를 다시 실행하세요");
  const root = git(dirname(resolve(output)), ["rev-parse", "--show-toplevel"]);
  const record = resolve(dirname(output), "../..");
  const base = git(root, ["rev-parse", "refs/remotes/origin/HEAD"]);
  update(root, record, base);
  const commit = snapshot(root);

  // 저장소에 들어가지 않는 곳에 둔다.
  const evidence = join(git(root, ["rev-parse", "--absolute-git-dir"]), "sdlc-gate");
  rmSync(evidence, { recursive: true, force: true });
  mkdirSync(evidence, { recursive: true });
  const gate = ["uv", "run", "--quiet", "--project", home, "--locked", "--no-dev", "sdlc-gate", "check"];
  const target = ["--repo", root, "--base", base, "--head", commit, "--evidence", evidence];
  const report = join(evidence, "report.md");
  writeFileSync(report, run([...gate, ...target], root, {}, [0, 1])); // 1은 막힘이다

  const judgement: Judgement = JSON.parse(readFileSync(join(evidence, "judgement.json"), "utf-8"));
  const missing = unregistered(root, record, base, commit);
  const findings = [...missing, ...problems(judgement)];
  return { pass: judgement.passed && missing.length === 0, findings, findings_count: findings.length, report };
}

export function main(argv: string[]): void {
  const at = argv.indexOf("--output-path");
  if (at < 0 || !argv[at + 1]) throw new Error("--output-path가 필요합니다");
  console.log(JSON.stringify(check(argv[at + 1])));
}

if (import.meta.main) {
  try {
    main(process.argv.slice(2));
  } catch (error) {
    console.error(`aidlc-sensor-sdlc-gate: ${error instanceof Error ? error.message : error}`);
    process.exit(1);
  }
}
