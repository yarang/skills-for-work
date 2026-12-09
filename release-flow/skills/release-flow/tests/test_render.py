"""rf.render 인수 테스트 (설계서 C14, 인수 조건 행 5).

Plan은 모두 plan.json 문자열을 `load_plan`으로 읽어 만듭니다. 바이트 단위 비교는
`tests/fixtures/`의 plan.json 3종과 테스터가 C14 형식으로 손으로 쓴 마크다운으로
합니다.

보류: 제목 줄 `# 릴리스 계획: <project.name 또는 ...>`의 project.name은 Plan(C13)에
들어 있지 않아 정할 수 없습니다(계약 문제). 그래서 바이트 단위 비교에서 첫 줄만
빼고, 계약이 정한 분기(spec_source가 none이면 "(명세 없음)")만 따로 봅니다.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from rf.plan import Plan, load_plan
from rf.render import render

HEAD_SHA = "b" * 40
FIXTURES = [
    ("plan-existing-warn.json", "plan-existing-warn.md"),
    ("plan-new.json", "plan-new.md"),
    ("plan-block.json", "plan-block.md"),
]
BREAKDOWN_HEADER = "| 행 | 디렉터리 | 할 일 | 의존 행 | 병렬 가능 |"
_DOCUMENT = {
    "schema": 1,
    "mode": "existing",
    "spec_source": "release-flow.toml",
    "head": HEAD_SHA,
    "verdict": "pass",
    "rows": [],
    "checks": [],
    "mismatches": [],
    "unchanged": [],
    "open_questions": [],
    "structure": None,
}
_ROW = {
    "row": 1,
    "id": "shared",
    "path": "shared",
    "kind": "변경",
    "depends_on_rows": [],
    "layer": 1,
    "from": "0.2.2",
    "to": "0.3.0",
    "level": {"value": "minor", "basis": "estimate", "why": "SKILL.md 공개 절차 추가"},
    "tag": "shared-v0.3.0",
    "changelog": "shared/CHANGELOG.md",
    "verify": "scripts/verify.sh",
    "changed_files": ["skills/x/SKILL.md"],
    "range_updates": [],
}


def _fixture(name: str) -> str:
    return (Path(__file__).parent / "fixtures" / name).read_text(encoding="utf-8")


def _plan(**overrides: object) -> Plan:
    """가장 작은 existing plan.json. 최상위 필드를 overrides로 바꿉니다."""
    return load_plan(json.dumps({**_DOCUMENT, **overrides}, ensure_ascii=False))


def _row(**overrides: object) -> dict[str, object]:
    """변경 행 하나(shared 0.2.2→0.3.0, minor [추정]). overrides로 칸을 바꿉니다."""
    return {**_ROW, **overrides}


def _check(
    result: str, name: str = "provider-first", target: str | None = None
) -> dict[str, object]:
    return {"name": name, "result": result, "target": target, "detail": "내용"}


def _mismatch() -> dict[str, object]:
    return {"unit": "shared", "field": "version.current", "authored": "0.0.9", "scanned": "0.2.2"}


def _question(code: str, unit: str | None = None) -> dict[str, object]:
    return {"code": code, "unit": unit, "message": "왜인가"}


def _breakdown(markdown: str) -> list[str]:
    """작업 분해 표의 행들. 구분선 다음 줄부터 다음 절 앞 빈 줄까지입니다(C14의 절 순서)."""
    lines = markdown.split("\n")
    start = lines.index(BREAKDOWN_HEADER) + 2
    return lines[start : lines.index("", start)]


def _cells(line: str) -> list[str]:
    """표의 한 줄 `| a | b |`를 칸으로 나눕니다."""
    return line[2:-2].split(" | ")


_DEPENDS_ON_COLUMN = _cells(BREAKDOWN_HEADER).index("의존 행")


# ── 바이트 단위 비교와 제목 ──


@pytest.mark.parametrize(("plan_name", "md_name"), FIXTURES)
def test_render_matches_expected_markdown(plan_name: str, md_name: str) -> None:
    # 인수 조건: fixtures의 plan.json 3종(existing 경고, new 모드, block)이 각 기대
    # 마크다운과 바이트 단위로 같습니다. 첫 줄(제목)은 보류 중이므로 뺍니다.
    actual = render(load_plan(_fixture(plan_name)))
    expected = _fixture(md_name)

    assert actual.split("\n", 1)[1] == expected.split("\n", 1)[1]


def test_render_title_is_placeholder_without_spec() -> None:
    # C14: spec_source가 none이면 제목은 "(명세 없음)".
    plan = _plan(
        mode="new", spec_source="none", structure={"units": [], "dependencies": [], "undecided": []}
    )

    assert render(plan).split("\n", 1)[0] == "# 릴리스 계획: (명세 없음)"


def test_render_title_is_a_level_one_heading() -> None:
    assert render(_plan()).startswith("# 릴리스 계획: ")


def test_render_meta_line_shows_mode_source_and_head() -> None:
    # C14: 모드, 명세, 기준 커밋. 기준 커밋은 head 또는 —.
    line = f"- 모드: existing     명세: release-flow.toml     기준 커밋: {HEAD_SHA}\n"
    assert line in render(_plan())
    assert "- 모드: existing     명세: release-flow.toml     기준 커밋: —\n" in render(
        _plan(head=None)
    )


# ── 이스케이프와 빈 절 ──


def test_render_escapes_pipe_in_cell() -> None:
    # 인수 조건: why에 a|b가 있으면 a\|b.
    level = {"value": "minor", "basis": "estimate", "why": "a|b"}

    assert "| minor [추정] | a\\|b |" in render(_plan(rows=[_row(level=level)]))


def test_render_newline_in_cell_becomes_space_and_does_not_split_line() -> None:
    # 인수 조건: why에 개행이 있으면 줄이 나뉘지 않습니다. 개행은 공백으로 바뀝니다.
    broken = {"value": "minor", "basis": "estimate", "why": "첫째|줄\n둘째|줄"}
    flat = {"value": "minor", "basis": "estimate", "why": "첫째|줄 둘째|줄"}

    assert render(_plan(rows=[_row(level=broken)])) == render(_plan(rows=[_row(level=flat)]))
    assert "첫째\\|줄 둘째\\|줄" in render(_plan(rows=[_row(level=broken)]))


def test_render_empty_list_sections_say_none() -> None:
    # 인수 조건: 빈 절에는 없음이 있습니다.
    assert "## 변경 없음\n없음\n\n## 열린 질문\n없음\n" in render(_plan())


# ── 작업 분해 표 ──


def test_render_parallel_is_yes_when_layer_is_shared() -> None:
    # 인수 조건: 같은 layer에 행이 둘(서로 의존 없음)이면 둘 다 병렬 가능이 예입니다.
    rows = [_row(row=1, id="a", path="a"), _row(row=2, id="b", path="b")]

    assert _breakdown(render(_plan(rows=rows))) == [
        "| 1 | a | 버전 올림·CHANGELOG·태그 | — | 예 |",
        "| 2 | b | 버전 올림·CHANGELOG·태그 | — | 예 |",
    ]


def test_render_parallel_is_no_when_layer_is_alone() -> None:
    rows = [_row(row=1, layer=1), _row(row=2, id="ws", path="ws", layer=2, depends_on_rows=[1])]

    assert _breakdown(render(_plan(rows=rows))) == [
        "| 1 | shared | 버전 올림·CHANGELOG·태그 | — | 아니오 |",
        "| 2 | ws | 버전 올림·CHANGELOG·태그 | 1 | 아니오 |",
    ]


@pytest.mark.parametrize(("rows", "cell"), [([], "—"), ([1], "1"), ([1, 3], "1, 3")])
def test_render_dependency_rows_are_comma_joined_or_dash(rows: list[int], cell: str) -> None:
    # C14: 의존 행은 `1, 2` 형식이고 없으면 —. 할 일 칸은 행 종류에 따라 달라지니 보지 않습니다.
    [line] = _breakdown(render(_plan(rows=[_row(depends_on_rows=rows)])))

    assert _cells(line)[_DEPENDS_ON_COLUMN] == cell


def test_render_todo_of_changed_row_appends_range_updates() -> None:
    # C14: 변경·전이 행은 버전 올림·CHANGELOG·태그. range_updates마다 `; 범위 갱신: <provider> <range>`.
    updates = [{"provider": "shared", "range": ">=0.2.0 <0.3", "provider_to": "0.3.0"}]

    actual = render(_plan(rows=[_row(kind="전이", range_updates=updates)]))

    assert "| 1 | shared | 버전 올림·CHANGELOG·태그; 범위 갱신: shared >=0.2.0 <0.3 | — |" in actual


def test_render_todo_of_new_row_is_create_with_initial_version() -> None:
    # C14: 신규 행은 신규(생성은 2차)·초기 버전 <to>.
    actual = render(_plan(rows=[_row(kind="신규", **{"from": None, "to": "0.1.0"})]))

    assert "| 1 | shared | 신규(생성은 2차)·초기 버전 0.1.0 | — |" in actual


# ── 버전 표 ──


@pytest.mark.parametrize(
    ("from_version", "to_version", "cell"),
    [(None, "0.1.0", "→ 0.1.0"), ("0.2.2", None, "0.2.2 → —"), ("0.2.2", "0.3.0", "0.2.2 → 0.3.0")],
)
def test_render_versions_table_current_to_proposal(
    from_version: str | None, to_version: str | None, cell: str
) -> None:
    # C14: 현재 → 제안. from이 없으면 `→ 0.1.0`, to가 없으면 `0.2.2 → —`.
    actual = render(_plan(rows=[_row(**{"from": from_version, "to": to_version})]))

    assert f"| 변경 | {cell} |" in actual


@pytest.mark.parametrize(
    ("level", "cell"),
    [
        ({"value": None, "basis": "estimate", "why": "w"}, "미정 [추정]"),
        ({"value": "minor", "basis": "fact", "why": "w"}, "minor [사실]"),
        ({"value": "major", "basis": "user", "why": "w"}, "major [사용자]"),
        ({"value": "initial", "basis": "fact", "why": "w"}, "initial [사실]"),
    ],
)
def test_render_versions_table_level(level: dict[str, object], cell: str) -> None:
    # C14: 수준은 `<value 또는 미정> [사실|추정|사용자]`.
    assert f"| {cell} | w |" in render(_plan(rows=[_row(level=level)]))


@pytest.mark.parametrize(
    ("tag", "cell"),
    [("shared-v0.3.0", "shared-v0.3.0 / shared/CHANGELOG.md"), (None, "— / shared/CHANGELOG.md")],
)
def test_render_versions_table_tag_and_changelog(tag: str | None, cell: str) -> None:
    # C14: 태그 칸은 `<tag 또는 —> / <changelog>`.
    assert f"| {cell} |" in render(_plan(rows=[_row(tag=tag)]))


# ── 정합성 검사 표 ──


@pytest.mark.parametrize(
    ("name", "label"),
    [
        ("provider-first", "제공자 먼저"),
        ("consumer-range", "소비자 범위"),
        ("single-source", "버전 정본 한 곳"),
        ("one-commit-one-unit", "한 커밋 한 단위"),
        ("changed-same-version", "변경 후 버전 그대로"),
    ],
)
def test_render_check_names_are_korean(name: str, label: str) -> None:
    assert f"| {label} | 통과 | — | 내용 |" in render(_plan(checks=[_check("pass", name)]))


@pytest.mark.parametrize(
    ("result", "label"),
    [("pass", "통과"), ("warn", "경고"), ("block", "차단"), ("unverified", "확인 못 함")],
)
def test_render_check_results_are_korean(result: str, label: str) -> None:
    assert f"| 제공자 먼저 | {label} | — | 내용 |" in render(_plan(checks=[_check(result)]))


def test_render_check_target_is_kept_or_dash() -> None:
    # C14: 대상이 없으면 —. 있으면 그대로 적습니다.
    check = _check("warn", "consumer-range", "ws→shared")

    assert "| 소비자 범위 | 경고 | ws→shared | 내용 |" in render(_plan(checks=[check]))


# ── 불일치 표와 목록 ──


def test_render_mismatch_table_lists_authored_and_scanned() -> None:
    assert "| shared | version.current | 0.0.9 | 0.2.2 |" in render(_plan(mismatches=[_mismatch()]))


def test_render_lists_unchanged_and_open_questions() -> None:
    # C14: 변경 없음은 `- <id>: <reason>`, 열린 질문은 `- <unit 또는 전체>: <message>`.
    plan = _plan(
        unchanged=[{"id": "docs", "reason": "baseline 이후 변경 없음"}],
        open_questions=[_question("no-baseline", "nob"), _question("no-spec")],
    )
    actual = render(plan)

    assert "- docs: baseline 이후 변경 없음\n" in actual
    assert "- nob: 왜인가\n" in actual
    assert "- 전체: 왜인가\n" in actual


# ── 판정 줄 ──


def test_render_verdict_pass_is_a_word() -> None:
    assert "- 판정: 통과\n" in render(_plan())


def test_render_verdict_counts_each_kind() -> None:
    # C14: 차단 = block check 수, 확인 못 함 = unverified check 수 + unverified 질문 수,
    # 경고 = warn check 수 + mismatch 수 + warn 질문 수. 질문의 수준은 C3 표(SEVERITY)에서
    # no-baseline·git-unavailable은 unverified, no-spec은 warn입니다.
    plan = _plan(
        verdict="warn",
        checks=[_check("block"), _check("pass"), _check("unverified")],
        mismatches=[_mismatch()],
        open_questions=[
            _question("no-baseline", "nob"),
            _question("git-unavailable"),
            _question("no-spec"),
        ],
    )

    # 차단 1 · 확인 못 함 (1 + 2) · 경고 (warn check 0 + mismatch 1 + warn 질문 1)
    assert "- 판정: 차단 1 · 확인 못 함 3 · 경고 2\n" in render(plan)


def test_render_verdict_omits_zero_counts() -> None:
    # C14: 0이 아닌 항목만 적습니다.
    plan = _plan(verdict="warn", checks=[_check("warn")])

    assert "- 판정: 경고 1\n" in render(plan)


# ── 구조안(신규 모드) ──


def test_render_structure_section_precedes_work_breakdown_in_new_mode() -> None:
    # 통합 조건 I13: ## 구조안과 단위 표가 ## 작업 분해보다 앞에 있습니다.
    actual = render(load_plan(_fixture("plan-new.json")))
    unit_table = "| 단위 | 디렉터리 | 매니페스트 | 초기 버전 | 분리 근거 |"

    assert actual.index("## 구조안") < actual.index(unit_table) < actual.index(BREAKDOWN_HEADER)


def test_render_has_no_structure_section_in_existing_mode() -> None:
    assert "## 구조안" not in render(load_plan(_fixture("plan-existing-warn.json")))


def test_render_structure_counts_units_and_lists_undecided() -> None:
    # C14: 단위 수 첫 줄은 N=1이면 "분리할 근거 없음". 하위 절은 new-mode 문서 §4 형식입니다.
    structure = {
        "units": [
            {"id": "core", "path": "core", "manifest": None, "initial": "0.1.0", "why": None}
        ],
        "dependencies": [],
        "undecided": ["core: version.file"],
    }
    actual = render(_plan(mode="new", structure=structure))

    assert "- 단위 수: 1 — 분리할 근거 없음\n" in actual
    assert "### 미정 항목\n- core: version.file — 미정 (계획표 경고로 이어짐)\n" in actual


# ── 결정성 ──


def test_render_ends_with_single_newline_and_is_deterministic() -> None:
    # C14: 같은 Plan이면 바이트가 같고 끝에 개행이 하나 있습니다.
    plan = load_plan(_fixture("plan-existing-warn.json"))
    first = render(plan)

    assert first.endswith("\n")
    assert not first.endswith("\n\n")
    assert render(plan) == first
