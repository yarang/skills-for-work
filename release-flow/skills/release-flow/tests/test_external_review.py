"""외부 검토(Antigravity) 지적 중 원본 대조로 채택한 네 결함의 재현(회귀) 테스트 (bugfix).

수정 전 코드에서 아래 결함들 때문에 실패(RED)해야 합니다. 기대 동작은 설계서 C4·C5·
C8·C11·C12·C13, 계약 보완 A18, 채택한 지적의 증상 설명에서 가져왔습니다. 각 절의
`대조` 테스트는 수정 뒤에도 그대로여야 하는 동작이라 지금 코드에서 통과합니다.

1. 버전 동등성: baseline 시점 `v0.2.2`와 현재 `0.2.2`는 PEP 440으로 같은 버전인데
   표기가 달라 「이미 올린 행」(basis fact, why "버전이 내려가거나 같음")으로 오판하고
   `changed-same-version` 경고를 놓칩니다 (C13 규칙 5, C11). baseline 시점 버전이
   PEP 440이 아니면 `unit_changes`가 그 문자열을 그대로 돌려주고, 그 값을 쓰는
   `build_plan`이 `VersionFormatError` 트레이스백을 냅니다 (A18).
2. externals id 검증: `validate_spec`이 `[[externals]]`의 id에 invalid-id·duplicate-id를
   내지 않습니다 (C5).
3. 추정 id: `infer_spec`이 `validate_spec`을 통과하지 못하거나 겹치는 id를 만듭니다 (C8).
4. 오류 메시지: key를 정할 수 없는 `missing-version-file`의 message가 뜻과 반대입니다 (C5).

CLI는 쓰지 않고 rf 모듈을 직접 부릅니다. git은 메모리로 답하는 가짜 `Git`(Protocol
구현)을 주입하고, 발견(`infer_spec`)만 tmp_path에 매니페스트 파일을 써서 봅니다. 임시
git 저장소가 필요한 테스트가 없어 tests/gitrepo.py는 쓰지 않습니다.

계약이 구체적 형태를 정하지 않은 값(infer_spec의 id 문자열, unverified·이슈의 message
가운데 결함 4가 겨냥한 문구 밖의 것)은 단언하지 않습니다.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest
from rf.checks import changed_same_version
from rf.gitq import Git
from rf.impact import UnitChange, unit_changes
from rf.plan import Level, LevelEntry, LevelsFile, Plan, Row, build_plan, exit_code
from rf.report import CheckResult, QuestionCode, ValidationIssue
from rf.scan import UnitFacts, infer_spec
from rf.spec import (
    Dependency,
    External,
    Project,
    Spec,
    Unit,
    VersionSpec,
    parse_spec,
    validate_spec,
)
from rf.versions import canonical

# ── 공용 도우미 ──


def _write(path: Path, text: str) -> None:
    """부모 디렉터리를 만들고 UTF-8로 씁니다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _issues(spec: Spec, code: str) -> list[ValidationIssue]:
    """`validate_spec` 결과에서 code에 해당하는 이슈만. plan 순서 그대로입니다."""
    return [issue for issue in validate_spec(spec) if issue.code == code]


def _row(plan: Plan, unit_id: str) -> Row:
    return next(row for row in plan.rows if row.id == unit_id)


def _checks(plan: Plan, name: str) -> list[CheckResult]:
    return [check for check in plan.checks if check.name == name]


def _asked(plan: Plan, *codes: QuestionCode) -> list[tuple[QuestionCode, str | None]]:
    """codes에 해당하는 질문의 (code, unit). plan 순서 그대로."""
    return [
        (question.code, question.unit) for question in plan.open_questions if question.code in codes
    ]


# ── 1. 버전 동등성 (C4, C11, C13 규칙 5, 계약 보완 A18) ──

PLUGIN_JSON = ".claude-plugin/plugin.json"
PUBLIC = "src/*.txt"  # 단위 u의 공개 계약(단위 기준 글롭)
CHANGE = "src/f.txt"  # baseline 뒤 바뀐 파일(단위 기준 상대)
SUMMARY = "변경 파일 1개: src/f.txt / 계약 일치 1개: src/f.txt"
NOT_A_VERSION = "not-a-version"
STALE = CheckResult(
    name="changed-same-version",
    result="warn",
    target="u",
    detail="코드가 바뀌었는데 버전이 그대로",
)
UNVERIFIED = ("changed-same-version", "unverified", "u")

# (baseline 시점 매니페스트 버전, 현재 매니페스트 버전). 첫째는 대조로 표기도 같습니다.
SAME_VERSION = [
    pytest.param("0.2.2", "0.2.2", id="identical"),
    pytest.param("v0.2.2", "0.2.2", id="v-prefix"),
    pytest.param("1.0.0-rc.1", "1.0.0rc1", id="rc-separator"),
]
LEVELS_U_PATCH = LevelsFile(levels={"u": LevelEntry(value="patch", basis="user", why="패치 수정")})


class FakeGit:
    """계약 C7의 Git을 흉내 냅니다. 저장소 없이 메모리로 답합니다."""

    def __init__(
        self,
        *,
        tags: Sequence[str],
        changes: Mapping[str, Sequence[str]],
        blobs: Mapping[tuple[str, str], str],
    ) -> None:
        """tags는 태그 목록. changes는 base rev → 그 rev 이후 바뀐 저장소 기준 경로.
        blobs는 (rev, 저장소 기준 파일 경로) → 그 rev의 파일 내용.
        """
        self._tags = sorted(tags)
        self._changes = {base: sorted(files) for base, files in changes.items()}
        self._blobs = dict(blobs)

    def head(self) -> str:
        return "b" * 40

    def tags(self) -> list[str]:
        return list(self._tags)

    def rev_exists(self, rev: str) -> bool:
        return True

    def changed_files(self, base: str, path: str) -> list[str]:
        files = self._changes.get(base, [])
        if path == ".":
            return list(files)
        prefix = path.rstrip("/") + "/"
        return [file for file in files if file.startswith(prefix)]

    def show(self, rev: str, file: str) -> str | None:
        return self._blobs.get((rev, file))

    def has_path(self, rev: str, path: str) -> bool:
        """A30. 이 파일의 단위는 baseline 시점부터 있었으므로 언제나 True입니다(루트 "."도 True).
        baseline에 없던 path가 필요한 테스트는 그때 이 가짜에 추가합니다."""
        return True

    def file_commits(self, path: str, limit: int) -> list[str]:
        """A42. 기존 테스트 동작을 유지하기 위해 기본은 빈 목록입니다."""
        return []

    def is_shallow(self) -> bool:
        """A42. 기존 테스트 동작을 유지하기 위해 기본은 False입니다."""
        return False


def _git(fake: FakeGit) -> Git:
    """FakeGit이 Git Protocol을 만족하는지 mypy가 확인하도록 합니다."""
    git: Git = fake
    return git


def _manifest(version: str) -> str:
    """단위 u의 plugin.json 내용."""
    return json.dumps({"name": "u", "version": version}, indent=2) + "\n"


def _tag(version: str) -> str:
    """conventions.tag_format 기본값 `{id}-v{version}`으로 만든 단위 u의 태그."""
    return f"u-v{version}"


def _spec_toml(tag: str) -> str:
    """단위 u 하나짜리 명세 TOML. plugin.json이 정본이고 baseline은 tag입니다."""
    return "\n".join(
        [
            "schema = 1",
            "",
            "[project]",
            'name = "repo"',
            "",
            "[[units]]",
            'id = "u"',
            'path = "u"',
            "  [units.version]",
            f'  file = "{PLUGIN_JSON}"',
            f'  baseline = "{tag}"',
            "  [units.contract]",
            f'  public = ["{PUBLIC}"]',
            "",
        ]
    )


def _fake_git(current: str, at_baseline: str) -> FakeGit:
    """단위 u의 태그 `u-v<current>` 뒤로 src/f.txt가 바뀐 저장소.

    태그 시점의 매니페스트 버전은 at_baseline입니다.
    """
    tag = _tag(current)
    return FakeGit(
        tags=[tag],
        changes={tag: [f"u/{CHANGE}"]},
        blobs={(tag, f"u/{PLUGIN_JSON}"): _manifest(at_baseline)},
    )


def _changes(current: str, at_baseline: str) -> dict[str, UnitChange]:
    """그 저장소에서 `unit_changes`가 모은 단위별 변경."""
    changes, _ = unit_changes(
        parse_spec(_spec_toml(_tag(current))), _git(_fake_git(current, at_baseline))
    )
    return changes


def _plan(
    tmp_path: Path, current: str, at_baseline: str, *, levels: LevelsFile | None = None
) -> Plan:
    """단위 u의 현재 버전이 current이고 태그 시점 버전이 at_baseline인 저장소의 계획."""
    repo = tmp_path / "repo"
    _write(repo / "u" / PLUGIN_JSON, _manifest(current))
    return build_plan(
        repo, _spec_toml(_tag(current)), "stdin", levels, _git(_fake_git(current, at_baseline))
    )


def _facts(current: str) -> UnitFacts:
    return UnitFacts(current=current, mirror_values=(), package_name="u")


@pytest.mark.parametrize(("at_baseline", "current"), SAME_VERSION)
def test_baseline_and_current_spellings_are_the_same_pep_440_version(
    at_baseline: str, current: str
) -> None:
    """재현 입력의 전제(C4): 세 쌍 모두 `canonical`로 같은 버전입니다. 지금 코드에서 통과합니다."""
    assert canonical(at_baseline) == canonical(current)


@pytest.mark.parametrize(("at_baseline", "current"), SAME_VERSION)
def test_changed_same_version_warns_when_baseline_and_current_are_the_same_version_spelled_differently(
    at_baseline: str, current: str
) -> None:
    """결함 1·C11: `unit_changes`가 읽은 baseline 시점 버전과 현재 버전이 표기만 다르고
    PEP 440으로 같으면 `changed_same_version`은 warn "코드가 바뀌었는데 버전이 그대로"입니다.
    수정 전에는 문자열을 그대로 비교해 다른 버전으로 보고 pass 한 건을 냈습니다."""
    changes = _changes(current, at_baseline)

    results = changed_same_version(changes, {"u": _facts(current)})

    assert results == [STALE]


@pytest.mark.parametrize(("at_baseline", "current"), SAME_VERSION)
def test_build_plan_treats_same_version_spelled_differently_as_undecided_change_row(
    tmp_path: Path, at_baseline: str, current: str
) -> None:
    """결함 1·C13 규칙 5: baseline 시점 버전과 현재 버전이 같으면 「이미 올린 행」이 아니라
    일반 변경 행입니다. levels가 없으니 수준 미정(level.value None, basis estimate,
    why는 summary), from은 현재 버전, to·tag는 None이고 `level-needs-estimate` 질문이
    남습니다(계약 일치 있음). `changed-same-version`은 warn입니다.

    수정 전에는 from="v0.2.2", to="0.2.2", basis fact, why "버전이 내려가거나 같음"인
    올린 행이었고 changed-same-version은 pass였습니다."""
    plan = _plan(tmp_path, current, at_baseline)

    row = _row(plan, "u")
    assert row.level == Level(value=None, basis="estimate", why=SUMMARY)
    assert (row.from_version, row.to_version, row.tag) == (current, None, None)
    assert _asked(plan, "level-needs-estimate") == [("level-needs-estimate", "u")]
    assert _checks(plan, "changed-same-version") == [STALE]


def test_build_plan_applies_levels_when_versions_differ_only_by_spelling(tmp_path: Path) -> None:
    """결함 1·C12: `v0.2.2` → `0.2.2`도 수준 미정인 변경 행이므로 levels(u: patch,
    사용자)가 적용됩니다: to는 bump("0.2.2", "patch") = "0.2.3". 수정 전에는 올린
    fact 행으로 보고 levels를 거절했습니다(LevelsError)."""
    plan = _plan(tmp_path, "0.2.2", "v0.2.2", levels=LEVELS_U_PATCH)

    row = _row(plan, "u")
    assert (row.from_version, row.to_version) == ("0.2.2", "0.2.3")
    assert (row.level.value, row.level.basis) == ("patch", "user")
    assert _checks(plan, "changed-same-version") == [STALE]


def test_build_plan_asks_for_the_level_when_the_same_rc_version_differs_only_by_spelling(
    tmp_path: Path,
) -> None:
    """결함 1·C13 규칙 5: `1.0.0-rc.1` → `1.0.0rc1`도 수준 미정인 변경 행입니다. 사전
    릴리스라 levels(patch)로는 to를 정하지 못하고 `prerelease-bump` 질문을 남깁니다."""
    plan = _plan(tmp_path, "1.0.0rc1", "1.0.0-rc.1", levels=LEVELS_U_PATCH)

    row = _row(plan, "u")
    assert (row.to_version, row.tag) == (None, None)
    assert _asked(plan, "prerelease-bump") == [("prerelease-bump", "u")]
    assert _checks(plan, "changed-same-version") == [STALE]


def test_build_plan_keeps_fact_row_when_the_version_really_bumped(tmp_path: Path) -> None:
    """결함 1의 대조: `v0.2.2` → `0.3.0`은 정규화해도 다른 버전이므로 이미 올린 행입니다
    (C13 규칙 5: to는 현재 버전, basis fact) changed-same-version은 pass 한 건입니다."""
    plan = _plan(tmp_path, "0.3.0", "v0.2.2")

    row = _row(plan, "u")
    assert row.to_version == "0.3.0"
    assert (row.level.value, row.level.basis) == ("minor", "fact")
    assert [(check.name, check.result) for check in _checks(plan, "changed-same-version")] == [
        ("changed-same-version", "pass")
    ]


def test_unit_changes_gives_none_baseline_version_when_it_is_not_a_pep_440_version() -> None:
    """결함 1·A18: baseline 시점 매니페스트 버전이 PEP 440으로 읽히지 않으면
    `unit_changes`는 그 단위의 `baseline_version`을 None으로 둡니다. 변경 파일은
    그대로입니다. 수정 전에는 읽은 문자열 `not-a-version`을 그대로 돌려주었고, 그 값을
    쓰는 `build_plan`에서 트레이스백이 났습니다."""
    changes, questions = unit_changes(
        parse_spec(_spec_toml(_tag("0.2.2"))), _git(_fake_git("0.2.2", NOT_A_VERSION))
    )

    assert questions == []
    assert changes["u"].baseline_version is None
    assert changes["u"].changed_files == (CHANGE,)


def test_changed_same_version_is_unverified_when_baseline_version_is_not_pep_440() -> None:
    """결함 1·C11: baseline_version이 None이면 changed-same-version은 unverified입니다.
    수정 전에는 baseline_version이 `not-a-version` 그대로여서 현재 버전 `0.2.2`과 다른
    버전으로 보고 pass 한 건을 냈습니다."""
    changes = _changes("0.2.2", NOT_A_VERSION)

    results = changed_same_version(changes, {"u": _facts("0.2.2")})

    assert [(result.name, result.result, result.target) for result in results] == [UNVERIFIED]


def test_build_plan_is_unverified_instead_of_a_traceback_when_baseline_version_is_not_pep_440(
    tmp_path: Path,
) -> None:
    """결함 1·A18·C13 규칙 5·11: baseline 시점 버전을 읽을 수 없어도 계획은 예외 없이
    나옵니다. 그 단위는 수준 미정인 변경 행이고(baseline_version이 없으니 올린 행이
    아님), changed-same-version unverified 때문에 판정은 unverified(종료 3)입니다."""
    plan = _plan(tmp_path, "0.2.2", NOT_A_VERSION)

    assert _row(plan, "u").level == Level(value=None, basis="estimate", why=SUMMARY)
    unverified = [
        (check.name, check.result, check.target) for check in _checks(plan, "changed-same-version")
    ]
    assert unverified == [UNVERIFIED]
    assert (plan.verdict, exit_code(plan)) == ("unverified", 3)


# ── 2. externals id 검증 (C5) ──


def _unit(
    unit_id: str,
    *,
    path: str | None = None,
    file: str | None = "package.json",
    key: str | None = None,
    depends_on: list[Dependency] | None = None,
) -> Unit:
    """existing 단위. path는 id와 같고, version.file·key는 주어진 대로입니다."""
    return Unit(
        id=unit_id,
        path=path if path is not None else unit_id,
        version=VersionSpec(file=file, key=key),
        depends_on=depends_on or [],
    )


def _spec(*units: Unit, externals: Sequence[External] | None = None) -> Spec:
    return Spec(project=Project(name="repo"), units=list(units), externals=list(externals or []))


def _external(external_id: str) -> External:
    return External(id=external_id, ref="git+https://example.com/o/r@ext-v1.0.0")


BAD_EXTERNAL_IDS = ["A b", "Work", "-lead", "_ext", ""]


@pytest.mark.parametrize("bad_id", BAD_EXTERNAL_IDS)
def test_validate_spec_reports_invalid_external_id(bad_id: str) -> None:
    """결함 2·C5: externals id가 `^[a-z0-9][a-z0-9._-]*$`에 맞지 않으면 invalid-id(error)이고
    loc는 `externals[i].id`입니다. 수정 전에는 이슈가 0건이었습니다."""
    issues = _issues(_spec(_unit("a"), externals=[_external(bad_id)]), "invalid-id")

    assert [(issue.code, issue.loc, issue.severity) for issue in issues] == [
        ("invalid-id", "externals[0].id", "error")
    ]


def test_validate_spec_reports_duplicate_external_ids_with_the_unit_id_rule() -> None:
    """결함 2·C5: externals 둘이 같은 id면 duplicate-id(error)입니다. loc는 units의
    duplicate-id와 같은 규칙으로 `externals[i].id`를 가리킵니다. 수정 전에는 이슈가 0건이었습니다."""
    unit_locs = [
        issue.loc
        for issue in _issues(_spec(_unit("dup", path="x"), _unit("dup", path="y")), "duplicate-id")
    ]
    assert unit_locs, "units의 duplicate-id 규칙이 있어야 externals와 비교할 수 있습니다"

    issues = _issues(
        _spec(_unit("a"), externals=[_external("dup"), _external("dup")]), "duplicate-id"
    )

    assert [issue.loc for issue in issues] == [
        loc.replace("units", "externals", 1) for loc in unit_locs
    ]
    assert issues[0].loc == "externals[0].id"
    assert all(issue.severity == "error" for issue in issues)


def test_validate_spec_reports_external_id_equal_to_a_unit_id() -> None:
    """결함 2·C5: externals id가 어떤 `units[].id`와 같아도 duplicate-id(error)입니다.
    loc는 `externals[i].id`입니다. 수정 전에는 이슈가 0건이었습니다."""
    issues = _issues(_spec(_unit("a"), externals=[_external("a")]), "duplicate-id")

    assert "externals[0].id" in [issue.loc for issue in issues]
    assert all(issue.severity == "error" for issue in issues)


def test_validate_spec_keeps_accepting_valid_and_distinct_externals() -> None:
    """결함 2의 대조: 규칙에 맞고 서로 다른 externals id는 invalid-id·duplicate-id가 아닙니다."""
    spec = _spec(
        _unit("a"),
        externals=[_external("ext"), _external("other.ext-2"), _external("9lives")],
    )

    assert _issues(spec, "invalid-id") == []
    assert _issues(spec, "duplicate-id") == []


def test_validate_spec_keeps_accepting_a_dependency_on_an_external() -> None:
    """결함 2의 대조: externals id를 가리키는 의존은 unknown-unit도 duplicate-id도 아닙니다 (C5)."""
    dependency = Dependency(unit="ext", range=">=1.0", via="declared")
    spec = _spec(_unit("a", depends_on=[dependency]), externals=[_external("ext")])

    assert validate_spec(spec) == []


# ── 3. 추정 id (C8, C5) ──


def _package(name: str) -> str:
    """name과 version만 든 package.json."""
    return json.dumps({"name": name, "version": "0.1.0"}, indent=2) + "\n"


def _infer(tmp_path: Path, names: Mapping[str, str]) -> Spec:
    """디렉터리마다 `<디렉터리>/package.json`(name은 names의 값)을 쓴 저장소에서 추정한 명세."""
    repo = tmp_path / "repo"
    for directory, name in names.items():
        _write(repo / directory / "package.json", _package(name))
    spec, _ = infer_spec(repo)
    assert spec is not None, "단위를 하나도 찾지 못했습니다"
    return spec


INFERRED_INPUTS = [
    # 디렉터리 → package.json의 name
    pytest.param({"a": "_private", "b": "-pkg"}, id="leading-separator"),
    pytest.param({"a": "x", "b": "_x"}, id="leading-separator-collides-after-stripping"),
    pytest.param({"My App": "dup", "Your App": "dup"}, id="name-collision-falls-back-to-path"),
    pytest.param({"My App": ""}, id="empty-name-falls-back-to-path"),
    pytest.param({"a": "b", "b": ""}, id="path-fallback-hits-a-taken-id"),
]


@pytest.mark.parametrize("names", INFERRED_INPUTS)
def test_infer_spec_always_produces_ids_that_are_valid_and_unique(
    tmp_path: Path, names: Mapping[str, str]
) -> None:
    """결함 3·C8·C5: `infer_spec`이 만든 id는 `validate_spec`을 통과해야 하고(invalid-id
    없음) 서로 달라야 합니다(duplicate-id 없음).

    - 이름이 `_private`·`-pkg`처럼 구분자로 시작하면 id의 첫 글자 규칙에 어긋납니다.
    - 이름이 겹치거나 비어서 path로 만들 때 디렉터리 이름에 대문자·공백이 있으면(`My App`)
      어긋납니다.
    - path로 만든 id가 다른 단위가 이미 쓴 id와 겹칩니다.
    수정 전에는 이 입력들에서 invalid-id 또는 duplicate-id가 남았습니다."""
    spec = _infer(tmp_path, names)
    ids = [unit.id for unit in spec.units]

    assert {unit.path for unit in spec.units} == set(names)  # 디렉터리마다 단위 하나
    assert _issues(spec, "invalid-id") == [], f"invalid-id인 id가 있습니다: {ids}"
    assert _issues(spec, "duplicate-id") == [], f"겹치는 id가 있습니다: {ids}"


def test_infer_spec_keeps_name_based_ids_for_valid_names(tmp_path: Path) -> None:
    """결함 3의 대조: 이름으로 만든 id가 유효하고 겹치지 않으면 그대로 둡니다 (C8)."""
    spec = _infer(tmp_path, {"a": "alpha", "b": "Beta-pkg"})

    assert {unit.id for unit in spec.units} == {"alpha", "beta-pkg"}


# ── 4. missing-version-file 오류 메시지 (C5) ──

UNKNOWN_VERSION_FILES = ["VERSION", "version.txt", "sub/manifest.yaml"]


@pytest.mark.parametrize("file", UNKNOWN_VERSION_FILES)
def test_missing_version_file_message_says_the_file_is_not_a_known_manifest(file: str) -> None:
    """결함 4·C5: existing 단위의 version.file이 4종 밖의 파일이고 key가 없으면
    `effective_key`가 None이므로 missing-version-file(error)입니다. key를 정할 수
    없는 이유를 말하므로 message는 "알려진 매니페스트가 아닙니다"처럼 부정이어야 합니다.
    수정 전에는 "알려진 매니페스트입니다"라고 긍정으로 적혀 있었습니다."""
    issues = _issues(_spec(_unit("a", file=file)), "missing-version-file")

    assert [issue.severity for issue in issues] == ["error"]
    assert "알려진 매니페스트입니다" not in issues[0].message, issues[0].message
    assert "아닙니다" in issues[0].message, issues[0].message


@pytest.mark.parametrize(
    ("file", "key"),
    [
        pytest.param("package.json", None, id="known-file-default-key"),
        pytest.param("pyproject.toml", None, id="known-file-dotted-key"),
        pytest.param("VERSION", "version", id="unknown-file-with-key"),
    ],
)
def test_validate_spec_keeps_accepting_a_unit_whose_version_key_is_known(
    file: str, key: str | None
) -> None:
    """결함 4의 대조: 4종의 파일은 key가 없어도 기본 키가 있고, 4종 밖이라도 key를 적었으면
    key를 정할 수 있으므로 missing-version-file이 아닙니다 (C5)."""
    assert _issues(_spec(_unit("a", file=file, key=key)), "missing-version-file") == []


def test_validate_spec_keeps_requiring_a_version_file_on_an_existing_unit() -> None:
    """결함 4의 대조: existing 단위에 version.file이 없으면 여전히 missing-version-file(error)입니다 (C5)."""
    issues = _issues(_spec(_unit("a", file=None)), "missing-version-file")

    assert [issue.severity for issue in issues] == ["error"]
