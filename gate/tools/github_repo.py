"""저장소에 팀, 판정용 환경, 병합 규칙을 만든다. 다시 실행하면 정책에 맞게 고친다.

사용법: python github_repo.py <조직/저장소> --project <저장소 폴더>
        python github_repo.py <조직/저장소> --check gate    정책이 없는 하네스 저장소

필요한 것: 조직 소유자로 로그인한 gh, 먼저 만들어 둔 판정용 App(github_app.py)
"""

import argparse
import json
import subprocess
from pathlib import Path
from typing import Any

from github_app import ENVIRONMENT, known_app

from sdlc_gate.github import CHECK_NAME
from sdlc_gate.gitrepo import Repo
from sdlc_gate.records import POLICY, Policy, read_policy

DEVELOPERS, QUALITY, MANAGERS = "developers", "quality-managers", "managers"
TEAMS = {DEVELOPERS: "개발자", QUALITY: "품질관리자", MANAGERS: "관리자"}
GITHUB_ACTIONS = 15368  # GitHub Actions의 App 번호


def approvals(policy: Policy) -> dict[str, list[str]]:
    """팀마다 승인해야 하는 경로 (설계 문서 7장). 형식은 .gitignore와 같다."""
    both = [".sdlc/exceptions/**", ".sdlc/releases/**"]
    quality = [".sdlc/defects/**", ".sdlc/rules/**", *policy.sensitive_paths]
    managers = [".sdlc/requirements.toml", POLICY, ".github/**"]
    paths = {
        QUALITY: [*quality, *policy.settings_paths, *both],
        MANAGERS: [*managers, *both],
    }
    return {DEVELOPERS: ["*"]} | {team: [f"/{path}" for path in paths[team]] for team in paths}


def merge_conditions(
    reviewers: dict[str, list[str]], teams: dict[str, int], check: str, app: int
) -> dict[str, Any]:
    """병합 조건. 아무도 우회하지 못한다."""
    pull_request = {
        "allowed_merge_methods": ["merge"],
        "dismiss_stale_reviews_on_push": True,
        "require_code_owner_review": False,
        "require_last_push_approval": True,
        "required_approving_review_count": 1,
        "required_review_thread_resolution": False,
        "required_reviewers": [
            {
                "file_patterns": patterns,
                "minimum_approvals": 1,
                "reviewer": {"id": teams[team], "type": "Team"},
            }
            for team, patterns in reviewers.items()
        ],
    }
    status_checks = {
        "required_status_checks": [{"context": check, "integration_id": app}],
        "strict_required_status_checks_policy": True,
    }
    return {
        "name": "merge-conditions",
        "target": "branch",
        "enforcement": "active",
        "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
        "bypass_actors": [],
        "rules": [
            {"type": "deletion"},
            {"type": "non_fast_forward"},
            {"type": "pull_request", "parameters": pull_request},
            {"type": "required_status_checks", "parameters": status_checks},
        ],
    }


def protect_tags(teams: dict[str, int]) -> dict[str, Any]:
    """태그는 관리자 팀만 만든다. `main`이라는 태그는 `@main`에서 브랜치보다 먼저 쓰인다."""
    managers = {"actor_id": teams[MANAGERS], "actor_type": "Team", "bypass_mode": "always"}
    return {
        "name": "protect-tags",
        "target": "tag",
        "enforcement": "active",
        "conditions": {"ref_name": {"include": ["~ALL"], "exclude": []}},
        "bypass_actors": [managers],
        "rules": [{"type": "creation"}, {"type": "update"}, {"type": "deletion"}],
    }


# 병합은 관리자 팀만 한다. 규칙 세트의 "업데이트 제한"으로도 되지만, 그러면 관리자가 병합할 때마다
# "규칙 우회"를 눌러야 한다. 브랜치 보호에서는 보통의 병합 버튼을 쓴다.
ONLY_MANAGERS_MERGE = {
    "enforce_admins": True,
    "required_pull_request_reviews": None,
    "required_status_checks": None,
    "restrictions": {"apps": [], "teams": [MANAGERS], "users": []},
}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("name", help="<조직>/<저장소>")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--project", type=Path, help="정책이 든 저장소 폴더 (origin/main을 읽는다)")
    source.add_argument("--check", help="quality-gate 대신 요구할 GitHub Actions 작업")
    options = parser.parse_args()

    teams = make_teams(options.name)
    if options.project:
        repo = Repo(options.project)
        reviewers = approvals(read_policy(repo.tree(repo.commit("refs/remotes/origin/main"))))
        make_environment(options.name)
        check, app = CHECK_NAME, int(known_app("judge")[0]["id"])
    else:
        reviewers, check, app = {MANAGERS: ["*"]}, options.check, GITHUB_ACTIONS
    apply(options.name, [merge_conditions(reviewers, teams, check, app), protect_tags(teams)])
    print(f"{options.name}: 팀, 환경, 규칙을 맞췄습니다")
    return 0


def make_teams(name: str) -> dict[str, int]:
    org = name.split("/")[0]
    existing = {team["slug"]: team["id"] for team in gh("GET", f"orgs/{org}/teams?per_page=100")}
    for slug, description in TEAMS.items():
        if slug not in existing:
            body = {"name": slug, "description": description, "privacy": "closed"}
            existing[slug] = gh("POST", f"orgs/{org}/teams", body)["id"]
        # 쓰기 권한이 있어야 승인으로 인정된다
        gh("PUT", f"orgs/{org}/teams/{slug}/repos/{name}", {"permission": "push"})
    return {slug: existing[slug] for slug in TEAMS}


def make_environment(name: str) -> None:
    """판정용 열쇠는 기본 브랜치에서 도는 워크플로만 쓸 수 있다."""
    policy = {"protected_branches": False, "custom_branch_policies": True}
    path = f"repos/{name}/environments/{ENVIRONMENT}"
    gh("PUT", path, {"deployment_branch_policy": policy})
    default = gh("GET", f"repos/{name}")["default_branch"]
    current = gh("GET", f"{path}/deployment-branch-policies")["branch_policies"]
    if [(item["name"], item["type"]) for item in current] != [(default, "branch")]:
        for item in current:
            gh("DELETE", f"{path}/deployment-branch-policies/{item['id']}")
        gh("POST", f"{path}/deployment-branch-policies", {"name": default, "type": "branch"})


def apply(name: str, rulesets: list[dict[str, Any]]) -> None:
    existing = {rule["name"]: rule["id"] for rule in gh("GET", f"repos/{name}/rulesets")}
    for ruleset in rulesets:
        if number := existing.get(ruleset["name"]):
            gh("PUT", f"repos/{name}/rulesets/{number}", ruleset)
        else:
            gh("POST", f"repos/{name}/rulesets", ruleset)
    default = gh("GET", f"repos/{name}")["default_branch"]
    gh("PUT", f"repos/{name}/branches/{default}/protection", ONLY_MANAGERS_MERGE)


def gh(method: str, path: str, body: dict[str, Any] | None = None) -> Any:
    command = ["gh", "api", "--method", method, path]
    if body is not None:
        command += ["--input", "-"]
    text = None if body is None else json.dumps(body)
    done = subprocess.run(command, input=text, capture_output=True, text=True)
    if done.returncode != 0:
        raise SystemExit(f"{method} {path}: {done.stdout.strip()} {done.stderr.strip()}")
    return json.loads(done.stdout) if done.stdout.strip() else None


if __name__ == "__main__":
    raise SystemExit(main())
