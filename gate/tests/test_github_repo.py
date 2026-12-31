from pathlib import Path

from conftest import Project
from github_repo import DEVELOPERS, MANAGERS, QUALITY, approvals, rulesets

from sdlc_gate.gitrepo import Repo
from sdlc_gate.records import read_policy

TEAMS = {DEVELOPERS: 1, QUALITY: 2, MANAGERS: 3}


def test_each_role_approves_its_paths(project: Project) -> None:
    policy = Path(__file__).parents[2] / "samples/order-settlement/.sdlc/policy.toml"
    commit = project.commit({".sdlc/policy.toml": policy.read_text()})
    paths = approvals(read_policy(Repo(project.folder).tree(commit)))

    assert paths[DEVELOPERS] == ["*"]
    assert "/src/main/java/com/example/settlement/RefundLedger.java" in paths[QUALITY]
    assert {"/pom.xml", "/.sdlc/defects/**", "/.sdlc/rules/**"} <= set(paths[QUALITY])
    assert {"/.github/**", "/.sdlc/policy.toml"} <= set(paths[MANAGERS])
    for both in ("/.sdlc/exceptions/**", "/.sdlc/releases/**"):
        assert both in paths[QUALITY]
        assert both in paths[MANAGERS]


def test_nobody_bypasses_merge_conditions() -> None:
    conditions, merging = rulesets({DEVELOPERS: ["*"]}, TEAMS, "quality-gate", 99)
    assert conditions["bypass_actors"] == []
    checks = next(r for r in conditions["rules"] if r["type"] == "required_status_checks")
    assert checks["parameters"]["required_status_checks"] == [
        {"context": "quality-gate", "integration_id": 99}
    ]
    assert merging["rules"] == [{"type": "update"}]
    (actor,) = merging["bypass_actors"]
    assert (actor["actor_id"], actor["bypass_mode"]) == (TEAMS[MANAGERS], "pull_request")
