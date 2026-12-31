import datetime

import pytest
from conftest import Project

from sdlc_gate.fields import RecordError
from sdlc_gate.records import DefectStatus, Mode, matches, read_policy, read_records

POLICY = """
max_mode = "standard"
[[suites]]
name = "api"
test = [["pytest"]]
junit = "junit.xml"
coverage = "lcov.info"
sources = ["src/**/*.py"]
tests = ["tests/**"]
"""


def test_policy_defaults(project: Project) -> None:
    policy = read_policy(project.repo.tree(project.commit({".sdlc/policy.toml": POLICY})))

    assert policy.max_mode is Mode.STANDARD
    assert (policy.changed_line_percent, policy.changed_branch_percent) == (80, 70)
    assert (policy.max_coverage_drop, policy.high_severity) == (1, 7)
    assert policy.suites[0].coverage_root == "."


@pytest.mark.parametrize(
    ("path", "listed"),
    [
        ("src/a/b.py", True),
        ("tests/data.json", True),
        ("docs/a.md", True),
        ("setup.cfg", True),
        ("skip.py", True),
        (".sdlc/policy.toml", True),
        (".github/workflows/ci.yml", True),
        ("src/a.txt", False),
        ("SRC/a.py", False),
        ("other/setup.cfg", False),
    ],
)
def test_listed_paths(project: Project, path: str, listed: bool) -> None:
    text = 'settings_paths = ["setup.cfg"]\nother_paths = ["docs/**"]\n' + POLICY
    text += '[suites.coverage_exclude]\n"skip.py" = "이유"\n'
    policy = read_policy(project.repo.tree(project.commit({".sdlc/policy.toml": text})))

    assert policy.is_listed(path) is listed


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('max_mode = "standard"', 'max_mode = "off"', "max_mode"),
        ('max_mode = "standard"', "", "max_mode"),
        ('max_mode = "standard"', 'max_mode = "standard"\nmaxmode = 1', "모르는 항목 maxmode"),
        ('junit = "junit.xml"', 'junit = "../junit.xml"', "프로젝트 안"),
        ('junit = "junit.xml"', 'junit = "/tmp/junit.xml"', "프로젝트 안"),
        ('test = [["pytest"]]', 'test = ["pytest"]', "test"),
        ('test = [["pytest"]]', "test = []", "test"),
        ('name = "api"', 'name = "a/b"', "이름"),
        ("[[suites]]", "[coverage]\nchanged_lines = true\n[[suites]]", "changed_lines"),
        ('tests = ["tests/**"]', 'tests = ["tests/**"', "TOML"),
    ],
)
def test_bad_policy_is_rejected(project: Project, old: str, new: str, message: str) -> None:
    commit = project.commit({".sdlc/policy.toml": POLICY.replace(old, new)})

    with pytest.raises(RecordError, match=message):
        read_policy(project.repo.tree(commit))


def test_records_are_read_and_errors_collected(project: Project) -> None:
    defect = """
    id = "BUG-1"\ntitle = "t"\nkind = "bug"\nseverity = "low"\nlocation = "a.py:1"\nfound_by = "kim"
    """
    waiver = 'id = "EX-1"\nproblems = ["G4:x"]\nreason = "r"\nrequested_by = "kim"\n'
    commit = project.commit(
        {
            ".sdlc/requirements.toml": '[[requirements]]\nid = "R-1"\ntitle = "t"\nsource = "s"\n',
            ".sdlc/trace.toml": '[links]\n"R-1" = ["api::m::t"]\n',
            ".sdlc/defects/BUG-1.toml": defect + 'status = "confirmed"\n',
            ".sdlc/defects/BUG-2.toml": defect + 'status = "done"\n',
            ".sdlc/defects/BUG-3.toml": defect.replace("BUG-1", "BUG-3")
            + 'status = "false_positive"\n',
            ".sdlc/exceptions/EX-1.toml": waiver + "expires = 2027-01-31\n",
            ".sdlc/work/note.md": "x",
            ".sdlc/rules/a.b.yaml": "rules: []",
        }
    )

    records = read_records(project.repo.tree(commit))

    assert list(records.requirements) == ["R-1"]
    assert records.links == {"R-1": ("api::m::t",)}
    assert records.defects["BUG-1"].status is DefectStatus.CONFIRMED
    assert records.waivers["EX-1"].expires == datetime.date(2027, 1, 31)
    errors = "\n".join(records.errors)
    assert len(records.errors) == 4
    for part in ("BUG-2.toml: status", "BUG-3.toml: 오탐", "note.md", "a.b.yaml"):
        assert part in errors


def test_broken_release_file_is_an_error(project: Project) -> None:
    files = {
        ".sdlc/requirements.toml": "",
        ".sdlc/trace.toml": "[links]\n",
        ".sdlc/releases/1.0.toml": 'version = "1.0"\n',
    }
    assert read_records(project.repo.tree(project.commit(files))).errors == ()  # type: ignore[arg-type]

    commit = project.commit({".sdlc/releases/1.0.toml": "module.exports = 1;\n"})
    [error] = read_records(project.repo.tree(commit)).errors
    assert "1.0.toml" in error


def test_duplicate_ids_are_an_error(project: Project) -> None:
    entry = '[[requirements]]\nid = "R-1"\ntitle = "t"\nsource = "s"\n'
    commit = project.commit({".sdlc/requirements.toml": entry * 2, ".sdlc/trace.toml": "[links]\n"})

    assert "겹칩니다" in read_records(project.repo.tree(commit)).errors[0]


@pytest.mark.parametrize(
    ("path", "pattern", "expected"),
    [
        ("src/a.py", "src/**/*.py", True),
        ("src/x/y/a.py", "src/**/*.py", True),
        ("lib/src/a.py", "src/**/*.py", False),
        ("tests/x/data.json", "tests/**", True),
        ("src/a.py", "src/a.py", True),
    ],
)
def test_path_patterns(path: str, pattern: str, expected: bool) -> None:
    assert matches(path, (pattern,)) is expected
