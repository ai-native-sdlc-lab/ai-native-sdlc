// AI-DLC의 승인 기록을 읽어, 단계마다 사람이 확인했는지를 이번 작업 기록(.sdlc/work)에 옮긴다.
// 에이전트가 손으로 적지 않게 하려는 것이다. 사용법: sdlc-verify-checkpoints.ts <AI-DLC 작업 폴더>
import { spawnSync } from "node:child_process";
import { existsSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";

type Fields = Record<string, string>;

export interface Checkpoint {
  name: string;
  result: "confirmed" | "skipped" | "simulated"; // 사람이 답함, 묻지 않고 넘어감, 사람 없이 진행함
  note: string;
}

function events(record: string): Fields[] {
  const folder = join(record, "audit");
  if (!existsSync(folder)) return [];
  const blocks = readdirSync(folder)
    .filter((name) => name.endsWith(".md"))
    .flatMap((name) => readFileSync(join(folder, name), "utf-8").split("\n---\n"));
  return blocks
    .map((block) => Object.fromEntries([...block.matchAll(/^\*\*([^*]+)\*\*: (.*)$/gm)].map((m) => [m[1], m[2]])))
    .filter((event) => event.Event && event.Timestamp)
    .sort((a, b) => Date.parse(a.Timestamp) - Date.parse(b.Timestamp));
}

/** 단계별 마지막 승인과 코드 계획의 승인. */
export function checkpoints(record: string): Checkpoint[] {
  const all = events(record);
  const turns = new Map(
    all.filter((e) => e.Event === "HUMAN_TURN" && e.Origin === "person").map((e) => [e["Message Id"], e]),
  );
  const found = new Map<string, Checkpoint>();
  const asked = new Map<string, number>(); // 승인을 요청한 시각
  const delegated = new Set<string>(); // 질문의 답을 AI가 고른 단계

  const add = (name: string, event: Fields) => {
    const turn = turns.get(event["Message Id"]);
    if (!turn) {
      const result = turns.size > 0 ? "skipped" : "simulated";
      found.set(name, { name, result, note: "" });
      return;
    }
    const notes = [];
    const since = asked.get(name);
    if (since) notes.push(`승인을 요청하고 ${Math.round((Date.parse(turn.Timestamp) - since) / 1000)}초 뒤에 답함`);
    const reply = event["Person Reply"] ?? "";
    if (reply && reply !== (event["User Input"] ?? event.Details)) notes.push(`답: ${reply.slice(0, 80)}`);
    found.set(name, { name, result: "confirmed", note: notes.join(", ") });
  };

  for (const event of all) {
    const stage = event.Stage;
    const plan = `${stage} 계획`;
    if (event.Event === "STAGE_AWAITING_APPROVAL") asked.set(stage, Date.parse(event.Timestamp));
    if (event.Event === "QUESTION_ASKED" && event["Question Type"] === "plan-approval") {
      asked.set(plan, Date.parse(event.Timestamp));
    }
    if (event.Event === "QUESTION_ANSWERED" && event["Answer Source"]?.startsWith("chosen by the agent")) {
      delegated.add(stage);
    }
    if (event.Event === "PLAN_APPROVAL_RECORDED" || event.Event === "PLAN_APPROVAL_SKIPPED") add(plan, event);
    if (event.Event === "GATE_APPROVED") {
      // 작업 단위를 승인하면 그 안의 단계마다 승인 기록이 한 번 더 남는다. 누가 답했는지는 단위의 기록에만 있다.
      if (event.Checkpoint === "construction-unit") {
        for (const name of event["Gate Stages"].split(", ")) add(name, event);
      } else if (event["Message Id"] || !found.has(stage)) {
        add(stage, event);
      }
    }
  }
  return [...found.values()].map((point) =>
    delegated.has(point.name)
      ? { ...point, note: [point.note, "질문의 답은 AI가 고름"].filter(Boolean).join(", ") }
      : point,
  );
}

/** 작업 기록의 `[[checkpoints]]`를 모두 새로 쓴다. 다른 내용은 그대로 둔다. */
export function rewrite(work: string, points: Checkpoint[]): string {
  const kept = work.split(/^(?=\[\[)/m).filter((part) => !part.startsWith("[[checkpoints]]"));
  const added = points.map(({ name, result, note }) =>
    ["[[checkpoints]]", `name = ${JSON.stringify(name)}`, `result = "${result}"`]
      .concat(note ? [`note = ${JSON.stringify(note)}`] : [])
      .join("\n"),
  );
  return `${[kept.join("").trimEnd(), ...added].join("\n\n")}\n`;
}

/** 이 브랜치가 더하거나 고친 작업 기록이 하나일 때만 쓴다. 쓴 파일을 돌려준다. */
export function update(root: string, record: string, base = "refs/remotes/origin/HEAD"): string | null {
  const list = (...args: string[]) => {
    const done = spawnSync("git", [...args, "--", ".sdlc/work"], { cwd: root, encoding: "utf-8" });
    if (done.status !== 0) throw new Error(`git ${args[0]}: ${done.stderr.trim()}`);
    return done.stdout.split("\n").filter(Boolean);
  };
  const works = [
    ...list("diff", "--name-only", "--diff-filter=d", base),
    ...list("ls-files", "--others", "--exclude-standard"),
  ];
  const points = checkpoints(record);
  if (works.length !== 1 || points.length === 0) return null;
  const path = join(root, works[0]);
  const before = readFileSync(path, "utf-8");
  const after = rewrite(before, points);
  if (after !== before) writeFileSync(path, after);
  return works[0];
}

if (import.meta.main) {
  const record = process.argv[2];
  if (!record || !existsSync(join(record, "audit"))) {
    console.error("사용법: sdlc-verify-checkpoints.ts <AI-DLC 작업 폴더>");
    process.exit(1);
  }
  const root = spawnSync("git", ["rev-parse", "--show-toplevel"], { cwd: record, encoding: "utf-8" }).stdout.trim();
  console.log(update(root, record) ?? "작업 기록이 하나가 아니거나 승인 기록이 없어 쓰지 않았습니다");
}
