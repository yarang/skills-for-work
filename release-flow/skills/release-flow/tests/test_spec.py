"""rf.spec 인수 테스트 (설계서 C5, 인수 조건 행 1).

행 1이 만드는 rf.errors(C2)와 rf.report(C3)의 계약 테스트도 이 파일에
있습니다. 테스트 파일은 세 개로 정해져 있고, ValidationIssue·SpecError가
spec과 함께 쓰이기 때문입니다.
"""

from __future__ import annotations

from typing import get_args

import pytest
from pydantic import BaseModel, ValidationError
from rf import report
from rf.errors import (
    CycleFoundError,
    GitError,
    GitUnavailableError,
    LevelsError,
    ManifestParseError,
    PrereleaseBumpError,
    RangeSyntaxError,
    ReleaseFlowError,
    SpecError,
    VersionFormatError,
)
from rf.report import CheckResult, Mismatch, OpenQuestion, ValidationIssue
from rf.spec import (
    Project,
    Spec,
    Unit,
    VersionSpec,
    effective_initial,
    effective_key,
    parse_spec,
    validate_spec,
)

# 스키마 문서 §3의 TOML. 줄 끝 주석만 덜었습니다.
SCHEMA_DOC_TOML = """\
schema = 1

[project]
name = "skills-for-work"
root = "."

[conventions]
version_scheme   = "semver"
pre_1_0_breaking = "minor"
tag_format       = "{id}-v{version}"
changelog        = "CHANGELOG.md"
commit_scope     = "{id}"

[[units]]
id     = "work-standards"
path   = "developer"
kind   = "plugin"
status = "existing"
why    = "플러그인마다 배포·설치가 따로라서"

  [units.version]
  file     = ".claude-plugin/plugin.json"
  key      = "version"
  initial  = "0.1.0"
  current  = "0.6.0"
  baseline = "work-standards-v0.6.0"
  mirrors  = []

  [units.contract]
  public = ["skills/*/SKILL.md", "agents/*.md", "hooks/*"]

  [units.check]
  verify = "scripts/verify.sh"

  [[units.depends_on]]
  unit  = "shared"
  range = ">=0.2.0 <0.3"
  via   = "implicit"
  note  = "dev-workflow ⑧-1이 review-packet 스킬을 참조"

[[externals]]
id  = "llm-adapters"
ref = "git+https://.../libs-py@llm-adapters-v0.1.3"

[[implicit_rules]]
name    = "skill-ref"
files   = ["**/*.md", "**/hooks/**"]
pattern = '(?P<unit>[a-z-]+):[a-z-]+'
"""

# 검증을 만들기 위한 최소 명세. [conventions]가 없고 단위 하나입니다.
MINIMAL_TOML = """\
schema = 1

[project]
name = "repo"

[[units]]
id = "a"
path = "a"

  [units.version]
  file = "package.json"
"""


def _unit(unit_id: str, **fields: object) -> dict[str, object]:
    """existing 단위 dict. fields가 기본값을 덮어씁니다."""
    base: dict[str, object] = {
        "id": unit_id,
        "path": unit_id,
        "version": {"file": "package.json"},
    }
    base.update(fields)
    return base


def _spec(*units: dict[str, object], **fields: object) -> Spec:
    """project.name이 "repo"인 명세. fields가 최상위 키를 덮어쓰거나 더합니다."""
    data: dict[str, object] = {"project": {"name": "repo"}, "units": list(units)}
    data.update(fields)
    return Spec.model_validate(data)


def _issues(spec: Spec, code: str) -> list[ValidationIssue]:
    return [issue for issue in validate_spec(spec) if issue.code == code]


def _error_issues(spec: Spec, code: str) -> list[ValidationIssue]:
    """code인 issue가 하나 이상 있고 모두 severity=="error"임을 확인합니다."""
    issues = _issues(spec, code)
    assert issues, f"{code} issue가 없습니다: {[i.code for i in validate_spec(spec)]}"
    assert all(issue.severity == "error" for issue in issues)
    return issues


def _parse_error_codes(text: str) -> list[str]:
    """parse_spec이 낸 SpecError의 issue 코드 목록."""
    with pytest.raises(SpecError) as exc_info:
        parse_spec(text)
    return [issue.code for issue in exc_info.value.issues]


# ── parse_spec ──


def test_parse_spec_reads_schema_doc_example() -> None:
    spec = parse_spec(SCHEMA_DOC_TOML)
    assert spec.project.name == "skills-for-work"
    assert spec.project.root == "."
    assert spec.conventions.tag_format == "{id}-v{version}"
    assert len(spec.units) == 1
    unit = spec.units[0]
    assert unit.id == "work-standards"
    assert unit.path == "developer"
    assert unit.kind == "plugin"
    assert unit.status == "existing"
    assert unit.why == "플러그인마다 배포·설치가 따로라서"
    assert unit.version.file == ".claude-plugin/plugin.json"
    assert unit.version.key == "version"
    assert unit.version.initial == "0.1.0"
    assert unit.version.current == "0.6.0"
    assert unit.version.baseline == "work-standards-v0.6.0"
    assert unit.contract is not None
    assert unit.contract.public == ["skills/*/SKILL.md", "agents/*.md", "hooks/*"]
    assert unit.check is not None
    assert unit.check.verify == "scripts/verify.sh"
    assert len(unit.depends_on) == 1
    assert unit.depends_on[0].unit == "shared"
    assert unit.depends_on[0].range == ">=0.2.0 <0.3"
    assert unit.depends_on[0].via == "implicit"
    assert unit.depends_on[0].note == "dev-workflow ⑧-1이 review-packet 스킬을 참조"
    assert [external.id for external in spec.externals] == ["llm-adapters"]
    assert spec.externals[0].ref == "git+https://.../libs-py@llm-adapters-v0.1.3"
    assert len(spec.implicit_rules) == 1
    assert spec.implicit_rules[0].name == "skill-ref"
    assert spec.implicit_rules[0].files == ["**/*.md", "**/hooks/**"]
    assert spec.implicit_rules[0].pattern == "(?P<unit>[a-z-]+):[a-z-]+"


def test_parse_spec_fills_default_conventions_when_section_absent() -> None:
    conventions = parse_spec(MINIMAL_TOML).conventions
    assert conventions.version_scheme == "semver"
    assert conventions.pre_1_0_breaking == "minor"
    assert conventions.tag_format == "{id}-v{version}"
    assert conventions.changelog == "CHANGELOG.md"
    assert conventions.commit_scope == "{id}"


def test_parse_spec_unknown_top_level_key_is_schema_error() -> None:
    text = MINIMAL_TOML.replace("schema = 1\n", "schema = 1\nbogus = 1\n", 1)
    assert "schema" in _parse_error_codes(text)


def test_parse_spec_unknown_unit_key_is_schema_error_at_units() -> None:
    text = MINIMAL_TOML.replace('path = "a"\n', 'path = "a"\nbogus = 1\n', 1)
    with pytest.raises(SpecError) as exc_info:
        parse_spec(text)
    schema_issues = [issue for issue in exc_info.value.issues if issue.code == "schema"]
    assert schema_issues
    # S2 경로면 pydantic의 loc("units[0].bogus"), 대체 경로면 loc="".
    assert all(issue.loc == "" or "units" in issue.loc for issue in schema_issues)


@pytest.mark.parametrize(
    "schema_line",
    ["schema = 2\n", 'schema = "1"\n', ""],
    ids=["two", "string-one", "missing"],
)
def test_parse_spec_schema_not_integer_one_is_schema_version(schema_line: str) -> None:
    text = MINIMAL_TOML.replace("schema = 1\n", schema_line, 1)
    assert "schema-version" in _parse_error_codes(text)


def test_parse_spec_toml_syntax_error_is_toml_syntax() -> None:
    text = MINIMAL_TOML.replace("[project]", "[project", 1)
    assert "toml-syntax" in _parse_error_codes(text)


# ── validate_spec: C5 표의 코드 13개 ──


def test_validate_spec_accepts_valid_spec_without_issues() -> None:
    spec = _spec(
        _unit(
            "ws",
            path="developer",
            kind="plugin",
            why="플러그인마다 배포·설치가 따로라서",
            version={
                "file": ".claude-plugin/plugin.json",
                "key": "version",
                "current": "0.6.0",
                "baseline": "ws-v0.6.0",
                "mirrors": [{"file": "package.json", "key": "version"}],
            },
            contract={"public": ["skills/*/SKILL.md"]},
            check={"verify": "scripts/verify.sh"},
            depends_on=[
                {"unit": "shared", "range": ">=0.2.0 <0.3", "via": "implicit", "note": "n"},
                {"unit": "ext", "range": ">=1.0", "via": "declared"},
            ],
        ),
        _unit("shared"),
        externals=[{"id": "ext", "ref": "git+https://x/y@ext-v1.0.0"}],
        implicit_rules=[
            {"name": "skill-ref", "files": ["**/*.md"], "pattern": "(?P<unit>[a-z-]+):[a-z-]+"}
        ],
    )
    assert validate_spec(spec) == []


@pytest.mark.parametrize("bad_id", ["Work", "-lead", "a b", "", "_x"])
def test_validate_spec_invalid_id(bad_id: str) -> None:
    # ^[a-z0-9][a-z0-9._-]*$
    _error_issues(_spec(_unit(bad_id, path="a")), "invalid-id")


def test_validate_spec_duplicate_id() -> None:
    _error_issues(_spec(_unit("a", path="a"), _unit("a", path="b")), "duplicate-id")


def test_validate_spec_duplicate_path_ignores_trailing_slash() -> None:
    _error_issues(_spec(_unit("a", path="x"), _unit("b", path="x/")), "duplicate-path")


@pytest.mark.parametrize(
    "fields",
    [
        {"path": "/abs"},
        {"path": "../x"},
        {"path": "a/../b"},
        {"version": {"file": "/abs/package.json"}},
        {"version": {"file": "../package.json"}},
    ],
    ids=["absolute-path", "parent-path", "parent-component", "absolute-file", "parent-file"],
)
def test_validate_spec_unsafe_path(fields: dict[str, object]) -> None:
    _error_issues(_spec(_unit("a", **fields)), "unsafe-path")


def test_validate_spec_unsupported_root() -> None:
    _error_issues(_spec(_unit("a"), project={"name": "repo", "root": "sub"}), "unsupported-root")


@pytest.mark.parametrize("version", [{}, {"file": "VERSION"}], ids=["no-file", "no-key"])
def test_validate_spec_missing_version_file_on_existing_unit(version: dict[str, object]) -> None:
    spec = _spec(_unit("a", version=version))
    _error_issues(spec, "missing-version-file")
    # existing 단위는 undecided(warning)가 아닙니다.
    assert _issues(spec, "undecided") == []


def test_validate_spec_undecided_is_the_only_warning() -> None:
    spec = _spec(_unit("a", status="planned", version={}))
    undecided = _issues(spec, "undecided")
    assert undecided, "planned 단위에 version.file이 없으면 undecided여야 합니다"
    assert all(issue.severity == "warning" for issue in undecided)
    # planned 단위는 missing-version-file(error)이 아닙니다.
    assert _issues(spec, "missing-version-file") == []


def test_validate_spec_unknown_unit() -> None:
    spec = _spec(_unit("a", depends_on=[{"unit": "nope", "via": "declared"}]))
    _error_issues(spec, "unknown-unit")


def test_validate_spec_dependency_on_external_id_has_no_issue() -> None:
    spec = _spec(
        _unit("a", depends_on=[{"unit": "ext", "range": ">=1.0", "via": "declared"}]),
        externals=[{"id": "ext", "ref": "git+https://x/y@ext-v1.0.0"}],
    )
    assert validate_spec(spec) == []


def test_validate_spec_self_dependency() -> None:
    spec = _spec(_unit("a", depends_on=[{"unit": "a", "via": "declared"}]))
    _error_issues(spec, "self-dependency")


def test_validate_spec_invalid_range() -> None:
    spec = _spec(
        _unit("a", depends_on=[{"unit": "b", "range": "^1.0", "via": "declared"}]),
        _unit("b"),
    )
    _error_issues(spec, "invalid-range")


@pytest.mark.parametrize("field", ["initial", "current"])
def test_validate_spec_invalid_version(field: str) -> None:
    version: dict[str, object] = {"file": "package.json", field: "not-a-version"}
    _error_issues(_spec(_unit("a", version=version)), "invalid-version")


def test_validate_spec_baseline_is_not_checked_as_version() -> None:
    # invalid-version은 initial·current만 봅니다. baseline은 태그·커밋도 됩니다.
    version: dict[str, object] = {"file": "package.json", "baseline": "not-a-version"}
    assert _issues(_spec(_unit("a", version=version)), "invalid-version") == []


@pytest.mark.parametrize("pattern", ["(", "[a-z]+"], ids=["not-compiled", "no-unit-group"])
def test_validate_spec_invalid_pattern(pattern: str) -> None:
    rule = {"name": "r", "files": ["**/*.md"], "pattern": pattern}
    _error_issues(_spec(_unit("a"), implicit_rules=[rule]), "invalid-pattern")


@pytest.mark.parametrize(
    "conventions",
    [{"tag_format": "{id}-v{version}-{extra}"}, {"commit_scope": "{name}"}],
    ids=["tag_format", "commit_scope"],
)
def test_validate_spec_invalid_template(conventions: dict[str, object]) -> None:
    _error_issues(_spec(_unit("a"), conventions=conventions), "invalid-template")


def test_validate_spec_commit_scope_without_placeholder_is_not_template_error() -> None:
    # {id} 밖의 자리 표시자가 "있을 때"만 invalid-template입니다.
    # {id}가 없다는 경고는 C11의 one-commit-one-unit이 냅니다.
    spec = _spec(_unit("a"), conventions={"commit_scope": "fix"})
    assert _issues(spec, "invalid-template") == []


# ── effective_key·effective_initial ──


@pytest.mark.parametrize(
    ("file", "key", "expected"),
    [
        ("package.json", None, "version"),
        (".claude-plugin/plugin.json", None, "version"),
        ("pyproject.toml", None, "project.version"),
        ("Cargo.toml", None, "package.version"),
        ("package.json", "v", "v"),
        ("VERSION", None, None),
    ],
)
def test_effective_key_uses_key_or_default_key(
    file: str, key: str | None, expected: str | None
) -> None:
    unit = Unit(id="a", path="a", version=VersionSpec(file=file, key=key))
    assert effective_key(unit) == expected


def test_effective_key_none_leads_to_missing_version_file() -> None:
    unit = Unit(id="a", path="a", version=VersionSpec(file="VERSION"))
    assert effective_key(unit) is None
    _error_issues(Spec(project=Project(name="repo"), units=[unit]), "missing-version-file")


@pytest.mark.parametrize(
    ("initial", "expected"),
    [("0.2.0", "0.2.0"), (None, "0.1.0")],
    ids=["initial", "default"],
)
def test_effective_initial_uses_initial_or_0_1_0(initial: str | None, expected: str) -> None:
    unit = Unit(id="a", path="a", status="planned", version=VersionSpec(initial=initial))
    assert effective_initial(unit) == expected


# ── rf.errors (C2) ──


@pytest.mark.parametrize(
    "exc_type",
    [
        SpecError,
        LevelsError,
        VersionFormatError,
        RangeSyntaxError,
        PrereleaseBumpError,
        ManifestParseError,
        GitError,
        CycleFoundError,
    ],
)
def test_every_release_flow_error_derives_from_base(exc_type: type[Exception]) -> None:
    assert issubclass(exc_type, ReleaseFlowError)


def test_git_unavailable_error_is_a_git_error() -> None:
    assert issubclass(GitUnavailableError, GitError)
    assert issubclass(GitUnavailableError, ReleaseFlowError)


def test_spec_error_carries_issues() -> None:
    issue = ValidationIssue(code="schema", loc="", message="m", severity="error")
    assert SpecError([issue]).issues == [issue]


def test_cycle_found_error_carries_nodes() -> None:
    assert CycleFoundError(nodes=("a", "b")).nodes == ("a", "b")


# ── rf.report (C3) ──


def test_open_question_unit_defaults_to_none() -> None:
    assert OpenQuestion(code="no-spec", message="명세 없음").unit is None


def test_severity_mapping_is_fixed_as_contract_comment() -> None:
    warn = {
        "level-needs-estimate",
        "level-needs-user",
        "estimate-ignored",
        "provider-level-pending",
        "prerelease-bump",
        "undecided",
        "no-spec",
        "version-key-missing",
        "external-version-unknown",
    }
    unverified = {
        "no-baseline",
        "manifest-unreadable",
        "git-unavailable",
        "new-mode",
        "rule-timeout",
    }
    severity = dict(report.SEVERITY)
    assert {code for code, value in severity.items() if value == "warn"} == warn
    assert {code for code, value in severity.items() if value == "unverified"} == unverified
    # QuestionCode 전체에 수준이 있어야 합니다.
    assert set(severity) == set(get_args(report.QuestionCode))


@pytest.mark.parametrize(
    ("model", "fields"),
    [
        (OpenQuestion, {"code": "bogus", "message": "m"}),
        (OpenQuestion, {"message": "m"}),
        (Mismatch, {"unit": "a", "field": "bogus", "authored": "1", "scanned": "2"}),
        (CheckResult, {"name": "bogus", "result": "pass", "detail": "d"}),
        (CheckResult, {"name": "provider-first", "result": "bogus", "detail": "d"}),
        (ValidationIssue, {"code": "c", "loc": "", "message": "m", "severity": "bogus"}),
        (ValidationIssue, {"code": "c", "loc": "", "message": "m"}),
    ],
    ids=[
        "question-code",
        "message-required",
        "mismatch-field",
        "check-name",
        "check-result",
        "issue-severity",
        "issue-severity-required",
    ],
)
def test_report_models_reject_values_outside_literals(
    model: type[BaseModel], fields: dict[str, object]
) -> None:
    with pytest.raises(ValidationError):
        model(**fields)


@pytest.mark.parametrize(
    ("model", "fields"),
    [
        (OpenQuestion, {"code": "no-spec", "message": "m"}),
        (Mismatch, {"unit": "a", "field": "version.current", "authored": "1", "scanned": "2"}),
        (CheckResult, {"name": "provider-first", "result": "pass", "detail": "d"}),
        (ValidationIssue, {"code": "c", "loc": "", "message": "m", "severity": "error"}),
    ],
    ids=["OpenQuestion", "Mismatch", "CheckResult", "ValidationIssue"],
)
def test_report_models_forbid_extra_fields(
    model: type[BaseModel], fields: dict[str, object]
) -> None:
    with pytest.raises(ValidationError):
        model(**fields, bogus=1)
