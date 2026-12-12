"""불변식 5개 (설계서 C11).

결과는 모두 `list[CheckResult]`입니다. 실패가 하나도 없으면 그 불변식의 `pass` 한
건을 내고, 실패가 있으면 실패만 target 정렬으로 냅니다. `→`는 저장소 관례대로
"제공자 → 소비자"이며, consumer-range의 target만 C11이 정한 "<소비자>→<제공자>"입니다.
모든 함수는 순수하게 읽기만 합니다.
"""

from __future__ import annotations

import itertools
import re
from collections.abc import Collection, Mapping, Sequence
from pathlib import PurePosixPath
from string import Formatter
from typing import Literal

from rf.errors import RangeSyntaxError, VersionFormatError
from rf.graph import find_cycle
from rf.impact import ABSENT_FROM_BASELINE, UnitChange
from rf.report import CheckName, CheckResult
from rf.scanmodel import UnitFacts
from rf.spec import Dependency, Spec, Unit
from rf.versions import _same_version, canonical, check_range_syntax, range_contains

# externals.ref 끝의 "-v<버전>"(C11). 버전 자리는 PEP 440으로 다시 검증합니다.
_EXTERNAL_VERSION = re.compile(r"-v(?P<v>[0-9][0-9A-Za-z.+-]*)$")
_SCOPE_PLACEHOLDER = "id"
# consumer-range의 target "<소비자>→<제공자>"(C11). 단위 id에는 "→"가 들어갈 수 없습니다(C5).
_CONSUMER_ARROW = "→"
_IN_RANGE = "범위 안"
_UNREADABLE_NEW_PROVIDER = (
    "제공자 {provider}의 현재 버전을 읽을 수 없어 범위를 비교하지 못했습니다 (baseline에 없던 단위)"
)


def provider_first(spec: Spec) -> list[CheckResult]:
    """순환이 있으면 block(target "a, b", detail "a → b → a"), 없으면 pass."""
    unit_ids = {unit.id for unit in spec.units}
    edges = [
        (dependency.unit, unit.id)
        for unit in spec.units
        for dependency in unit.depends_on
        if dependency.unit in unit_ids
    ]
    cycle = find_cycle(unit_ids, edges)
    if cycle is not None:
        path = " → ".join((*cycle, cycle[0]))
        return [_result("provider-first", "block", ", ".join(sorted(cycle)), path)]
    return [_passed("provider-first", "순환이 없습니다")]


def consumer_range(
    spec: Spec,
    current: Mapping[str, str | None],
    proposed: Mapping[str, str],
    pending: set[str],
) -> list[CheckResult]:
    """의존 항목마다 하나씩 냅니다. target은 "<소비자>→<제공자>"입니다.

    제공자는 단위 또는 externals입니다. 둘 다 아닌 항목은 `unknown-unit` 검증이 이미
    막았으므로 지나갑니다. 제공자의 현재 버전을 모르는 단위(매니페스트를 읽지 못함)는
    "현재도 범위 밖"만 건너뛰고 제안값은 봅니다.
    """
    unit_ids = {unit.id for unit in spec.units}
    external_refs = {external.id: external.ref for external in spec.externals}
    results = [
        _range_result(
            unit.id,
            dependency,
            current.get(dependency.unit),
            external_refs.get(dependency.unit),
            proposed,
            pending,
        )
        for unit in spec.units
        for dependency in unit.depends_on
        if dependency.unit in unit_ids or dependency.unit in external_refs
    ]
    return _settled("consumer-range", results, "의존 항목이 없습니다")


def single_source(spec: Spec, facts: Mapping[str, UnitFacts]) -> list[CheckResult]:
    """미러 값이 current와 다르면 block(target id), 미러가 없으면 pass "미러 없음"."""
    failures = [
        failure
        for unit in spec.units
        if unit.id in facts
        if (failure := _mirror_mismatch(unit, facts[unit.id])) is not None
    ]
    has_mirror = any(unit_facts.mirror_values for unit_facts in facts.values())
    detail = "미러 값이 정본과 같습니다" if has_mirror else "미러 없음"
    return _settled("single-source", failures, detail)


def one_commit_one_unit(spec: Spec) -> list[CheckResult]:
    """path가 서로 포함되거나 commit_scope에 {id}가 없으면 warn, 단위가 하나이면 pass."""
    if len(spec.units) <= 1:
        return [_passed("one-commit-one-unit", "단위가 하나입니다")]
    failures = _nested_paths(spec.units)
    failures.extend(_scope_warnings(spec.conventions.commit_scope))
    passed = "경로가 서로 포함하지 않고 commit_scope에 {id}가 있습니다"
    return _settled("one-commit-one-unit", failures, passed)


def changed_same_version(
    changes: Mapping[str, UnitChange], facts: Mapping[str, UnitFacts]
) -> list[CheckResult]:
    """변경 파일이 있는데 baseline_version과 current가 PEP 440으로 같으면 warn(표기만
    다른 같은 버전 포함), 비교할 값이 None이면 unverified. 신규 단위는 비교할 baseline이
    없으니 확인 못 함이 아니라 pass입니다(A32)."""
    results = [
        result
        for change in changes.values()
        if (result := _version_result(change, facts.get(change.unit_id))) is not None
    ]
    passed = "변경 뒤 버전이 그대로인 단위가 없습니다"
    return _settled("changed-same-version", results, passed)


# ── 판정 공용 ──


_Result = Literal["pass", "warn", "block", "unverified"]


def _result(name: CheckName, result: _Result, target: str | None, detail: str) -> CheckResult:
    """불변식 이름을 고정한 CheckResult. 이름 오타는 이 함수의 인자 타입이 잡습니다."""
    return CheckResult(name=name, result=result, target=target, detail=detail)


def _passed(name: CheckName, detail: str) -> CheckResult:
    """불변식 하나의 pass 한 건. target은 없습니다."""
    return _result(name, "pass", None, detail)


def _settled(
    name: CheckName, results: Sequence[CheckResult], passed_detail: str
) -> list[CheckResult]:
    """결과가 하나도 없으면 그 불변식의 pass 한 건, 있으면 그대로 target 정렬(C11)."""
    if not results:
        return [_passed(name, passed_detail)]
    return sorted(results, key=_target)


def _target(result: CheckResult) -> str:
    """같은 불변식 안의 정렬 키. target이 없는 결과는 앞으로 옵니다."""
    return result.target or ""


# ── consumer_range ──


def _range_result(
    consumer: str,
    dependency: Dependency,
    current_version: str | None,
    external_ref: str | None,
    proposed: Mapping[str, str],
    pending: set[str],
) -> CheckResult:
    """의존 항목 하나의 판정(C11 표의 순서). external_ref는 제공자가 externals일 때만 있습니다."""
    target = f"{consumer}{_CONSUMER_ARROW}{dependency.unit}"
    range_text = dependency.range
    if range_text is None:
        return _result("consumer-range", "pass", target, "범위 미지정")
    if not _is_readable_range(range_text):
        return _result("consumer-range", "warn", target, f"범위 해석 불가: {range_text}")
    if dependency.unit in pending:
        return _result("consumer-range", "warn", target, "제공자 수준 미정")
    version = current_version
    if external_ref is not None:
        version = _external_version(external_ref)
        if version is None:
            detail = (
                f"externals.ref에서 버전을 못 뽑았습니다 (external-version-unknown): {external_ref}"
            )
            return _result("consumer-range", "warn", target, detail)
    if version is not None and not range_contains(range_text, version):
        return _result("consumer-range", "warn", target, "현재도 범위 밖")
    proposal = proposed.get(dependency.unit)
    if proposal is not None and not range_contains(range_text, proposal):
        return _result("consumer-range", "warn", target, f"제안 {proposal}가 범위 밖 → 전이")
    return _result("consumer-range", "pass", target, _IN_RANGE)


def _is_readable_range(range_text: str) -> bool:
    """PEP 440 범위 문법으로 읽히는지. npm `^`·`workspace:*` 같은 표기는 읽히지 않습니다(Q3)."""
    try:
        check_range_syntax(range_text)
    except RangeSyntaxError:
        return False
    return True


def _external_version(ref: str) -> str | None:
    """ref 끝에서 버전을 뽑아 정규화합니다. 형식이 맞지 않거나 PEP 440이 아니면 None입니다."""
    match = _EXTERNAL_VERSION.search(ref)
    if match is None:
        return None
    try:
        return canonical(match.group("v"))
    except VersionFormatError:
        return None


def with_unreadable_new_providers(
    results: Sequence[CheckResult], unreadable_new: Collection[str]
) -> list[CheckResult]:
    """`consumer_range` 결과에서 현재 버전을 읽지 못한 신규 단위를 가리키는 항목을 그 사실을 알리는
    warn으로 바꿉니다. 개수·target·순서는 그대로입니다.

    신규 단위는 수준을 정할 일이 없어 pending이 아니고(A31), 제안값은 현재 버전입니다(A32).
    그 값을 읽지 못한 제공자는 `consumer_range`가 "현재도 범위 밖"만 건너뛰고 볼 제안값이 없으니
    통과로 남습니다. 현재 버전을 읽을 수 없다는 사실은 그 단위의 `manifest-unreadable` 질문이
    이미 알리므로(A27 방식) 여기서는 질문을 내지 않고 이 결과의 detail에만 적습니다. 범위가 없거나
    읽을 수 없는 항목은 현재 버전과 비교할 일이 없어 그대로 둡니다.
    """
    return [_rejudged(result, unreadable_new) for result in results]


def _rejudged(result: CheckResult, unreadable_new: Collection[str]) -> CheckResult:
    """통과로 남은 의존 항목 가운데 제공자가 unreadable_new인 것을 warn으로, 나머지는 그대로 돌려줍니다."""
    target = result.target or ""
    _, _, provider = target.partition(_CONSUMER_ARROW)
    if result.name != "consumer-range" or result.detail != _IN_RANGE:
        return result
    if provider not in unreadable_new:
        return result
    detail = _UNREADABLE_NEW_PROVIDER.format(provider=provider)
    return _result("consumer-range", "warn", target, detail)


# ── single_source ──


def _mirror_mismatch(unit: Unit, facts: UnitFacts) -> CheckResult | None:
    """current와 다른 미러가 있으면 block. current를 읽지 못했으면 비교할 수 없어 None입니다."""
    current, source = facts.current, unit.version.file
    if current is None or source is None:
        return None
    # 값을 읽지 못한 미러(None)는 "다른 값"이 아니므로 비교에서 뺍니다.
    different = [
        (mirror.file, value)
        for mirror in facts.mirror_values
        if (value := mirror.value) is not None and value != current
    ]
    if not different:
        return None
    values = ", ".join(f"{file}={value}" for file, value in different)
    return _result("single-source", "block", unit.id, f"{source}={current}, {values}")


# ── one_commit_one_unit ──


def _nested_paths(units: Sequence[Unit]) -> list[CheckResult]:
    """어느 한 단위의 path가 다른 단위의 path를 담는 쌍마다 warn. "."은 모든 단위를 담습니다."""
    failures: list[CheckResult] = []
    for first, second in itertools.combinations(units, 2):
        if _contains(first.path, second.path) or _contains(second.path, first.path):
            target = ", ".join(sorted((first.id, second.id)))
            detail = (
                f"{first.id}({first.path})와 {second.id}({second.path})의 경로가 서로 포함됩니다"
            )
            failures.append(_result("one-commit-one-unit", "warn", target, detail))
    return failures


def _contains(outer: str, inner: str) -> bool:
    """inner가 outer 안에 있고 같은 경로는 아닌지. 같은 경로는 duplicate-path 검증이 막습니다."""
    outer_path, inner_path = PurePosixPath(outer), PurePosixPath(inner)
    return inner_path != outer_path and inner_path.is_relative_to(outer_path)


def _scope_warnings(commit_scope: str) -> list[CheckResult]:
    """commit_scope에 {id} 자리 표시자가 없으면 warn 한 건. "{{id}}"는 리터럴 중괄호라 아닙니다."""
    names = {name for _, name, _, _ in Formatter().parse(commit_scope) if name is not None}
    if _SCOPE_PLACEHOLDER in names:
        return []
    detail = f"commit_scope에 {{{_SCOPE_PLACEHOLDER}}}가 없습니다: {commit_scope!r}"
    return [_result("one-commit-one-unit", "warn", None, detail)]


# ── changed_same_version ──


def _version_result(change: UnitChange, facts: UnitFacts | None) -> CheckResult | None:
    """변경 파일이 있는 단위 하나의 결과. 변경이 없거나 버전이 다르면 None입니다.

    신규 단위는 pass 결과 한 건으로 남기고 detail에 그 사실을 적습니다. 다른 단위의 경고·
    확인 못 함과 함께 남아야 하므로, 결과가 없을 때 불변식마다 내는 pass 한 건으로
    대신하지 않습니다.
    """
    if not change.changed_files:
        return None
    if change.is_new:
        return _result("changed-same-version", "pass", change.unit_id, ABSENT_FROM_BASELINE)
    if change.baseline_version is None:
        return _unverified(
            change.unit_id, "baseline 시점의 버전을 읽을 수 없어 비교하지 못했습니다"
        )
    current = None if facts is None else facts.current
    if current is None:
        return _unverified(change.unit_id, "현재 버전을 읽을 수 없어 비교하지 못했습니다")
    if not _same_version(change.baseline_version, current):
        return None
    return _result(
        "changed-same-version", "warn", change.unit_id, "코드가 바뀌었는데 버전이 그대로"
    )


def _unverified(unit_id: str, reason: str) -> CheckResult:
    return _result("changed-same-version", "unverified", unit_id, reason)
