#!/bin/sh
# AI-DLC와 플러그인(test-pro, sdlc-verify)을 프로젝트에 설치한다. 시스템과 홈 폴더에는 설치하지 않는다.
# 사용법: install.sh <프로젝트 폴더>    필요한 것: git, curl, tar, sha256sum, openssl, uv, Python 3
set -eu
here=$(cd "$(dirname "$0")" && pwd)
harness=$(dirname "$here")
tools="$harness/.tools"
project=$(git -C "$1" rev-parse --show-toplevel)

AIDLC=2.12.0
aidlc_sha=b219879bd55058390359100d8ab9ac7a3eb28e1660db0d35b89b9c58184ed925
BUN=1.5.0
case "$(uname -s)-$(uname -m)" in
  Linux-aarch64)
    bun_arch=linux-aarch64
    bun_sha=2wuCl4uzDRyEcce91YcO/znzgCJPHNQ4tWp8tA24hreFW0jVlOwochNZ4ikPQ7rLFuh13ZpnWj766m3JcrVYhQ== ;;
  Linux-x86_64)
    bun_arch=linux-x64-baseline
    bun_sha=IqKaO8sYyULHJnqfkC7fd8UxtUD92W08UjbQXDmode8b1vu3KOL0FKo3NitCi74Nua1+RESMdBBIyc1fPATCvA== ;;
  *) echo "지원하지 않는 환경: $(uname -s) $(uname -m)" >&2; exit 1 ;;
esac

if ! git -C "$project" check-ignore --quiet .claude/tools; then
  echo "$project/.gitignore에 .claude/를 먼저 넣으세요. AI-DLC는 저장소에 넣지 않습니다" >&2
  exit 1
fi
if [ -e "$project/.claude" ] && [ ! -f "$project/.claude/tools/aidlc.ts" ]; then
  echo "$project/.claude가 이미 있습니다. 덮어쓰지 않고 멈춥니다" >&2
  exit 1
fi

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tools"
[ -x "$tools/bin/semgrep" ] || "$harness/gate/tools/install.sh" "$tools"

if [ ! -x "$tools/bun/bun" ]; then
  curl -sSfL --retry 5 -o "$tmp/bun.tgz" \
    "https://registry.npmjs.org/@oven/bun-$bun_arch/-/bun-$bun_arch-$BUN.tgz"
  [ "$(openssl dgst -sha512 -binary "$tmp/bun.tgz" | openssl base64 -A)" = "$bun_sha" ] ||
    { echo "Bun의 해시가 다릅니다" >&2; exit 1; }
  mkdir -p "$tools/bun"
  tar -xzf "$tmp/bun.tgz" -C "$tools/bun" --strip-components=2 package/bin/bun
fi

runtime="$tools/aidlc-$AIDLC"
if [ ! -d "$runtime" ]; then
  curl -sSfL --retry 5 -o "$tmp/aidlc.tar.gz" \
    "https://github.com/awslabs/aidlc-workflows/releases/download/v$AIDLC/aidlc-copy-runtime-$AIDLC.tar.gz"
  echo "$aidlc_sha  $tmp/aidlc.tar.gz" | sha256sum --check --status ||
    { echo "AI-DLC의 해시가 다릅니다" >&2; exit 1; }
  mkdir "$tmp/aidlc"
  tar -xzf "$tmp/aidlc.tar.gz" -C "$tmp/aidlc"
  mv "$tmp/aidlc" "$runtime"
fi

export PATH="$tools/bun:$PATH" BUN_RUNTIME_TRANSPILER_CACHE_PATH="$tools/bun/cache"
cd "$project"
aidlc() { bun --config=.claude/tools/aidlc-bunfig.toml --no-env-file .claude/tools/aidlc.ts "$@"; }
if [ ! -d .claude ]; then
  cp -R "$runtime/runtime/claude/.claude" .
  [ -d aidlc ] || cp -R "$runtime/runtime/claude/aidlc" .
  aidlc config --from "$runtime/runtime/claude" --harness claude
fi
# 팀 규칙 파일은 원래 첫 작업을 시작할 때 생긴다. 플러그인의 규칙이 첫 작업부터 들어가게 먼저 만든다.
for file in team.md project.md; do
  [ -f "aidlc/spaces/default/memory/$file" ] ||
    cp ".claude/tools/data/memory-seed/$file" aidlc/spaces/default/memory/
done
rm -rf "$tools/sdlc-verify"
aidlc engine plugin build claude "$tools/sdlc-verify" --plugin-root "$here/sdlc-verify"
aidlc engine plugin sync --plugin-root "$runtime/plugins/test-pro/claude"
aidlc engine plugin sync --plugin-root "$tools/sdlc-verify"

# 승인 기록의 파일 이름에 PC 이름이 들어간다. 저장소에 올라가므로 첫 작업 전에 바꾼다.
clone=aidlc/.aidlc-engine/clone-id
if ! ls aidlc/spaces/*/intents/*/audit >/dev/null 2>&1; then
  mkdir -p "$(dirname "$clone")"
  { head -1 "$clone" 2>/dev/null || openssl rand -hex 6; echo clone; } > "$tmp/clone-id"
  cp "$tmp/clone-id" "$clone"
fi

git remote set-head origin --auto   # 게이트가 비교할 기본 브랜치
TOOLS="$tools" GATE="$harness/gate" python3 -I - .claude/settings.local.json <<'PY'
"""이 PC에서만 쓰는 설정. 이미 있는 값은 남기고 필요한 것만 더한다."""
import json, os, pathlib, sys

# 이 스크립트를 부른 Claude 세션의 임시 경로는 남기지 않는다.
folders = dict.fromkeys(p for p in os.environ["PATH"].split(":") if "/.claude/" not in p)
path, tools = pathlib.Path(sys.argv[1]), os.environ["TOOLS"]
settings = json.loads(path.read_text()) if path.exists() else {}
settings.setdefault("env", {}).update({
    "PATH": ":".join(folders),
    "BUN_RUNTIME_TRANSPILER_CACHE_PATH": f"{tools}/bun/cache",
    "SDLC_GATE_HOME": os.environ["GATE"],
    "SDLC_GATE_TOOLS": tools,
    "UV_CACHE_DIR": f"{tools}/uv-cache",
    "npm_config_cache": f"{tools}/npm-cache",
    "BASH_DEFAULT_TIMEOUT_MS": "600000",  # 승인 직전에 게이트가 돈다
})
permissions = settings.setdefault("permissions", {})
for kind, rules in {
    "allow": [
        "Bash(bun .claude/tools/aidlc-sensor-sdlc-gate.ts *)",
        "Bash(bun .claude/tools/sdlc-verify-checkpoints.ts *)",
    ],
    "deny": ["Bash(git push*)", "Bash(gh *)"],  # 올리는 일은 사람이나 작업용 App이 한다
}.items():
    permissions[kind] = sorted({*permissions.get(kind, []), *rules})
path.write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n")
PY
aidlc doctor
