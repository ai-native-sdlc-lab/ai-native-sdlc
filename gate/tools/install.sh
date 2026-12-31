#!/bin/sh
# 점검 도구를 고정한 버전으로 내려받아 SHA-256을 확인하고 한 폴더에 둔다. 시스템에는 설치하지 않는다.
# 사용법: install.sh <설치할 폴더>    필요한 것: curl, tar, sha256sum, uv
set -eu
mkdir -p "$1/bin"
root=$(cd "$1" && pwd)
here=$(cd "$(dirname "$0")" && pwd)

GITLEAKS=8.30.1
OSV=2.8.1
gitleaks_config_sha=e163e53b9e7e8a8511e77271e2b323ed057759542a6d988258afe3a1fa329caf
# Semgrep이 제공하는 규칙은 내부 사용만 허용된다. 저장소에 넣지 않고 정한 커밋을 내려받는다.
RULES=58d30412abfcfc47500ad2c6ffd5915741b18916
rules_sha=14d0cfdafdb43291a94c0e5801c13c947cc5890c097544b3a1bdfbf574bc9549
case "$(uname -s)-$(uname -m)" in
  Linux-aarch64)
    gitleaks_arch=arm64
    gitleaks_sha=e4a487ee7ccd7d3a7f7ec08657610aa3606637dab924210b3aee62570fb4b080
    osv_arch=arm64
    osv_sha=883a9bd165b837e92a745ec87d7a307d663420009f553d1a78415a399a7d63fc ;;
  Linux-x86_64)
    gitleaks_arch=x64
    gitleaks_sha=551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb
    osv_arch=amd64
    osv_sha=57f5f728d1d2e5fe74c38e9e900d3ce707316b206360cfc3a798eb997d183b1f ;;
  *) echo "지원하지 않는 환경: $(uname -s) $(uname -m)" >&2; exit 1 ;;
esac

# fetch <주소> <SHA-256> <저장할 파일>: 해시가 다르면 파일을 남기지 않고 멈춘다.
fetch() {
  curl -sSfL --retry 5 --retry-all-errors -o "$3.part" "$1"
  if ! echo "$2  $3.part" | sha256sum --check --status; then
    rm -f "$3.part"
    echo "해시가 다릅니다: $1" >&2
    exit 1
  fi
  mv "$3.part" "$3"
}

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

fetch "https://github.com/gitleaks/gitleaks/releases/download/v$GITLEAKS/gitleaks_${GITLEAKS}_linux_$gitleaks_arch.tar.gz" \
  "$gitleaks_sha" "$tmp/gitleaks.tar.gz"
tar -xzf "$tmp/gitleaks.tar.gz" -C "$root/bin" gitleaks
fetch "https://raw.githubusercontent.com/gitleaks/gitleaks/v$GITLEAKS/config/gitleaks.toml" \
  "$gitleaks_config_sha" "$root/gitleaks.toml"

fetch "https://github.com/google/osv-scanner/releases/download/v$OSV/osv-scanner_linux_$osv_arch" \
  "$osv_sha" "$root/bin/osv-scanner"
chmod +x "$root/bin/osv-scanner"

fetch "https://github.com/semgrep/semgrep-rules/archive/$RULES.tar.gz" "$rules_sha" "$tmp/rules.tar.gz"
rm -rf "$root/semgrep-rules"
mkdir "$root/semgrep-rules"
tar -xzf "$tmp/rules.tar.gz" -C "$root/semgrep-rules" --strip-components=1

uv venv --quiet --clear --python 3.12 "$root/semgrep"
uv pip install --quiet --python "$root/semgrep/bin/python" --require-hashes --requirements "$here/semgrep.lock.txt"
ln -sf ../semgrep/bin/semgrep "$root/bin/semgrep"

"$root/bin/gitleaks" version
"$root/bin/osv-scanner" --version | head -1
# Semgrep은 홈 폴더에 설정 파일을 만든다. 임시 폴더를 홈으로 준다.
HOME="$tmp" SEMGREP_ENABLE_VERSION_CHECK=0 "$root/bin/semgrep" --version
