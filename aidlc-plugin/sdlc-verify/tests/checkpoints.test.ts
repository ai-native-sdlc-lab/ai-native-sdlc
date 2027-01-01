import { afterEach, beforeEach, expect, test } from "bun:test";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { checkpoints, rewrite, update } from "../tools/sdlc-verify-checkpoints.ts";

let folder: string;
beforeEach(() => {
  folder = mkdtempSync(join(tmpdir(), "checkpoints-"));
});
afterEach(() => rmSync(folder, { recursive: true, force: true }));

/** 2027-01-01 00:00:00에서 몇 초 뒤의 기록. */
function event(seconds: number, name: string, fields: Record<string, string> = {}): string {
  const at = new Date(Date.UTC(2027, 0, 1, 0, 0, seconds)).toISOString();
  const all = { Timestamp: at, Event: name, ...fields };
  return `## x\n${Object.entries(all).map(([key, value]) => `**${key}**: ${value}`).join("\n")}\n`;
}
const person = (seconds: number, id: string) => event(seconds, "HUMAN_TURN", { Origin: "person", "Message Id": id });

function audit(...events: string[]): string {
  mkdirSync(join(folder, "audit"), { recursive: true });
  writeFileSync(join(folder, "audit/clone.md"), events.join("\n---\n"));
  return folder;
}

test("사람이 답한 단계, AI가 답을 고른 단계, 묻지 않은 단계를 가린다", () => {
  const points = checkpoints(
    audit(
      event(0, "QUESTION_ANSWERED", { Stage: "요구사항", "Answer Source": "chosen by the agent, reading their message" }),
      event(10, "STAGE_AWAITING_APPROVAL", { Stage: "요구사항" }),
      person(18, "a"),
      event(20, "GATE_APPROVED", { Stage: "요구사항", "User Input": "Approve", "Person Reply": "Approve", "Message Id": "a" }),
      event(30, "QUESTION_ASKED", { Stage: "코드", "Question Type": "plan-approval" }),
      person(90, "b"),
      event(91, "PLAN_APPROVAL_RECORDED", { Stage: "코드", Details: "Approve Plan", "Person Reply": "알아서 해줘", "Message Id": "b" }),
      event(95, "GATE_APPROVED", { Stage: "테스트" }),
    ),
  );
  expect(points).toEqual([
    { name: "요구사항", result: "confirmed", note: "승인을 요청하고 8초 뒤에 답함, 질문의 답은 AI가 고름" },
    { name: "코드 계획", result: "confirmed", note: "승인을 요청하고 60초 뒤에 답함, 답: 알아서 해줘" },
    { name: "테스트", result: "skipped", note: "" },
  ]);
});

test("작업 단위의 승인을 그 안의 단계에 적용한다", () => {
  const unit = { Stage: "코드", "Gate Stages": "설계, 코드", Checkpoint: "construction-unit" };
  const each = [event(5, "GATE_APPROVED", { Stage: "설계" }), event(6, "GATE_APPROVED", { Stage: "코드" })];
  const answered = audit(person(1, "a"), event(2, "GATE_APPROVED", { ...unit, "Message Id": "a" }), ...each);
  expect(checkpoints(answered).map((point) => point.result)).toEqual(["confirmed", "confirmed"]);
  const automatic = audit(person(1, "a"), event(2, "GATE_APPROVED", { ...unit, Autonomous: "true" }), ...each);
  expect(checkpoints(automatic).map((point) => point.result)).toEqual(["skipped", "skipped"]);
});

test("사람이 한 번도 답하지 않은 기록은 모의 승인이다", () => {
  const record = audit(event(1, "GATE_APPROVED", { Stage: "요구사항", "User Input": "Approve" }));
  expect(checkpoints(record)).toEqual([{ name: "요구사항", result: "simulated", note: "" }]);
});

test("예전 확인 기록만 바꾸고 다른 내용은 그대로 둔다", () => {
  const work = 'id = "W"\n\n[[checkpoints]]\nname = "예전"\nresult = "skipped"\n\n[[removed_tests]]\ntest = "a"\nreason = "b"\n';
  const point = { name: "코드", result: "confirmed" as const, note: '답: "응"' };
  const once = rewrite(work, [point]);
  expect(once).not.toContain("예전");
  expect(Bun.TOML.parse(once)).toEqual({
    id: "W",
    removed_tests: [{ test: "a", reason: "b" }],
    checkpoints: [point],
  });
  expect(rewrite(once, [point])).toBe(once);
});

test("이번 작업의 기록에만 쓴다", () => {
  const repo = join(folder, "repo");
  mkdirSync(join(repo, ".sdlc/work"), { recursive: true });
  const git = (...args: string[]) => Bun.spawnSync(["git", "-c", "user.name=t", "-c", "user.email=t@localhost", ...args], { cwd: repo });
  git("init", "--quiet");
  writeFileSync(join(repo, ".sdlc/work/W-1.toml"), 'id = "W-1"\n');
  git("add", "--all");
  git("commit", "--quiet", "-m", "처음");
  const record = audit(event(1, "GATE_APPROVED", { Stage: "요구사항" }));

  expect(update(repo, record, "HEAD")).toBeNull();
  writeFileSync(join(repo, ".sdlc/work/W-2.toml"), 'id = "W-2"\n');
  expect(update(repo, record, "HEAD")).toBe(".sdlc/work/W-2.toml");
  expect(readFileSync(join(repo, ".sdlc/work/W-2.toml"), "utf-8")).toContain("simulated");
  expect(readFileSync(join(repo, ".sdlc/work/W-1.toml"), "utf-8")).toBe('id = "W-1"\n');
  writeFileSync(join(repo, ".sdlc/work/W-3.toml"), 'id = "W-3"\n');
  expect(update(repo, record, "HEAD")).toBeNull();
});
