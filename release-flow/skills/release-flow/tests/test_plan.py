"""rf.plan 인수 테스트 (설계서 C12, C13, 인수 조건 행 5).

명세는 TOML 문자열로, 저장소는 tmp_path에 매니페스트 파일만 써서, git은 가짜
`Git`(Protocol 구현)을 주입합니다. 기대값은 계약(C12 표, C13 규칙 1~13, 인수
조건 행 5)에서 손으로 도출한 리터럴이고 질문은 C3대로 code와 unit으로 대조합니다.
계약이 정하지 않은 값(질문의 message, pass의 detail, 이미 올린 행의 why)은 단언하지
않습니다. CLI·PEP 723·lock 인수 조건은 후반(tests/test_cli.py)에 있습니다.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Literal

import pytest
from rf.errors import LevelsError, ReleaseFlowError, SpecError
from rf.gitq import Git
from rf.plan import (
    Level,
    LevelEntry,
    LevelsFile,
    Plan,
    RangeUpdate,
    Row,
    Structure,
    StructureDep,
    StructureUnit,
    Unchanged,
    build_plan,
    dump_plan,
    exit_code,
    load_plan,
    parse_levels,
    run_validate,
)
from rf.report import CheckName, CheckResult, Mismatch, QuestionCode

HEAD_SHA = "b" * 40
PLUGIN_JSON = ".claude-plugin/plugin.json"
SHARED_TAG = "shared-v0.2.2"
WS_TAG = "work-standards-v0.6.0"
WS_RANGE = ">=0.2.0 <0.3"
SKILL_CHANGE = "shared/skills/x/SKILL.md"
SKILL_REL = "skills/x/SKILL.md"
SKILL_SUMMARY = "변경 파일 1개: skills/x/SKILL.md / 계약 일치 1개: skills/x/SKILL.md"
LEVEL_WHY = "SKILL.md 공개 절차 추가"
UNCHANGED_REASON = "baseline 이후 변경 없음"
FIXTURES = ["plan-existing-warn.json", "plan-new.json", "plan-block.json"]
CHECK_NAMES: tuple[CheckName, ...] = (
    "provider-first",
    "consumer-range",
    "single-source",
    "one-commit-one-unit",
    "changed-same-version",
)
# dump_plan이 적어야 할 키의 선언 순서(C13).
_PLAN_KEYS = (
    "schema",
    "mode",
    "spec_source",
    "head",
    "verdict",
    "rows",
    "checks",
    "mismatches",
    "unchanged",
    "open_questions",
    "structure",
)
_ROW_KEYS = (
    "row",
    "id",
    "path",
    "kind",
    "depends_on_rows",
    "layer",
    "from",
    "to",
    "level",
    "tag",
    "changelog",
    "verify",
    "changed_files",
    "range_updates",
)
LevelValue = Literal["major", "minor", "patch"]
Basis = Literal["estimate", "user"]
Status = Literal["existing", "planned"]
Verdict = Literal["pass", "warn", "unverified", "block"]
ExitCode = Literal[0, 1, 3, 4]


class FakeGit:
    """계약 C7의 Git을 흉내 냅니다. 저장소 없이 메모리로 답합니다."""

    def __init__(
        self,
        *,
        tags: Sequence[str] = (SHARED_TAG, WS_TAG),
        changes: Mapping[str, Sequence[str]] | None = None,
        versions: Mapping[tuple[str, str], str] | None = None,
    ) -> None:
        """tags는 태그 목록. changes는 base rev → 그 rev 이후 바뀐 저장소 기준 경로.

        versions는 (단위 path, rev) → 그 rev의 `<path>/.claude-plugin/plugin.json`에
        적힌 version. 주지 않으면 shared는 SHARED_TAG 뒤로 skills/x/SKILL.md가
        바뀌었고 시점 버전은 0.2.2, work-standards는 바뀌지 않았고 0.6.0입니다.
        """
        self._tags = sorted(tags)
        default_changes = {SHARED_TAG: [SKILL_CHANGE]}
        self._changes = {
            base: sorted(files)
            for base, files in (default_changes if changes is None else changes).items()
        }
        default_versions = {("shared", SHARED_TAG): "0.2.2", ("developer", WS_TAG): "0.6.0"}
        self._blobs = {
            (rev, _manifest_file(path)): _plugin_json("unit", version)
            for (path, rev), version in (default_versions if versions is None else versions).items()
        }

    def head(self) -> str:
        return HEAD_SHA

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
        파일을 알지 못하는 단위(예: 태그만 있는 단위)도 있는 것으로 둡니다. baseline에 없던 path가
        필요한 테스트는 그때 이 가짜에 추가합니다."""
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


# ── 입력 만들기 ──


def _manifest_file(path: str) -> str:
    """단위 path의 plugin.json 저장소 기준 경로."""
    return PLUGIN_JSON if path == "." else f"{path}/{PLUGIN_JSON}"


def _plugin_json(name: str, version: str) -> str:
    return json.dumps({"name": name, "version": version}, indent=2) + "\n"


_DEFAULT_MANIFESTS = {  # shared 0.2.2와 developer(work-standards) 0.6.0
    _manifest_file("shared"): _plugin_json("shared", "0.2.2"),
    _manifest_file("developer"): _plugin_json("work-standards", "0.6.0"),
}


def _repo(root: Path, manifests: Mapping[str, str] | None = None) -> Path:
    """tmp_path 아래에 매니페스트 파일만 쓴 저장소. manifests가 주어지면 그것만 씁니다."""
    for rel, text in (_DEFAULT_MANIFESTS if manifests is None else manifests).items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return root


def _spec_text(*units: str) -> str:
    """project와 conventions 기본값을 가진 명세 TOML. units는 `[[units]]` 표 조각."""
    return 'schema = 1\n\n[project]\nname = "skills-for-work"\n' + "\n".join(units)


def _unit_toml(
    unit_id: str,
    path: str,
    *,
    file: str | None = PLUGIN_JSON,
    status: Status | None = None,
    baseline: str | None = None,
    initial: str | None = None,
    current: str | None = None,
    public: list[str] | None = None,
    verify: str | None = None,
    why: str | None = None,
    depends_on: Sequence[tuple[str, str | None]] = (),
) -> str:
    """`[[units]]` 표 하나. 주지 않은 선택 필드는 적지 않습니다. 의존은 implicit입니다.

    `[units.version]`은 필수 표입니다(C5 `Unit.version`에 기본값이 없음). version 필드가
    하나도 없어도 빈 표를 써서, `file=None`이 "version 표는 있고 file이 없음"(planned면
    `undecided`)이 되게 합니다. 표를 빼면 `SpecError[schema]`가 납니다.
    """
    lines = [f'\n[[units]]\nid = "{unit_id}"\npath = "{path}"']
    for key, value in (("status", status), ("why", why)):
        if value is not None:
            lines.append(f'{key} = "{value}"')
    version = [
        f'{key} = "{value}"'
        for key, value in (
            ("file", file),
            ("initial", initial),
            ("current", current),
            ("baseline", baseline),
        )
        if value is not None
    ]
    lines.append("  [units.version]")
    lines.extend(f"  {line}" for line in version)
    if public is not None:
        globs = ", ".join(json.dumps(glob) for glob in public)
        lines.append(f"  [units.contract]\n  public = [{globs}]")
    if verify is not None:
        lines.append(f'  [units.check]\n  verify = "{verify}"')
    for provider, range_text in depends_on:
        entry = f'  [[units.depends_on]]\n  unit = "{provider}"\n'
        if range_text is not None:
            entry += f'  range = "{range_text}"\n'
        lines.append(entry + '  via = "implicit"')
    return "\n".join(lines)


def _shared(
    *,
    contract: bool = True,
    public: list[str] | None = None,
    baseline: str | None = None,
    depends_on: Sequence[tuple[str, str | None]] = (),
) -> str:
    """shared 단위 조각. public이 그 계약, 없으면 contract에 따라 SKILL.md 계약 또는 계약 없음."""
    globs = public if public is not None else (["skills/*/SKILL.md"] if contract else None)
    return _unit_toml(
        "shared",
        "shared",
        public=globs,
        verify="scripts/verify.sh",
        baseline=baseline,
        depends_on=depends_on,
    )


def _ws(range_text: str | None = WS_RANGE) -> str:
    """work-standards 단위 조각. shared에 의존합니다."""
    return _unit_toml("work-standards", "developer", depends_on=[("shared", range_text)])


SPEC_TEXT = _spec_text(_shared(), _ws())


def _entry(value: LevelValue = "minor", basis: Basis = "estimate") -> LevelEntry:
    return LevelEntry(value=value, basis=basis, why=LEVEL_WHY)


def _levels(value: LevelValue = "minor", basis: Basis = "estimate") -> LevelsFile:
    """shared 하나에 대한 levels."""
    return LevelsFile(levels={"shared": _entry(value, basis)})


def _plan(
    root: Path,
    levels: LevelsFile | None = None,
    *,
    spec: str | None = SPEC_TEXT,
    manifests: Mapping[str, str] | None = None,
    git: FakeGit | None = None,
    no_git: bool = False,
    source: str = "release-flow.toml",
) -> Plan:
    """저장소(기본 또는 manifests만)에 명세·levels·가짜 git을 주어 계획합니다.

    git을 주지 않으면 기본 FakeGit입니다. no_git이면 git 없이 돕니다(C13 규칙 3).
    """
    return build_plan(
        _repo(root, manifests),
        spec,
        source,
        levels,
        None if no_git else _git(git if git is not None else FakeGit()),
    )


def _already_bumped(root: Path, levels: LevelsFile | None = None) -> Plan:
    """shared가 이미 0.3.0으로 올린 저장소. baseline은 저작 태그, 그 시점 버전은 0.2.2."""
    return _plan(
        root,
        levels,
        spec=_spec_text(_shared(baseline=SHARED_TAG), _ws()),
        manifests={
            _manifest_file("shared"): _plugin_json("shared", "0.3.0"),
            _manifest_file("developer"): _plugin_json("work-standards", "0.6.0"),
        },
        git=FakeGit(versions={("shared", SHARED_TAG): "0.2.2", ("developer", WS_TAG): "0.6.0"}),
    )


_ROW_TEXT = {  # kind가 RowKind 밖인 행 하나
    "row": 1,
    "id": "shared",
    "path": "shared",
    "kind": "수정",
    "depends_on_rows": [],
    "layer": 1,
    "from": None,
    "to": None,
    "level": {"value": None, "basis": "estimate", "why": "w"},
    "tag": None,
    "changelog": "c",
    "verify": None,
    "changed_files": [],
    "range_updates": [],
}
_ENTRY = {"value": "minor", "basis": "estimate", "why": "w"}


def _plan_text(**overrides: object) -> str:
    """가장 작은 existing plan.json. 최상위 필드를 overrides로 바꿉니다."""
    return json.dumps(
        {
            "schema": 1,
            "mode": "existing",
            "spec_source": "none",
            "head": None,
            "verdict": "pass",
            "rows": [],
            "checks": [],
            "mismatches": [],
            "unchanged": [],
            "open_questions": [],
            "structure": None,
            **overrides,
        }
    )


def _plan_text_without(*fields: str) -> str:
    """가장 작은 existing plan.json에서 fields의 최상위 키를 뺀 문서."""
    document: dict[str, object] = json.loads(_plan_text())
    return json.dumps({key: value for key, value in document.items() if key not in fields})


def _levels_text(entry: object, **top: object) -> str:
    """shared 항목 하나를 가진 levels.json. top의 키는 최상위 키를 덮어씁니다."""
    return json.dumps({"schema": 1, "levels": {"shared": entry}, **top})


# ── 결과 읽기 ──


def _fixture(name: str) -> str:
    return (Path(__file__).parent / "fixtures" / name).read_text(encoding="utf-8")


def _loaded(name: str) -> Plan:
    return load_plan(_fixture(name))


def _row(plan: Plan, unit_id: str) -> Row:
    return next(row for row in plan.rows if row.id == unit_id)


def _checks(plan: Plan, name: CheckName) -> list[CheckResult]:
    return [check for check in plan.checks if check.name == name]


def _asked(plan: Plan, *codes: QuestionCode) -> list[tuple[QuestionCode, str | None]]:
    """codes에 해당하는 질문의 (code, unit). plan 순서 그대로."""
    return [
        (question.code, question.unit) for question in plan.open_questions if question.code in codes
    ]


# ── build_plan: levels 없음 ──


def test_build_plan_without_levels_leaves_changed_row_undecided(tmp_path: Path) -> None:
    # 인수 조건: shared 변경(계약 일치), ws가 shared에 의존(>=0.2.0 <0.3), levels 없음.
    # rows는 shared 하나: kind="변경", level.value is None, basis=="estimate", why는 summary.
    plan = _plan(tmp_path)

    assert [(row.row, row.id, row.kind, row.layer) for row in plan.rows] == [
        (1, "shared", "변경", 1)
    ]
    row = plan.rows[0]
    assert row.level == Level(value=None, basis="estimate", why=SKILL_SUMMARY)
    assert (row.to_version, row.tag) == (None, None)
    assert row.changed_files == [SKILL_REL]
    assert _asked(plan, "level-needs-estimate") == [("level-needs-estimate", "shared")]


def test_build_plan_without_levels_is_warn_with_exit_code_1(tmp_path: Path) -> None:
    # 인수 조건: verdict=="warn", exit_code==1.
    plan = _plan(tmp_path)

    assert plan.verdict == "warn"
    assert exit_code(plan) == 1


def test_build_plan_without_levels_defers_consumer_range(tmp_path: Path) -> None:
    # 인수 조건: consumer-range에 "제공자 수준 미정" warn. 대상은 "<소비자>→<제공자>"(C11).
    plan = _plan(tmp_path)

    checks = _checks(plan, "consumer-range")
    assert [(check.result, check.target, check.detail) for check in checks] == [
        ("warn", "work-standards→shared", "제공자 수준 미정")
    ]


def test_build_plan_consumer_without_change_is_unchanged(tmp_path: Path) -> None:
    # ws는 행이 아니고 「변경 없음」에 담깁니다. 제공자가 오르지 않았으니 이유만 있습니다.
    plan = _plan(tmp_path)

    assert plan.unchanged == [Unchanged(id="work-standards", reason=UNCHANGED_REASON)]


# ── build_plan: levels 적용과 전이 ──


def test_build_plan_estimate_level_bumps_changed_row(tmp_path: Path) -> None:
    # 인수 조건: row1 shared 0.2.2→0.3.0, tag shared-v0.3.0, changelog shared/CHANGELOG.md.
    plan = _plan(tmp_path, _levels())

    row = _row(plan, "shared")
    assert (row.row, row.kind, row.from_version, row.to_version) == (1, "변경", "0.2.2", "0.3.0")
    assert (row.tag, row.changelog, row.verify) == (
        "shared-v0.3.0",
        "shared/CHANGELOG.md",
        "scripts/verify.sh",
    )
    assert row.level == Level(value="minor", basis="estimate", why=LEVEL_WHY)
    assert (row.depends_on_rows, row.layer, row.range_updates) == ([], 1, [])
    assert _asked(plan, "level-needs-estimate") == []


def test_build_plan_broken_consumer_range_creates_transfer_row(tmp_path: Path) -> None:
    # 인수 조건: row2 ws kind="전이", 0.6.0→0.6.1, level={"patch","fact",...},
    # depends_on_rows==[1], layer==2, range_updates[0].provider=="shared".
    plan = _plan(tmp_path, _levels())

    assert [row.row for row in plan.rows] == [1, 2]
    row = _row(plan, "work-standards")
    assert row.kind == "전이"
    assert (row.from_version, row.to_version) == ("0.6.0", "0.6.1")
    assert row.level == Level(
        value="patch", basis="fact", why="shared 0.3.0가 범위 >=0.2.0 <0.3 밖"
    )
    assert (row.depends_on_rows, row.layer) == ([1], 2)
    assert row.range_updates == [
        RangeUpdate(provider="shared", range=WS_RANGE, provider_to="0.3.0")
    ]


contract_less = pytest.mark.parametrize(
    ("contract", "public"),
    [(False, None), (True, ["docs/**/*.md"])],
    ids=["no-contract", "no-matching-file"],
)


@contract_less
def test_build_plan_estimate_level_is_ignored_without_contract_match(
    tmp_path: Path, contract: bool, public: list[str] | None
) -> None:
    # 인수 조건: 계약이 없는 변경 행에 basis estimate → 수준은 그대로 None, estimate-ignored 질문.
    # 계약이 없으니 사람에게 묻는 level-needs-user 질문도 남습니다(D8).
    plan = _plan(
        tmp_path, _levels(), spec=_spec_text(_shared(contract=contract, public=public), _ws())
    )

    assert _row(plan, "shared").level.value is None
    assert _row(plan, "shared").to_version is None
    assert _asked(plan, "estimate-ignored", "level-needs-user") == [
        ("estimate-ignored", "shared"),
        ("level-needs-user", "shared"),
    ]


@contract_less
def test_build_plan_user_level_applies_without_contract_match(
    tmp_path: Path, contract: bool, public: list[str] | None
) -> None:
    # 인수 조건: basis user → 적용되고 level.basis=="user".
    spec = _spec_text(_shared(contract=contract, public=public), _ws())

    plan = _plan(tmp_path, _levels("minor", "user"), spec=spec)

    assert _row(plan, "shared").level == Level(value="minor", basis="user", why=LEVEL_WHY)
    assert _row(plan, "shared").to_version == "0.3.0"
    assert _asked(plan, "estimate-ignored", "level-needs-user") == []


def test_build_plan_user_level_applies_with_contract_match(tmp_path: Path) -> None:
    # C12: 계약 일치가 있는 변경 행은 basis와 무관하게 적용합니다.
    plan = _plan(tmp_path, _levels("patch", "user"))

    assert _row(plan, "shared").level == Level(value="patch", basis="user", why=LEVEL_WHY)


# ── build_plan: LevelsError ──


def test_build_plan_rejects_level_for_unknown_id(tmp_path: Path) -> None:
    # 인수 조건: levels.json에 없는 id가 오면 LevelsError.
    with pytest.raises(LevelsError):
        _plan(tmp_path, LevelsFile(levels={"nope": _entry()}))


def test_build_plan_rejects_level_for_transfer_row_id(tmp_path: Path) -> None:
    # 인수 조건: 전이 행 id. shared가 올라 ws가 전이 행이 되어도 ws는 수준 미정인 변경 행이 아닙니다.
    levels = LevelsFile(levels={"shared": _entry(), "work-standards": _entry("patch")})

    with pytest.raises(LevelsError):
        _plan(tmp_path, levels)


def test_build_plan_rejects_level_for_new_row_id(tmp_path: Path) -> None:
    # C12: 신규 행 id도 수준 미정인 변경 행이 아닙니다.
    spec = _spec_text(
        _shared(), _ws(), _unit_toml("newpkg", "newpkg", file="package.json", status="planned")
    )

    with pytest.raises(LevelsError):
        _plan(tmp_path, LevelsFile(levels={"newpkg": _entry()}), spec=spec)


def test_build_plan_rejects_level_for_already_bumped_row_id(tmp_path: Path) -> None:
    # 인수 조건: 이미 올린(fact) 행 id가 levels에 오면 LevelsError.
    with pytest.raises(LevelsError):
        _already_bumped(tmp_path, _levels())


# ── build_plan: 이미 올림과 올릴 수 없는 버전 ──


def test_build_plan_already_bumped_row_uses_fact_level(tmp_path: Path) -> None:
    # 인수 조건: baseline_version 0.2.2, current 0.3.0, 변경 있음 →
    # from=="0.2.2", to=="0.3.0", level={"minor","fact"}, changed-same-version은 pass.
    plan = _already_bumped(tmp_path)

    row = _row(plan, "shared")
    assert (row.from_version, row.to_version) == ("0.2.2", "0.3.0")
    assert (row.level.value, row.level.basis) == ("minor", "fact")
    assert [(check.name, check.result) for check in _checks(plan, "changed-same-version")] == [
        ("changed-same-version", "pass")
    ]


def test_build_plan_prerelease_current_cannot_be_bumped(tmp_path: Path) -> None:
    # 인수 조건: current 1.0.0rc1인 변경 행에 levels patch → to is None, prerelease-bump 질문.
    tag = "shared-v1.0.0rc1"
    plan = _plan(
        tmp_path,
        _levels("patch"),
        manifests={
            **_DEFAULT_MANIFESTS,
            _manifest_file("shared"): _plugin_json("shared", "1.0.0rc1"),
        },
        git=FakeGit(
            tags=[tag, WS_TAG],
            changes={tag: [SKILL_CHANGE]},
            versions={("shared", tag): "1.0.0rc1", ("developer", WS_TAG): "0.6.0"},
        ),
    )

    assert _row(plan, "shared").to_version is None
    assert _row(plan, "shared").tag is None  # to가 None이면 tag도 None입니다(C13 규칙 9).
    assert _asked(plan, "prerelease-bump") == [("prerelease-bump", "shared")]


# ── build_plan: 행 번호와 층 ──


def test_build_plan_rows_in_same_layer_are_numbered_by_id(tmp_path: Path) -> None:
    # 인수 조건: 같은 layer에 행이 둘(서로 의존 없음)이면 행 번호가 id 순입니다.
    # 명세에 b를 먼저 적어도 (layer, id)로 정렬하므로 a가 1번입니다.
    plan = _plan(
        tmp_path,
        LevelsFile(levels={"a": _entry("patch", "user"), "b": _entry("patch", "user")}),
        spec=_spec_text(_unit_toml("b", "b"), _unit_toml("a", "a")),
        manifests={
            _manifest_file("a"): _plugin_json("a", "1.0.0"),
            _manifest_file("b"): _plugin_json("b", "1.0.0"),
        },
        git=FakeGit(
            tags=["a-v1.0.0", "b-v1.0.0"],
            changes={"a-v1.0.0": ["a/README.md"], "b-v1.0.0": ["b/README.md"]},
            versions={("a", "a-v1.0.0"): "1.0.0", ("b", "b-v1.0.0"): "1.0.0"},
        ),
    )

    assert [(row.row, row.id, row.layer, row.depends_on_rows) for row in plan.rows] == [
        (1, "a", 1, []),
        (2, "b", 1, []),
    ]


# ── build_plan: 모드 ──


def test_build_plan_all_planned_units_is_new_mode(tmp_path: Path) -> None:
    # 인수 조건: 모든 단위가 planned → mode new, 모든 행 신규, to==initial,
    # level.value=="initial", structure가 채워짐. initial은 저작값 또는 0.1.0(C5).
    spec = _spec_text(
        _unit_toml(
            "core",
            "core",
            file="pyproject.toml",
            status="planned",
            initial="0.2.0",
            why="따로 배포",
        ),
        _unit_toml(
            "cli",
            "cli",
            file="package.json",
            status="planned",
            why="따로 설치",
            depends_on=[("core", ">=0.2.0 <0.3")],
        ),
    )

    plan = _plan(tmp_path, manifests={}, spec=spec, no_git=True, source="stdin")

    assert plan.mode == "new"
    assert plan.spec_source == "stdin"
    assert [(row.row, row.id, row.kind, row.layer, row.depends_on_rows) for row in plan.rows] == [
        (1, "core", "신규", 1, []),
        (2, "cli", "신규", 2, [1]),
    ]
    assert [(row.from_version, row.to_version, row.tag) for row in plan.rows] == [
        (None, "0.2.0", "core-v0.2.0"),
        (None, "0.1.0", "cli-v0.1.0"),
    ]
    assert all(
        row.level == Level(value="initial", basis="fact", why="planned") for row in plan.rows
    )
    assert plan.structure == Structure(
        units=[
            StructureUnit(
                id="core", path="core", manifest="pyproject.toml", initial="0.2.0", why="따로 배포"
            ),
            StructureUnit(
                id="cli", path="cli", manifest="package.json", initial="0.1.0", why="따로 설치"
            ),
        ],
        dependencies=[
            StructureDep(provider="core", consumer="cli", range=">=0.2.0 <0.3", via="implicit")
        ],
        undecided=[],
    )


def test_build_plan_planned_with_existing_is_existing_mode_with_new_row(tmp_path: Path) -> None:
    # 인수 조건: planned 하나와 existing 하나 → mode existing이고 신규 행 포함.
    spec = _spec_text(
        _shared(), _ws(), _unit_toml("newpkg", "newpkg", file="package.json", status="planned")
    )

    plan = _plan(tmp_path, spec=spec)

    assert plan.mode == "existing"
    assert [(row.row, row.id, row.kind) for row in plan.rows] == [
        (1, "newpkg", "신규"),
        (2, "shared", "변경"),
    ]
    new_row = _row(plan, "newpkg")
    assert (new_row.from_version, new_row.to_version) == (None, "0.1.0")
    assert new_row.level == Level(value="initial", basis="fact", why="planned")
    assert plan.structure is None  # structure는 mode == "new"일 때만입니다.


def test_build_plan_new_unit_without_version_file_asks_undecided(tmp_path: Path) -> None:
    # C13 규칙 7: 신규 행의 version.file이 없으면 undecided 질문. 구조안의 undecided는 "<id>: version.file".
    plan = _plan(
        tmp_path,
        manifests={},
        spec=_spec_text(_unit_toml("core", "core", status="planned", file=None)),
        no_git=True,
        source="stdin",
    )

    assert plan.mode == "new"
    assert _asked(plan, "undecided") == [("undecided", "core")]
    assert plan.structure is not None
    assert plan.structure.undecided == ["core: version.file"]
    assert _row(plan, "core").to_version == "0.1.0"


# ── build_plan: 명세가 없을 때와 git이 없을 때 ──


def test_build_plan_without_spec_infers_units_and_asks_no_spec(tmp_path: Path) -> None:
    # C13 규칙 1: 명세가 없으면 infer_spec. 단위가 있으면 existing, spec_source="inferred", no-spec 질문.
    plan = _plan(tmp_path, spec=None, source="none")

    assert plan.mode == "existing"
    assert plan.spec_source == "inferred"
    assert [question.code for question in plan.open_questions if question.code == "no-spec"] == [
        "no-spec"
    ]
    assert [row.id for row in plan.rows] == ["shared"]


def test_build_plan_without_spec_or_units_is_new_mode_with_empty_plan(tmp_path: Path) -> None:
    # C13 규칙 1: 단위가 없으면 new, spec_source="none", rows [], new-mode 질문, structure는 빈 목록.
    plan = _plan(tmp_path, manifests={}, spec=None, no_git=True, source="none")

    assert plan.mode == "new"
    assert plan.spec_source == "none"
    assert plan.rows == []
    assert [question.code for question in plan.open_questions if question.code == "new-mode"] == [
        "new-mode"
    ]
    assert plan.structure == Structure(units=[], dependencies=[], undecided=[])
    assert plan.verdict == "unverified"  # new-mode는 unverified 질문입니다(C3).
    assert exit_code(plan) == 3


def test_build_plan_without_git_asks_git_unavailable_and_is_unverified(tmp_path: Path) -> None:
    # C13 규칙 3: git이 None이고 existing 단위가 있으면 git-unavailable 질문.
    # existing 단위는 영향 분석 없이 열린 질문으로만 가므로 행이 없습니다.
    plan = _plan(tmp_path, no_git=True)

    assert "git-unavailable" in {question.code for question in plan.open_questions}
    assert plan.rows == []
    assert plan.verdict == "unverified"
    assert exit_code(plan) == 3


# ── build_plan: 순환과 판정 ──


def test_build_plan_block_wins_over_unverified_and_warn(tmp_path: Path) -> None:
    # 인수 조건: block과 unverified가 함께 있으면 block입니다.
    # shared↔ws 순환(block), nob는 baseline 없음(unverified 질문), shared는 변경 있음(warn).
    plan = _plan(
        tmp_path,
        spec=_spec_text(
            _shared(depends_on=[("work-standards", None)]), _ws(), _unit_toml("nob", "nob")
        ),
        manifests={**_DEFAULT_MANIFESTS, _manifest_file("nob"): _plugin_json("nob", "1.0.0")},
    )

    assert plan.verdict == "block"
    assert exit_code(plan) == 4
    assert plan.rows == []
    assert _checks(plan, "provider-first") == [
        CheckResult(
            name="provider-first",
            result="block",
            target="shared, work-standards",
            detail="shared → work-standards → shared",
        )
    ]
    # 순환이어도 나머지 검사는 그대로 냅니다: 다섯 불변식이 모두 결과에 있습니다.
    present = [name for name in CHECK_NAMES if any(check.name == name for check in plan.checks)]
    assert present == list(CHECK_NAMES)


def test_build_plan_without_changes_is_pass(tmp_path: Path) -> None:
    # C13 규칙 10·11: 행이 없는 existing 단위는 변경 없음에 담기고, 실패가 없으면 pass입니다.
    plan = _plan(tmp_path, git=FakeGit(changes={}))

    assert plan.rows == []
    assert plan.unchanged == [
        Unchanged(id="shared", reason=UNCHANGED_REASON),
        Unchanged(id="work-standards", reason=UNCHANGED_REASON),
    ]
    assert plan.verdict == "pass"
    assert exit_code(plan) == 0


# ── build_plan: 변경 없음과 정렬 ──


def test_build_plan_unbroken_range_leaves_consumer_in_unchanged(tmp_path: Path) -> None:
    # C13 규칙 10: 제공자가 올랐는데 범위가 충족되면 이유 뒤에 "; 제공자 <p> <to>가 범위 <range> 충족".
    plan = _plan(tmp_path, _levels(), spec=_spec_text(_shared(), _ws(">=0.2.0 <0.4")))

    assert [row.id for row in plan.rows] == ["shared"]
    assert plan.unchanged == [
        Unchanged(
            id="work-standards",
            reason="baseline 이후 변경 없음; 제공자 shared 0.3.0가 범위 >=0.2.0 <0.4 충족",
        )
    ]


def test_build_plan_questions_and_unchanged_are_sorted(tmp_path: Path) -> None:
    # C13 규칙 12: open_questions는 (unit 또는 "", code), unchanged는 id 순.
    # 추정 명세에는 계약이 없어 shared 변경은 사람에게 묻습니다(D8).
    plan = _plan(
        tmp_path,
        spec=None,
        manifests={
            **_DEFAULT_MANIFESTS,
            _manifest_file("nob"): _plugin_json("nob", "1.0.0"),
            _manifest_file("aaa"): _plugin_json("aaa", "1.0.0"),
        },
        git=FakeGit(tags=["aaa-v1.0.0", SHARED_TAG, WS_TAG]),
        source="none",
    )

    # no-spec의 unit은 계약이 정하지 않아 code만 봅니다.
    assert [question.code for question in plan.open_questions].count("no-spec") == 1
    assert _asked(plan, "no-baseline", "level-needs-user") == [
        ("no-baseline", "nob"),
        ("level-needs-user", "shared"),
    ]
    assert plan.unchanged == [
        Unchanged(id="aaa", reason=UNCHANGED_REASON),
        Unchanged(id="work-standards", reason=UNCHANGED_REASON),
    ]


def test_build_plan_mismatches_are_sorted_by_id_and_from_is_scanned_version(tmp_path: Path) -> None:
    # C13 규칙 12: mismatches는 id 순. 계약이 없어 levels는 basis user로 줍니다.
    # 변경 행의 from은 매니페스트에서 읽은 값입니다(통합 조건 I9).
    plan = _plan(
        tmp_path,
        LevelsFile(levels={"z": _entry("patch", "user"), "a": _entry("patch", "user")}),
        spec=_spec_text(
            _unit_toml("z", "z", current="0.0.9"), _unit_toml("a", "a", current="0.0.9")
        ),
        manifests={
            _manifest_file("z"): _plugin_json("z", "0.2.2"),
            _manifest_file("a"): _plugin_json("a", "1.0.0"),
        },
        git=FakeGit(
            tags=["z-v0.2.2", "a-v1.0.0"],
            changes={"z-v0.2.2": ["z/README.md"], "a-v1.0.0": ["a/README.md"]},
            versions={("z", "z-v0.2.2"): "0.2.2", ("a", "a-v1.0.0"): "1.0.0"},
        ),
    )

    assert plan.mismatches == [
        Mismatch(unit="a", field="version.current", authored="0.0.9", scanned="1.0.0"),
        Mismatch(unit="z", field="version.current", authored="0.0.9", scanned="0.2.2"),
    ]
    assert (_row(plan, "a").from_version, _row(plan, "a").to_version) == ("1.0.0", "1.0.1")


def test_build_plan_unreadable_manifest_is_unverified(tmp_path: Path) -> None:
    # 깨진 버전 파일은 manifest-unreadable(unverified) 질문이 되고 계획은 끝까지 나옵니다.
    # 읽지 못한 단위는 변경 없음에 들어가지 않습니다(C13 규칙 10).
    plan = _plan(tmp_path, manifests={**_DEFAULT_MANIFESTS, _manifest_file("shared"): "{ broken"})

    assert _asked(plan, "manifest-unreadable") == [("manifest-unreadable", "shared")]
    assert plan.unchanged == [Unchanged(id="work-standards", reason=UNCHANGED_REASON)]
    assert plan.verdict == "unverified"
    assert exit_code(plan) == 3


def test_build_plan_rejects_invalid_spec_with_spec_error(tmp_path: Path) -> None:
    # C13 규칙 2: validate_spec의 error가 있으면 SpecError. warning만(undecided)은 아닙니다.
    with pytest.raises(SpecError) as caught:
        _plan(tmp_path, spec=_spec_text(_shared(), _shared()))

    assert "duplicate-id" in {issue.code for issue in caught.value.issues}


# ── exit_code ──


@pytest.mark.parametrize(
    ("verdict", "code"), [("pass", 0), ("warn", 1), ("unverified", 3), ("block", 4)]
)
def test_exit_code_maps_verdict(verdict: Verdict, code: ExitCode) -> None:
    # 인수 조건: verdict pass/warn/unverified/block → 0/1/3/4.
    plan = _loaded("plan-block.json").model_copy(update={"verdict": verdict})

    assert exit_code(plan) == code


def test_exit_code_block_wins_when_unverified_results_are_present() -> None:
    # block plan.json에는 unverified check와 unverified 질문이 함께 있지만 판정이 block이면 4입니다.
    plan = _loaded("plan-block.json")

    assert {check.result for check in plan.checks} >= {"block", "unverified"}
    assert exit_code(plan) == 4


# ── run_validate ──


def test_run_validate_valid_spec_has_no_issues() -> None:
    # 인수 조건: 정상 → ([],0).
    assert run_validate(SPEC_TEXT) == ([], 0)


def test_run_validate_only_undecided_is_warning_exit() -> None:
    # 인수 조건: undecided만 → 1.
    issues, code = run_validate(_spec_text(_unit_toml("core", "core", status="planned", file=None)))

    assert code == 1
    assert [(issue.code, issue.severity) for issue in issues] == [("undecided", "warning")]


def test_run_validate_duplicate_id_is_usage_error() -> None:
    # 인수 조건: duplicate-id → 2.
    issues, code = run_validate(_spec_text(_shared(), _shared()))

    assert code == 2
    assert "duplicate-id" in {issue.code for issue in issues}


def test_run_validate_only_cycle_is_block() -> None:
    # 인수 조건: 순환만 → 4 (code cycle).
    spec = _spec_text(
        _unit_toml("a", "pa", depends_on=[("b", None)]),
        _unit_toml("b", "pb", depends_on=[("a", None)]),
    )

    issues, code = run_validate(spec)

    assert code == 4
    assert [(issue.code, issue.loc) for issue in issues] == [("cycle", "units")]


def test_run_validate_cycle_with_other_error_is_usage_error() -> None:
    # 인수 조건: 순환과 duplicate-id가 함께 → 2.
    spec = _spec_text(
        _unit_toml("a", "pa", depends_on=[("b", None)]),
        _unit_toml("a", "pb", depends_on=[("b", None)]),
        _unit_toml("b", "pc", depends_on=[("a", None)]),
    )

    issues, code = run_validate(spec)

    assert code == 2
    assert {"cycle", "duplicate-id"} <= {issue.code for issue in issues}


# ── parse_levels ──


def test_parse_levels_reads_entries() -> None:
    # 설계서 C12의 예 그대로입니다.
    text = '{"schema": 1, "levels": {"shared": {"value": "minor", "basis": "estimate", "why": "SKILL.md 공개 절차 추가"}}}'

    assert parse_levels(text) == LevelsFile(
        levels={
            "shared": LevelEntry(value="minor", basis="estimate", why="SKILL.md 공개 절차 추가")
        }
    )


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("{", id="not-json"),
        pytest.param('{"levels": {}}', id="no-schema"),
        pytest.param('{"schema": 2, "levels": {}}', id="schema-two"),
        pytest.param('{"schema": 1}', id="no-levels"),
        pytest.param(_levels_text({**_ENTRY, "value": "mega"}), id="unknown-value"),
        pytest.param(_levels_text({**_ENTRY, "basis": "guess"}), id="unknown-basis"),
        pytest.param(_levels_text({**_ENTRY, "why": ""}), id="empty-why"),
        pytest.param(_levels_text("minor"), id="entry-not-table"),
        pytest.param(_levels_text({**_ENTRY, "extra": 1}), id="unknown-entry-key"),
        pytest.param(_levels_text(_ENTRY, extra=1), id="unknown-top-level-key"),
    ],
)
def test_parse_levels_rejects_invalid_document(text: str) -> None:
    # 인수 조건: parse_levels 실패 → LevelsError. 모델이 쓰는 입력은 경계에서 거절됩니다.
    with pytest.raises(LevelsError):
        parse_levels(text)


# ── dump_plan과 load_plan ──


@pytest.mark.parametrize(
    ("name", "has_rows"),
    [("plan-existing-warn.json", True), ("plan-new.json", True), ("plan-block.json", False)],
)
def test_dump_plan_uses_json_keys_schema_from_to(name: str, has_rows: bool) -> None:
    # 인수 조건: dump_plan은 JSON 키 schema, from, to를 씁니다(from_version이 아님).
    document = json.loads(dump_plan(_loaded(name)))

    assert "schema" in document
    assert "schema_version" not in document
    # 순환이면 rows가 비므로(C13 규칙 4) block 픽스처는 from·to 검사를 하지 않습니다.
    # 행이 있는 픽스처에서는 검사가 헛돌지 않는지 봅니다.
    assert bool(document["rows"]) == has_rows
    for row in document["rows"]:
        assert "from" in row
        assert "to" in row
        assert "from_version" not in row
        assert "to_version" not in row


def test_dump_plan_indents_two_spaces_and_ends_with_one_newline() -> None:
    text = dump_plan(_loaded("plan-existing-warn.json"))

    assert text.endswith("\n")
    assert not text.endswith("\n\n")
    assert '\n  "mode": "existing"' in text


def test_dump_plan_keeps_korean_as_is() -> None:
    # ensure_ascii=False: 한글은 이스케이프 없이 그대로 적힙니다.
    text = dump_plan(_loaded("plan-existing-warn.json"))

    assert "변경" in text
    assert "\\ubcc0" not in text


def test_dump_plan_lists_fields_in_declaration_order() -> None:
    # 인수 조건: 필드 선언 순서. 나타난 키들이 C13 선언 순서를 이루면 됩니다.
    document = json.loads(dump_plan(_loaded("plan-new.json")))

    for table, keys in ((document, _PLAN_KEYS), (document["rows"][0], _ROW_KEYS)):
        present = [key for key in table if key in keys]
        assert present == [key for key in keys if key in present]


@pytest.mark.parametrize("name", FIXTURES)
def test_load_plan_round_trips_dump_plan(name: str) -> None:
    # 인수 조건: load_plan(dump_plan(p)) == p.
    plan = _loaded(name)

    assert load_plan(dump_plan(plan)) == plan


@pytest.mark.parametrize("field", _PLAN_KEYS)
def test_load_plan_rejects_document_missing_required_field(field: str) -> None:
    # 계약: load_plan 실패 → ReleaseFlowError. Plan의 최상위 필드(C13)에는 기본값이 없어
    # head·structure처럼 None이 될 수 있는 필드도 생략할 수 없습니다.
    with pytest.raises(ReleaseFlowError):
        load_plan(_plan_text_without(field))


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"schema": 2}, id="schema-two"),
        pytest.param({"mode": "other"}, id="unknown-mode"),
        pytest.param({"verdict": "maybe"}, id="unknown-verdict"),
        pytest.param({"rows": [_ROW_TEXT]}, id="unknown-row-kind"),
        pytest.param({"extra": 1}, id="unknown-key"),
    ],
)
def test_load_plan_rejects_invalid_document(overrides: dict[str, object]) -> None:
    # 계약: load_plan 실패 → ReleaseFlowError.
    with pytest.raises(ReleaseFlowError):
        load_plan(_plan_text(**overrides))
