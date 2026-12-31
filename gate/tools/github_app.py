"""GitHub App 두 개를 만들고 작업용 App의 토큰을 발급한다. 관리자가 자기 PC에서 실행한다.

사용법:
    python github_app.py create <조직> work|judge     브라우저에서 확인을 누르면 App이 생긴다
    python github_app.py share <조직/저장소> ...      판정용 열쇠를 저장소로 옮기고 이 PC에서 지운다
    python github_app.py token <조직> <저장소>        작업용 App의 1시간짜리 토큰을 출력한다

필요한 것: openssl. share에는 관리자로 로그인한 gh도 필요하다.
"""

import argparse
import base64
import http.server
import json
import os
import secrets
import subprocess
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

API = "https://api.github.com"
FOLDER = Path.home() / ".config" / "ai-native-sdlc"
ENVIRONMENT = "quality-gate"
# 작업용에는 workflows, checks 쓰기, administration이 없다. 워크플로를 고치거나 판정을 올릴 수 없다.
PERMISSIONS = {
    "work": {"actions": "read", "checks": "read", "contents": "write", "pull_requests": "write"},
    "judge": {"checks": "write"},
}
PURPOSE = {"work": "AI의 커밋과 PR을 올린다", "judge": "quality-gate 결과만 올린다"}


def main() -> int:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    create_parser = commands.add_parser("create")
    create_parser.add_argument("org")
    create_parser.add_argument("kind", choices=PERMISSIONS)
    create_parser.add_argument("--port", type=int, default=8765)
    commands.add_parser("share").add_argument("repos", nargs="+")
    token_parser = commands.add_parser("token")
    token_parser.add_argument("org")
    token_parser.add_argument("repo")
    options = parser.parse_args()
    if options.command == "create":
        create(options.org, options.kind, options.port)
    elif options.command == "share":
        share(options.repos)
    else:
        print(token(options.org, options.repo))
    return 0


def create(org: str, kind: str, port: int) -> None:
    manifest = {
        "name": f"{org}-{kind}",
        "description": PURPOSE[kind],
        "url": f"https://github.com/{org}",
        "hook_attributes": {"url": f"https://github.com/{org}", "active": False},
        "redirect_url": f"http://localhost:{port}/created",
        "public": False,
        "default_permissions": PERMISSIONS[kind],
    }
    code = _browser_code(org, manifest, port)
    app = _call(f"/app-manifests/{code}/conversions", method="POST")
    FOLDER.mkdir(mode=0o700, parents=True, exist_ok=True)
    known = {name: app[name] for name in ("id", "slug", "client_id")}
    (FOLDER / f"{kind}.json").write_text(json.dumps(known))
    key = FOLDER / f"{kind}.pem"
    with os.fdopen(os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
        file.write(app["pem"])
    print(f"만들었습니다: {app['slug']} (번호 {app['id']}). 열쇠는 {key}에 있습니다.")
    print(f"설치: https://github.com/organizations/{org}/settings/apps/{app['slug']}/installations")


def _browser_code(org: str, manifest: dict[str, Any], port: int) -> str:
    """App을 만드는 버튼을 보여 주고, GitHub가 돌려준 일회용 코드를 받는다."""
    state = secrets.token_urlsafe()
    received: list[str] = []
    value = json.dumps(manifest).replace("&", "&amp;").replace('"', "&quot;")
    page = (
        '<!doctype html><meta charset="utf-8"><title>GitHub App 만들기</title>'
        f"<p>{manifest['description']}: <b>{manifest['name']}</b>"
        f'<form method="post" action="https://github.com/organizations/{org}/settings/apps/new'
        f'?state={state}"><input type="hidden" name="manifest" value="{value}">'
        "<button>GitHub에서 만들기</button></form>"
    )

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            url = urllib.parse.urlsplit(self.path)
            query = urllib.parse.parse_qs(url.query)
            text = page
            if url.path == "/created" and query.get("state") == [state] and "code" in query:
                received.append(query["code"][0])
                text = '<!doctype html><meta charset="utf-8"><p>끝났습니다. 창을 닫아도 됩니다.'
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(text.encode())

        def log_message(self, *args: object) -> None:
            """코드가 화면에 남지 않게 한다."""

    with http.server.HTTPServer(("127.0.0.1", port), Handler) as server:
        print(f"브라우저에서 여세요: http://localhost:{port}/", flush=True)
        while not received:
            server.handle_request()
    return received[0]


def share(repos: list[str]) -> None:
    app, key = known_app("judge")
    for repo in repos:
        target = ["--repo", repo, "--env", ENVIRONMENT]
        client = ["gh", "variable", "set", "JUDGE_APP_CLIENT_ID", "--body", app["client_id"]]
        subprocess.run([*client, *target], check=True)
        command = ["gh", "secret", "set", "JUDGE_APP_KEY", *target]
        subprocess.run(command, input=key.read_text(), text=True, check=True)
    key.unlink()
    print(f"판정용 App(번호 {app['id']})의 열쇠를 이 PC에서 지웠습니다.")


def token(org: str, repo: str) -> str:
    app, key = known_app("work")
    signed = _jwt(app["client_id"], key)
    installation = _call(f"/orgs/{org}/installation", signed)
    path = f"/app/installations/{installation['id']}/access_tokens"
    issued = _call(path, signed, {"repositories": [repo]}, "POST")
    return str(issued["token"])


def known_app(kind: str) -> tuple[dict[str, Any], Path]:
    """App의 번호와 이름, 그리고 열쇠 파일의 위치."""
    return json.loads((FOLDER / f"{kind}.json").read_text()), FOLDER / f"{kind}.pem"


def _jwt(client_id: str, key: Path) -> str:
    now = int(time.time())
    claims = {"iat": now - 60, "exp": now + 540, "iss": client_id}
    parts = [_encode(json.dumps(part).encode()) for part in ({"alg": "RS256"}, claims)]
    unsigned = ".".join(parts)
    command = ["openssl", "dgst", "-sha256", "-sign", str(key)]
    signed = subprocess.run(command, input=unsigned.encode(), capture_output=True, check=True)
    return f"{unsigned}.{_encode(signed.stdout)}"


def _encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode()


def _call(
    path: str, key: str | None = None, body: dict[str, Any] | None = None, method: str = "GET"
) -> Any:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "sdlc-gate"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(API + path, data=data, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


if __name__ == "__main__":
    raise SystemExit(main())
