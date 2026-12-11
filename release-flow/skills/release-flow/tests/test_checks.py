"""rf.checks 인수 테스트 (설계서 C11, 인수 조건 행 4).

명세는 rf.spec 모델로, 변경·사실은 rf.impact·rf.scan 모델로 직접 짓습니다.
기대값은 C11 표에서 손으로 도출한 리터럴입니다. `a → b`는 a가 제공자이고 b가
소비자라는 뜻이고, target `a→b`도 같은 방향입니다.

표가 detail을 정한 판정은 detail의 핵심 문자열까지 봅니다. 정하지 않은 판정
(pass·unverified, one_commit_one_unit의 warn)은 name·result·target만 봅니다.
겹쳐서 나는 조건(예: 제공자가 pending이면서 현재값도 범위 밖)의 우선순위는
계약에 없어 겹치지 않는 입력만 씁니다.
"""

from __future__ import annotations

from typing import Literal

import pytest
from rf.checks import (
    changed_same_version,
    consumer_range,
    one_commit_one_unit,
    provider_first,
    single_source,
)
from rf.impact import UnitChange
from rf.report import CheckName, CheckResult
from rf.scan import MirrorValue, UnitFacts
from rf.spec import Conventions, Dependency, External, Project, Spec, Unit, VersionSpec

PLUGIN_JSON = ".claude-plugin/plugin.json"
PACKAGE_JSON = "package.json"
Result = Literal["pass", "warn", "block", "unverified"]


def _unit(
    unit_id: str, *, path: str | None = None, depends_on: list[Dependency] | None = None
) -> Unit:
    """existing 단위. path는 id와 같고 버전 파일은 plugin.json입니다."""
    return Unit(
        id=unit_id,
        path=path if path is not None else unit_id,
        version=VersionSpec(file=PLUGIN_JSON),
        depends_on=depends_on or [],
    )


def _dep(provider: str, range_text: str | None) -> Dependency:
    return Dependency(unit=provider, range=range_text, via="implicit")


def _spec(
    *units: Unit, externals: list[External] | None = None, commit_scope: str = "{id}"
) -> Spec:
    return Spec(
        project=Project(name="repo"),
        conventions=Conventions(commit_scope=commit_scope),
        units=list(units),
        externals=externals or [],
    )


def _facts(current: str | None, *mirrors: tuple[str, str]) -> UnitFacts:
    """current와 (파일, 값) 미러들. 미러의 키는 4종의 기본 키 "version"입니다."""
    values = tuple(MirrorValue(file=file, key="version", value=value) for file, value in mirrors)
    return UnitFacts(current=current, mirror_values=values, package_name=None)


def _change(
    unit_id: str, *, baseline_version: str | None, files: tuple[str, ...] = ("README.md",)
) -> UnitChange:
    """baseline 이후 files가 바뀐 단위. baseline_version만 바꿔 씁니다."""
    return UnitChange(
        unit_id=unit_id,
        baseline=f"{unit_id}-v0.2.2",
        baseline_version=baseline_version,
        changed_files=files,
        contract_matched=(),
        summary="요약",
    )


def _result(
    name: CheckName, result: Result, target: str | None = None, detail: str = ""
) -> CheckResult:
    return CheckResult(name=name, result=result, target=target, detail=detail)


def _keys(results: list[CheckResult]) -> list[tuple[str, Result, str | None]]:
    """name·result·target만 모은 목록. detail을 계약이 정하지 않은 판정을 비교할 때 씁니다."""
    return [(result.name, result.result, result.target) for result in results]


# ── provider_first ──


@pytest.mark.parametrize(("first", "second"), [("a", "b"), ("b", "a")], ids=["a-b", "b-a"])
def test_provider_first_cycle_is_block_with_sorted_nodes_and_path(first: str, second: str) -> None:
    # 인수 조건: a↔b 순환 → CheckResult("provider-first", "block", "a, b", "a → b → a").
    # 단위 순서와 상관없이 target은 정렬이고 detail은 가장 작은 id부터 돌아와 닫습니다.
    spec = _spec(
        _unit(first, depends_on=[_dep(second, None)]),
        _unit(second, depends_on=[_dep(first, None)]),
    )

    assert provider_first(spec) == [_result("provider-first", "block", "a, b", "a → b → a")]


@pytest.mark.parametrize(
    ("edges", "detail"),
    [
        pytest.param([("a", "b"), ("b", "c"), ("c", "a")], "a → b → c → a", id="a-b-c"),
        pytest.param([("a", "c"), ("c", "b"), ("b", "a")], "a → c → b → a", id="a-c-b"),
    ],
)
def test_provider_first_three_node_cycle_joins_path_in_edge_direction(
    edges: list[tuple[str, str]], detail: str
) -> None:
    # 노드 셋도 같은 규칙입니다. detail은 순환 노드를 간선 방향으로 잇고 처음으로 돌아옵니다.
    spec = _spec(
        *[_unit(consumer, depends_on=[_dep(provider, None)]) for provider, consumer in edges]
    )

    assert provider_first(spec) == [_result("provider-first", "block", "a, b, c", detail)]


def test_provider_first_cycle_ignores_nodes_outside_cycle() -> None:
    # x → a, a ↔ b: 순환에 없는 x는 target·detail에 없습니다.
    spec = _spec(
        _unit("x", depends_on=[_dep("a", None)]),
        _unit("a", depends_on=[_dep("b", None)]),
        _unit("b", depends_on=[_dep("a", None)]),
    )

    assert provider_first(spec) == [_result("provider-first", "block", "a, b", "a → b → a")]


@pytest.mark.parametrize(
    "edges",
    [
        pytest.param([], id="no-edges"),
        pytest.param([("a", "b"), ("b", "c")], id="chain"),
        pytest.param([("a", "b"), ("a", "c"), ("b", "d"), ("c", "d")], id="diamond"),
    ],
)
def test_provider_first_without_cycle_is_single_pass(edges: list[tuple[str, str]]) -> None:
    # 순환이 없으면 provider-first의 pass 한 건입니다.
    nodes = sorted({node for edge in edges for node in edge}) or ["a"]
    units = [
        _unit(
            node,
            depends_on=[_dep(consumer, None) for provider, consumer in edges if provider == node],
        )
        for node in nodes
    ]

    results = provider_first(_spec(*units))

    assert [(result.name, result.result) for result in results] == [("provider-first", "pass")]


def test_provider_first_dependency_on_external_is_not_a_cycle() -> None:
    # externals에 대한 의존은 순환이 아닙니다. 결과는 pass 한 건입니다.
    spec = _spec(
        _unit("a", depends_on=[_dep("ext", ">=1.0")]),
        externals=[External(id="ext", ref="acme/tool-v1.4.0")],
    )

    results = provider_first(spec)

    assert [(result.name, result.result) for result in results] == [("provider-first", "pass")]


# ── consumer_range: 판정 다섯 종류와 나머지 pass ──


def _pair(range_text: str | None) -> Spec:
    """shared(current 0.2.2)를 ws(current 0.6.0)가 range_text로 의존하는 명세."""
    return _spec(_unit("shared"), _unit("ws", depends_on=[_dep("shared", range_text)]))


def _current() -> dict[str, str | None]:
    """shared·ws의 현재 버전. 호출마다 새 dict입니다(테스트끼리 입력이 섞이지 않게)."""
    return {"shared": "0.2.2", "ws": "0.6.0"}


def test_consumer_range_without_range_passes_as_unspecified() -> None:
    # range가 None이면 pass "범위 미지정".
    results = consumer_range(_pair(None), _current(), {}, set())

    assert results == [_result("consumer-range", "pass", "ws→shared", "범위 미지정")]


@pytest.mark.parametrize(
    "range_text", ["^0.2.0", "workspace:*"], ids=["npm-caret", "npm-workspace"]
)
def test_consumer_range_unreadable_range_warns_with_original_text(range_text: str) -> None:
    # 문법 오류이면 warn "범위 해석 불가: <원문>". 원문은 그대로 돌아옵니다.
    results = consumer_range(_pair(range_text), _current(), {}, set())

    assert results == [
        _result("consumer-range", "warn", "ws→shared", f"범위 해석 불가: {range_text}")
    ]


def test_consumer_range_pending_provider_warns_level_undecided() -> None:
    # 제공자가 pending이면 warn "제공자 수준 미정".
    results = consumer_range(_pair(">=0.2.0 <0.3"), _current(), {}, {"shared"})

    assert results == [_result("consumer-range", "warn", "ws→shared", "제공자 수준 미정")]


def test_consumer_range_provider_already_outside_range_warns() -> None:
    # 제공자의 현재값이 범위 밖이면 warn "현재도 범위 밖". 제안값이 없어도 납니다.
    results = consumer_range(_pair(">=0.2.0 <0.3"), {"shared": "0.3.0", "ws": "0.6.0"}, {}, set())

    assert results == [_result("consumer-range", "warn", "ws→shared", "현재도 범위 밖")]


def test_consumer_range_proposal_outside_range_warns_of_transfer() -> None:
    # 제안값이 범위 밖이면 warn "제안 <to>가 범위 밖 → 전이". <to>는 제공자의 제안값입니다.
    results = consumer_range(_pair(">=0.2.0 <0.3"), _current(), {"shared": "0.3.0"}, set())

    assert results == [
        _result("consumer-range", "warn", "ws→shared", "제안 0.3.0가 범위 밖 → 전이")
    ]


@pytest.mark.parametrize(
    "proposed",
    [
        pytest.param({}, id="provider-not-bumped"),
        pytest.param({"shared": "0.2.5"}, id="proposal-inside-range"),
    ],
)
def test_consumer_range_passes_when_current_and_proposal_fit_range(
    proposed: dict[str, str],
) -> None:
    # 제공자가 올라가지 않았거나 제안값이 범위 안이면 나머지 → pass입니다.
    results = consumer_range(_pair(">=0.2.0 <0.3"), _current(), proposed, set())

    assert _keys(results) == [("consumer-range", "pass", "ws→shared")]


# ── consumer_range: 항목마다 한 건과 순서 ──


def test_consumer_range_one_result_per_dependency_sorted_by_target() -> None:
    # 의존 항목마다 하나씩이고, 판정이 섞여도 불변식 안에서는 target 정렬입니다.
    spec = _spec(
        _unit("a", depends_on=[_dep("z", None), _dep("b", "^1.0")]),
        _unit("b", depends_on=[_dep("a", ">=0.1.0 <0.2")]),
        _unit("z"),
    )

    results = consumer_range(
        spec, {"a": "0.1.0", "b": "1.0.0", "z": "1.0.0"}, {"a": "0.2.0"}, set()
    )

    assert results == [
        _result("consumer-range", "warn", "a→b", "범위 해석 불가: ^1.0"),
        _result("consumer-range", "pass", "a→z", "범위 미지정"),
        _result("consumer-range", "warn", "b→a", "제안 0.2.0가 범위 밖 → 전이"),
    ]


def test_consumer_range_keeps_one_pass_per_dependency() -> None:
    # 모두 통과해도 "의존 항목마다 하나씩"입니다. 한 건으로 접지 않습니다.
    spec = _spec(
        _unit("a", depends_on=[_dep("z", ">=1.0.0 <2.0"), _dep("b", ">=1.0.0 <2.0")]),
        _unit("b"),
        _unit("z"),
    )

    results = consumer_range(spec, {"a": "0.1.0", "b": "1.0.0", "z": "1.5.0"}, {}, set())

    assert _keys(results) == [
        ("consumer-range", "pass", "a→b"),
        ("consumer-range", "pass", "a→z"),
    ]


def test_consumer_range_without_dependencies_is_single_pass() -> None:
    # 의존 항목이 없으면 실패가 없으므로 pass 한 건입니다.
    results = consumer_range(_spec(_unit("a"), _unit("b")), {"a": "1.0.0", "b": "1.0.0"}, {}, set())

    assert [(result.name, result.result) for result in results] == [("consumer-range", "pass")]


# ── consumer_range: externals 제공자 ──


def _external_consumer(range_text: str | None, ref: str) -> Spec:
    """ws가 externals의 ext를 range_text로 의존하는 명세."""
    return _spec(
        _unit("ws", depends_on=[_dep("ext", range_text)]),
        externals=[External(id="ext", ref=ref)],
    )


def test_consumer_range_external_version_comes_from_ref_suffix() -> None:
    # externals 제공자의 현재 버전은 ref 끝의 -v<버전>입니다. 범위 안이면 pass입니다.
    spec = _external_consumer(">=1.4.0 <2.0", "acme/tool-v1.4.2")

    results = consumer_range(spec, {"ws": "0.6.0"}, {}, set())

    assert _keys(results) == [("consumer-range", "pass", "ws→ext")]


def test_consumer_range_external_version_outside_range_warns() -> None:
    # 뽑은 버전이 범위 밖이면 단위와 같은 판정 "현재도 범위 밖"입니다.
    spec = _external_consumer(">=1.4.0 <2.0", "acme/tool-v2.5.0")

    results = consumer_range(spec, {"ws": "0.6.0"}, {}, set())

    assert results == [_result("consumer-range", "warn", "ws→ext", "현재도 범위 밖")]


@pytest.mark.parametrize(
    "ref",
    [
        pytest.param("acme/tool", id="no-suffix"),
        pytest.param("acme/tool-v", id="no-digit-after-v"),
        pytest.param("acme/tool-vX.Y", id="letter-after-v"),
        pytest.param("acme/tool/v1.0.0", id="slash-instead-of-dash"),
    ],
)
def test_consumer_range_external_version_unknown_warns(ref: str) -> None:
    # 인수 조건: ref에서 버전을 못 뽑으면 warn입니다. target은 "<소비자>→<제공자>"입니다.
    spec = _external_consumer(">=1.0.0 <2.0", ref)

    results = consumer_range(spec, {"ws": "0.6.0"}, {}, set())

    assert _keys(results) == [("consumer-range", "warn", "ws→ext")]


# ── single_source ──


def test_single_source_mirror_value_differs_from_current_is_block_with_both_values() -> None:
    # 인수 조건: plugin.json 0.2.2와 package.json 0.2.3 → single-source block, detail에 두 값이 다 있음.
    # detail은 "<file>=<v>, <file>=<v>"이므로 미러 쌍도 file=value로 들어갑니다.
    spec = _spec(_unit("shared"))
    facts = {"shared": _facts("0.2.2", (PACKAGE_JSON, "0.2.3"))}

    results = single_source(spec, facts)

    assert _keys(results) == [("single-source", "block", "shared")]
    assert "0.2.2" in results[0].detail
    assert "0.2.3" in results[0].detail
    assert "package.json=0.2.3" in results[0].detail


def test_single_source_without_mirror_is_pass() -> None:
    # 미러가 없으면 pass "미러 없음".
    results = single_source(_spec(_unit("shared")), {"shared": _facts("0.2.2")})

    assert [(result.name, result.result) for result in results] == [("single-source", "pass")]
    assert "미러 없음" in results[0].detail


def test_single_source_mirror_equal_to_current_is_pass() -> None:
    # 미러 값이 current와 같으면 실패가 없습니다.
    results = single_source(
        _spec(_unit("shared")), {"shared": _facts("0.2.2", (PACKAGE_JSON, "0.2.2"))}
    )

    assert [(result.name, result.result) for result in results] == [("single-source", "pass")]


def test_single_source_mismatches_are_sorted_by_target() -> None:
    # 같은 불변식 안에서는 target 정렬입니다. target은 단위 id입니다.
    spec = _spec(_unit("z"), _unit("a"))
    facts = {
        "z": _facts("1.0.0", (PACKAGE_JSON, "1.0.1")),
        "a": _facts("2.0.0", (PACKAGE_JSON, "2.0.1")),
    }

    results = single_source(spec, facts)

    assert _keys(results) == [("single-source", "block", "a"), ("single-source", "block", "z")]


def test_single_source_failure_suppresses_pass_result() -> None:
    # 실패가 하나 있으면 그 옆 단위의 pass("미러 없음")는 내지 않습니다(C11: 실패가 하나도 없으면 pass 한 건).
    spec = _spec(_unit("a"), _unit("z"))
    facts = {"a": _facts("1.0.0"), "z": _facts("2.0.0", (PACKAGE_JSON, "2.0.1"))}

    results = single_source(spec, facts)

    assert _keys(results) == [("single-source", "block", "z")]


# ── one_commit_one_unit ──


@pytest.mark.parametrize(
    ("first", "second"), [("a", "a/b"), ("a/b", "a")], ids=["parent-first", "child-first"]
)
def test_one_commit_one_unit_nested_paths_warn(first: str, second: str) -> None:
    # 인수 조건: 경로 a와 a/b → one-commit-one-unit warn.
    results = one_commit_one_unit(_spec(_unit("x", path=first), _unit("y", path=second)))

    assert results, "경고가 한 건 이상이어야 합니다"
    assert {(result.name, result.result) for result in results} == {("one-commit-one-unit", "warn")}


def test_one_commit_one_unit_root_and_other_unit_warn() -> None:
    # 인수 조건: 경로 "."과 a → warn. "."은 다른 단위를 모두 포함합니다.
    results = one_commit_one_unit(_spec(_unit("root", path="."), _unit("a", path="a")))

    assert results, "경고가 한 건 이상이어야 합니다"
    assert {(result.name, result.result) for result in results} == {("one-commit-one-unit", "warn")}


@pytest.mark.parametrize(
    "paths",
    [pytest.param(["a", "b"], id="siblings"), pytest.param(["a/b", "a/c"], id="same-parent")],
)
def test_one_commit_one_unit_disjoint_paths_pass(paths: list[str]) -> None:
    # 서로 포함하지 않는 path면 실패가 없으므로 pass 한 건입니다.
    spec = _spec(*[_unit(f"u{index}", path=path) for index, path in enumerate(paths)])

    results = one_commit_one_unit(spec)

    assert [(result.name, result.result) for result in results] == [("one-commit-one-unit", "pass")]


def test_one_commit_one_unit_single_unit_passes() -> None:
    # 단위가 하나이면 path 포함이 없으므로 pass 한 건입니다.
    results = one_commit_one_unit(_spec(_unit("only", path="a")))

    assert [(result.name, result.result) for result in results] == [("one-commit-one-unit", "pass")]


@pytest.mark.parametrize(
    ("commit_scope", "expected"),
    [
        pytest.param("chore", "warn", id="no-id"),
        pytest.param("{id}", "pass", id="id-only"),
        pytest.param("feat({id})", "pass", id="id-with-text"),
    ],
)
def test_one_commit_one_unit_commit_scope_needs_id_placeholder(
    commit_scope: str, expected: Result
) -> None:
    # commit_scope에 {id}가 없으면 warn입니다. 단위가 하나이면 pass와 겹치지 않게 단위는 둘로 둡니다.
    results = one_commit_one_unit(_spec(_unit("a"), _unit("b"), commit_scope=commit_scope))

    assert results, "결과가 한 건 이상이어야 합니다"
    assert {(result.name, result.result) for result in results} == {
        ("one-commit-one-unit", expected)
    }


# ── changed_same_version ──


def test_changed_same_version_changed_files_with_same_version_warns() -> None:
    # 변경 파일이 있고 baseline_version == current이면 warn "코드가 바뀌었는데 버전이 그대로".
    # target은 단위 id입니다(통합 인수 조건 I8: target이 shared).
    changes = {"shared": _change("shared", baseline_version="0.2.2")}
    facts = {"shared": _facts("0.2.2")}

    results = changed_same_version(changes, facts)

    assert results == [
        _result("changed-same-version", "warn", "shared", "코드가 바뀌었는데 버전이 그대로")
    ]


def test_changed_same_version_unknown_baseline_version_is_unverified() -> None:
    # baseline_version이 None이면 unverified입니다.
    changes = {"shared": _change("shared", baseline_version=None)}

    results = changed_same_version(changes, {"shared": _facts("0.2.2")})

    assert [(result.name, result.result) for result in results] == [
        ("changed-same-version", "unverified")
    ]


def test_changed_same_version_bumped_version_is_pass() -> None:
    # 변경 파일이 있어도 baseline_version != current이면(이미 올림) 실패가 아니므로 pass 한 건입니다.
    # 행 5: baseline_version 0.2.2, current 0.3.0, 변경 있음 → changed-same-version은 pass.
    changes = {"shared": _change("shared", baseline_version="0.2.2")}

    results = changed_same_version(changes, {"shared": _facts("0.3.0")})

    assert [(result.name, result.result) for result in results] == [
        ("changed-same-version", "pass")
    ]


def test_changed_same_version_warns_are_sorted_by_target() -> None:
    # 같은 불변식 안에서는 target 정렬입니다.
    changes = {
        "z": _change("z", baseline_version="1.0.0"),
        "a": _change("a", baseline_version="2.0.0"),
    }
    facts = {"z": _facts("1.0.0"), "a": _facts("2.0.0")}

    results = changed_same_version(changes, facts)

    assert _keys(results) == [
        ("changed-same-version", "warn", "a"),
        ("changed-same-version", "warn", "z"),
    ]
