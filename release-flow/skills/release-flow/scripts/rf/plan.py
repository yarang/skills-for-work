"""levels.json과 plan.json (설계서 C12, C13).

`build_plan`은 저장소·명세·levels.json·git을 모아 계획을 만듭니다. 같은 입력이면
같은 계획이 나오도록 시각·난수를 쓰지 않고 모든 목록을 정렬합니다. 저장소는
읽기만 하고, git 호출은 주입받은 `Git`으로만 합니다. 실패는 예외로 알립니다
(`SpecError`·`LevelsError` → 종료 2).

plan.json·levels.json의 모델과 `dump_plan`·`load_plan`은 `rf.planmodel`에 있고, 여기서
그대로 다시 내보냅니다. 바깥은 계속 `from rf.plan import ...`로 씁니다.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import ValidationError

from rf.checks import (
    changed_same_version,
    consumer_range,
    one_commit_one_unit,
    provider_first,
    single_source,
    with_unreadable_new_providers,
)
from rf.errors import (
    LevelsError,
    PrereleaseBumpError,
    RangeSyntaxError,
    SpecError,
    VersionFormatError,
)
from rf.gitq import Git
from rf.graph import find_cycle, topo_layers
from rf.impact import ABSENT_FROM_BASELINE, Transfer, UnitChange, propagate, unit_changes
from rf.planmodel import (
    BaselineInference,
    Level,
    LevelEntry,
    LevelsFile,
    Plan,
    RangeUpdate,
    Row,
    RowKind,
    Structure,
    StructureDep,
    StructureUnit,
    Unchanged,
    dump_plan,
    load_plan,
)
from rf.report import SEVERITY, CheckResult, Mismatch, OpenQuestion, QuestionCode, ValidationIssue
from rf.scan import ScanResult, UnitFacts, infer_spec, merge_scan
from rf.spec import Spec, Unit, effective_initial, parse_spec, validate_spec
from rf.versions import _same_version, bump, level_between, range_contains

__all__ = [
    "BaselineInference",
    "Level",
    "LevelEntry",
    "LevelsFile",
    "Plan",
    "RangeUpdate",
    "Row",
    "RowKind",
    "Structure",
    "StructureDep",
    "StructureUnit",
    "Unchanged",
    "build_plan",
    "dump_plan",
    "exit_code",
    "load_plan",
    "parse_levels",
    "run_validate",
]
"""바깥이 쓰는 이름. 모델과 직렬화 함수는 `rf.planmodel`에서 가져온 것입니다."""

_OK = 0
_WARNING = 1
_USAGE_ERROR = 2
_BLOCKED = 4
_CYCLE_CODE = "cycle"
_CYCLE_LOC = "units"
_ROOT = "."
_PLANNED = "planned"
_INITIAL: Literal["initial"] = "initial"
_FACT: Literal["fact"] = "fact"
_NO_SPEC_MESSAGE = "release-flow.toml이 없어 스캔 추정으로 계획했습니다"
_NEW_MODE_MESSAGE = "명세도 매니페스트도 없어 신규 모드로 계획했습니다"
_GIT_UNAVAILABLE_MESSAGE = (
    "{unit}의 변경을 비교할 수 없습니다. git을 사용할 수 없어 영향 분석을 하지 않았습니다"
)
_LEVEL_UNDECIDED_MESSAGE = (
    "{unit}의 올림 수준이 정해지지 않았습니다 (변경 파일 {n}개, 계약 일치 {k}개)"
)
_ESTIMATE_IGNORED_MESSAGE = (
    "{unit}의 추정 수준을 무시했습니다. 계약과 일치하는 변경 파일이 없습니다"
)
_PRERELEASE_MESSAGE = "{unit}의 올림 수준을 사람이 정해야 합니다. {reason}"
_UNDECIDED_MESSAGE = "{unit}의 version.file이 정해지지 않았습니다"
_UNCHANGED_REASON = "baseline 이후 변경 없음"
_UNCHANGED_MET = "; 제공자 {provider} {version}가 범위 {range} 충족"
_TRANSFER_WHY = "{provider} {version}가 범위 {range} 밖"
_UNDECIDED_FIELD = "{unit}: version.file"

# ── 공개 API ──


def build_plan(
    repo: Path,
    spec_text: str | None,
    spec_source: str,
    levels: LevelsFile | None,
    git: Git | None,
) -> Plan:
    """같은 입력이면 같은 출력인 순수 함수입니다 (C13 규칙 1~13)."""
    if spec_text is None:
        return _plan_without_spec(repo, levels, git)
    scan = merge_scan(_validated_spec(spec_text), repo, git)
    if all(unit.status == _PLANNED for unit in scan.spec.units):
        return _new_plan(scan, spec_source, levels, git)
    return _existing_plan(scan, spec_source, levels, git)


def parse_levels(text: str) -> LevelsFile:
    """실패 → LevelsError. 모델이 쓰는 입력이므로 경계에서 전부 거절합니다."""
    try:
        document = json.loads(text)
    except json.JSONDecodeError as e:
        raise LevelsError(f"levels.json을 읽을 수 없습니다: {e}") from e
    if not isinstance(document, dict) or not _is_schema_one(document.get("schema")):
        raise LevelsError("levels.json의 schema는 정수 1이어야 합니다")
    fields = {key: value for key, value in document.items() if key != "schema"}
    try:
        return LevelsFile.model_validate(fields)
    except ValidationError as e:
        raise LevelsError(f"levels.json 형식이 맞지 않습니다: {e}") from e


def exit_code(plan: Plan) -> Literal[0, 1, 3, 4]:
    """pass 0, warn 1, unverified 3, block 4."""
    return _EXIT_CODES[plan.verdict]


def run_validate(spec_text: str) -> tuple[list[ValidationIssue], int]:
    """parse_spec → validate_spec → find_cycle. 종료 2·4·1·0."""
    try:
        spec = parse_spec(spec_text)
    except SpecError as e:
        return e.issues, _USAGE_ERROR
    issues = [*validate_spec(spec), *_cycle_issue(spec)]
    errors = [issue for issue in issues if issue.severity == "error"]
    if not errors:
        return issues, _WARNING if issues else _OK
    if len(errors) == 1 and errors[0].code == _CYCLE_CODE:
        return issues, _BLOCKED
    return issues, _USAGE_ERROR


# ── build_plan: 중간 결과 ──

_Verdict = Literal["pass", "warn", "unverified", "block"]


@dataclass(frozen=True, slots=True)
class _Change:
    """변경 파일이 있는 단위 하나의 수준 결정 (C13 규칙 5)."""

    unit: Unit
    change: UnitChange
    from_version: str | None
    to_version: str | None
    level: Level
    already_bumped: bool = False
    questions: tuple[OpenQuestion, ...] = ()


@dataclass(frozen=True, slots=True)
class _Draft:
    """행 번호를 매기기 전의 행."""

    unit: Unit
    kind: RowKind
    from_version: str | None
    to_version: str | None
    level: Level
    changed_files: tuple[str, ...] = ()
    range_updates: tuple[RangeUpdate, ...] = ()


# ── build_plan: 모드 (C13 규칙 1·2) ──


def _plan_without_spec(repo: Path, levels: LevelsFile | None, git: Git | None) -> Plan:
    """명세가 없으면 `infer_spec`로 단위를 추정합니다.

    명세 출처는 여기서 정해집니다. 단위가 있으면 "inferred", 없으면 "none"입니다.
    추정한 단위가 있으면 levels.json도 명세가 있을 때와 같은 규칙(C12)으로 적용·거절합니다.
    """
    spec, questions = infer_spec(repo)
    if spec is None:
        questions.append(_question("new-mode", None, _NEW_MODE_MESSAGE))
        structure = Structure(units=[], dependencies=[], undecided=[])
        return _finish("new", "none", git, [], [], [], [], questions, structure)
    questions.append(_question("no-spec", None, _NO_SPEC_MESSAGE))
    return _existing_plan(merge_scan(spec, repo, git), "inferred", levels, git, questions)


def _validated_spec(spec_text: str) -> Spec:
    """`parse_spec` → `validate_spec`. error가 하나라도 있으면 `SpecError`."""
    spec = parse_spec(spec_text)
    errors = [issue for issue in validate_spec(spec) if issue.severity == "error"]
    if errors:
        detail = "; ".join(f"{issue.loc}: {issue.message}" for issue in errors)
        raise SpecError(errors, f"명세가 올바르지 않습니다: {detail}")
    return spec


# ── build_plan: 모드 existing (C13 규칙 3~12) ──


def _existing_plan(
    scan: ScanResult,
    spec_source: str,
    levels: LevelsFile | None,
    git: Git | None,
    questions: Sequence[OpenQuestion] = (),
) -> Plan:
    """변경·전이·신규 행과 검사, 변경 없음을 모읍니다."""
    spec = scan.spec
    changes, found = _changes(spec, git, scan.baseline_failure_reasons)
    decided = _decided(spec, changes, scan.facts, levels)
    proposals = {c.unit.id: c.to_version for c in decided if c.to_version is not None}
    # 신규 행(A31)은 올라가지 않았으니 전이의 시작점과 "범위 충족" 설명의 제공자가 되지 않으며(A32),
    # 수준을 정할 일이 없어 pending도 아닙니다.
    fresh = _fresh_ids(decided)
    pending = {c.unit.id for c in decided if c.to_version is None} - fresh
    checks = _checks(spec, scan, changes, proposals, pending, _unreadable_new(decided))
    raised = {unit_id: to for unit_id, to in proposals.items() if unit_id not in fresh}
    drafts, new_questions = _drafts(spec, decided, raised, scan.facts, _blocked(checks))
    questions = [*questions, *scan.questions, *found, *new_questions]
    questions += [question for change in decided for question in change.questions]
    row_ids = {draft.unit.id for draft in drafts}
    unchanged = _unchanged(spec, changes, raised, row_ids)
    return _finish(
        "existing",
        spec_source,
        git,
        _rows(spec, drafts),
        checks,
        scan.mismatches,
        unchanged,
        questions,
        None,
        scan.inferred_baselines,
    )


def _changes(
    spec: Spec, git: Git | None, failure_reasons: Mapping[str, str] | None = None
) -> tuple[dict[str, UnitChange], list[OpenQuestion]]:
    """git이 없으면 영향 분석 없이 existing 단위마다 git-unavailable 질문 (C13 규칙 3)."""
    if git is None:
        return {}, [
            _question("git-unavailable", unit.id, _GIT_UNAVAILABLE_MESSAGE.format(unit=unit.id))
            for unit in spec.units
            if unit.status == "existing"
        ]
    return unit_changes(spec, git, baseline_failure_reasons=failure_reasons)


def _blocked(checks: Sequence[CheckResult]) -> bool:
    """순환이 있어 행을 만들지 말아야 하는지 (C13 규칙 4). checks[0]은 언제나 provider-first입니다."""
    return checks[0].result == "block"


def _decided(
    spec: Spec,
    changes: Mapping[str, UnitChange],
    facts: Mapping[str, UnitFacts],
    levels: LevelsFile | None,
) -> list[_Change]:
    """변경 파일이 있는 단위의 수준을 정하고 levels.json 규칙으로 거절합니다 (C12, 규칙 5)."""
    decided = [
        _decide(
            unit, changes[unit.id], facts.get(unit.id), levels, spec.conventions.pre_1_0_breaking
        )
        for unit in spec.units
        if unit.id in changes and changes[unit.id].changed_files
    ]
    decidable = {c.unit.id for c in decided if not c.already_bumped}
    _reject_levels(levels, decidable, _fresh_ids(decided))
    return decided


def _fresh_ids(decided: Sequence[_Change]) -> set[str]:
    """baseline에 없던 단위, 곧 신규 행의 id (A30·A31)."""
    return {change.unit.id for change in decided if change.change.is_new}


def _unreadable_new(decided: Sequence[_Change]) -> set[str]:
    """현재 버전을 읽지 못한 신규 단위의 id. 신규 행의 from·to는 현재 버전이라 from이 None이면 읽지 못한 것입니다."""
    return {
        change.unit.id for change in decided if change.change.is_new and change.from_version is None
    }


def _reject_levels(levels: LevelsFile | None, decidable_ids: set[str], fresh_ids: set[str]) -> None:
    """levels.json 항목은 수준 미정인 「변경」 행의 id여야 합니다 (C12).

    baseline에 없던 단위는 올리지 않으니 수준을 정할 일이 없어 먼저 거절합니다 (A31).
    """
    if levels is None:
        return
    named_fresh = sorted(fresh_ids & set(levels.levels))
    if named_fresh:
        raise LevelsError(f"levels.json 항목이 {ABSENT_FROM_BASELINE}: {', '.join(named_fresh)}")
    stray = sorted(set(levels.levels) - decidable_ids)
    if stray:
        raise LevelsError(
            "levels.json 항목이 수준 미정인 변경 행이 아닙니다 "
            f"(없는 id, 전이·신규 행, 이미 올린 행): {', '.join(stray)}"
        )


# ── build_plan: 변경 행의 수준 (C13 규칙 5, C12) ──


def _decide(
    unit: Unit,
    change: UnitChange,
    facts: UnitFacts | None,
    levels: LevelsFile | None,
    pre_1_0_breaking: Literal["minor", "major"],
) -> _Change:
    """baseline에 없던 단위는 신규 행으로, 이미 올린 행은 사실로, 나머지는 levels.json 규칙(C12)으로
    수준을 정합니다.

    「이미 올림」은 baseline 시점 버전과 현재 버전이 PEP 440으로 다를 때입니다. 표기만
    다른 같은 버전("v0.2.2"와 "0.2.2")은 올리지 않은 변경 행입니다 (C13 규칙 5).
    """
    current = None if facts is None else facts.current
    baseline_version = change.baseline_version
    if change.is_new:
        return _fresh(unit, change, current)
    if (
        baseline_version is not None
        and current is not None
        and not _same_version(baseline_version, current)
    ):
        return _bumped(unit, change, baseline_version, current)
    entry = None if levels is None else levels.levels.get(unit.id)
    if entry is None:
        return _undecided(unit, change, current)
    if not change.contract_matched and entry.basis == "estimate":
        return _ignored_estimate(unit, change, current)
    return _leveled(unit, change, current, entry, pre_1_0_breaking)


def _bumped(unit: Unit, change: UnitChange, baseline_version: str, current: str) -> _Change:
    """이미 올린 행: `level_between` 결과가 수준, 내려갔거나 같으면 수준 없음."""
    level_value = level_between(baseline_version, current)
    why = (
        f"{baseline_version} → {current}로 이미 올라 있습니다"
        if level_value
        else "버전이 내려가거나 같음"
    )
    level = Level(value=level_value, basis=_FACT, why=why)
    return _Change(unit, change, baseline_version, current, level, already_bumped=True)


def _fresh(unit: Unit, change: UnitChange, current: str | None) -> _Change:
    """baseline에 없던 단위의 신규 행 (A31): 현재 → 현재로 올리지 않고 수준은 initial [사실].

    비교할 baseline이 없으니 수준을 정할 일이 없어 질문도 내지 않습니다.
    """
    level = Level(value=_INITIAL, basis=_FACT, why=ABSENT_FROM_BASELINE)
    return _Change(unit, change, current, current, level)


def _undecided(unit: Unit, change: UnitChange, current: str | None) -> _Change:
    """수준 미정인 변경 행: 계약 일치가 있으면 모델에게, 없으면 사람에게 묻습니다 (D8)."""
    code: QuestionCode = "level-needs-estimate" if change.contract_matched else "level-needs-user"
    # 파일 목록은 행의 level.why와 changed_files에 있으니 질문에는 개수만 적습니다 (A33).
    message = _LEVEL_UNDECIDED_MESSAGE.format(
        unit=unit.id, n=len(change.changed_files), k=len(change.contract_matched)
    )
    level = Level(value=None, basis="estimate", why=change.summary)
    return _Change(
        unit, change, current, None, level, questions=(_question(code, unit.id, message),)
    )


def _ignored_estimate(unit: Unit, change: UnitChange, current: str | None) -> _Change:
    """계약이 없거나 일치 파일이 없는 행의 estimate는 무시하고 사람에게 묻습니다 (D8)."""
    ignored = _question("estimate-ignored", unit.id, _ESTIMATE_IGNORED_MESSAGE.format(unit=unit.id))
    undecided = _undecided(unit, change, current)
    return replace(undecided, questions=(ignored, *undecided.questions))


def _leveled(
    unit: Unit,
    change: UnitChange,
    current: str | None,
    entry: LevelEntry,
    pre_1_0_breaking: Literal["minor", "major"],
) -> _Change:
    """levels.json의 수준을 적용해 제안값을 올립니다. 못 올리면 제안값 없이 질문만 남깁니다."""
    level = Level(value=entry.value, basis=entry.basis, why=entry.why)
    if current is None:
        return _Change(unit, change, None, None, level)
    try:
        to = bump(current, entry.value, pre_1_0_breaking)
    except PrereleaseBumpError as e:
        message = _PRERELEASE_MESSAGE.format(unit=unit.id, reason=e)
        return _Change(
            unit,
            change,
            current,
            None,
            level,
            questions=(_question("prerelease-bump", unit.id, message),),
        )
    return _Change(unit, change, current, to, level)


# ── build_plan: 전이 행과 신규 행 (C13 규칙 6·7) ──


def _drafts(
    spec: Spec,
    decided: Sequence[_Change],
    proposals: Mapping[str, str],
    facts: Mapping[str, UnitFacts],
    blocked: bool,
) -> tuple[list[_Draft], list[OpenQuestion]]:
    """순환이면 행을 만들지 않습니다. 아니면 변경·신규 행에 전이를 더합니다."""
    if blocked:
        return [], []
    planned = [unit for unit in spec.units if unit.status == _PLANNED]
    drafts = [_change_draft(change) for change in decided]
    drafts += [_new_draft(unit) for unit in planned]
    transfers = propagate(
        spec, _current(facts), proposals, _layers(spec), spec.conventions.pre_1_0_breaking
    )
    drafts += _transfer_drafts(spec, drafts, transfers.transfers, facts)
    updates = _range_updates(transfers.transfers)
    questions = [_undecided_question(unit) for unit in planned if unit.version.file is None]
    return [_with_updates(draft, updates.get(draft.unit.id, ())) for draft in drafts], questions


def _change_draft(change: _Change) -> _Draft:
    """변경 파일이 있는 단위의 행. baseline에 없던 단위는 신규 행입니다 (A31)."""
    kind: RowKind = "신규" if change.change.is_new else "변경"
    return _Draft(
        change.unit,
        kind,
        change.from_version,
        change.to_version,
        change.level,
        tuple(change.change.changed_files),
    )


def _new_draft(unit: Unit) -> _Draft:
    """planned 단위는 `from=None`, `to=effective_initial`, 수준 initial [사실]."""
    level = Level(value=_INITIAL, basis=_FACT, why=_PLANNED)
    return _Draft(unit, "신규", None, effective_initial(unit), level)


def _transfer_drafts(
    spec: Spec,
    drafts: Sequence[_Draft],
    transfers: Sequence[Transfer],
    facts: Mapping[str, UnitFacts],
) -> list[_Draft]:
    """Transfer의 소비자에 행이 아직 없고 제안값이 있으면 전이 행을 만듭니다."""
    units = {unit.id: unit for unit in spec.units}
    current = _current(facts)
    having_rows = {draft.unit.id for draft in drafts}
    added: dict[str, _Draft] = {}
    for transfer in transfers:
        consumer = transfer.consumer
        if consumer in having_rows or consumer in added or transfer.consumer_to is None:
            continue
        why = _TRANSFER_WHY.format(
            provider=transfer.provider, version=transfer.provider_to, range=transfer.range
        )
        added[consumer] = _Draft(
            units[consumer],
            "전이",
            current.get(consumer),
            transfer.consumer_to,
            Level(value="patch", basis=_FACT, why=why),
        )
    return list(added.values())


def _range_updates(transfers: Sequence[Transfer]) -> dict[str, tuple[RangeUpdate, ...]]:
    """소비자별 범위 갱신. 제공자 순으로 정렬합니다."""
    updates: dict[str, list[RangeUpdate]] = {}
    for transfer in sorted(transfers, key=lambda t: (t.consumer, t.provider)):
        updates.setdefault(transfer.consumer, []).append(
            RangeUpdate(
                provider=transfer.provider, range=transfer.range, provider_to=transfer.provider_to
            )
        )
    return {consumer: tuple(found) for consumer, found in updates.items()}


def _with_updates(draft: _Draft, updates: tuple[RangeUpdate, ...]) -> _Draft:
    return replace(draft, range_updates=updates) if updates else draft


def _current(facts: Mapping[str, UnitFacts]) -> dict[str, str | None]:
    return {unit_id: unit_facts.current for unit_id, unit_facts in facts.items()}


def _undecided_question(unit: Unit) -> OpenQuestion:
    return _question("undecided", unit.id, _UNDECIDED_MESSAGE.format(unit=unit.id))


# ── build_plan: 행 번호·층·칸 (C13 규칙 8·9) ──


def _unit_edges(spec: Spec) -> list[tuple[str, str]]:
    """단위 사이 의존 간선 (제공자, 소비자). externals로 가는 항목은 노드가 아니라서 뺍니다."""
    unit_ids = {unit.id for unit in spec.units}
    return [
        (dependency.unit, unit.id)
        for unit in spec.units
        for dependency in unit.depends_on
        if dependency.unit in unit_ids
    ]


def _layers(spec: Spec) -> list[list[str]]:
    """전체 단위 그래프의 층."""
    return topo_layers({unit.id for unit in spec.units}, _unit_edges(spec))


def _rows(spec: Spec, drafts: Sequence[_Draft]) -> list[Row]:
    """행 부분 그래프에서 층을 계산하고 (layer, id) 순서로 1부터 번호를 매깁니다."""
    row_ids = {draft.unit.id for draft in drafts}
    drafts_by_id = {draft.unit.id: draft for draft in drafts}
    edges = [edge for edge in _unit_edges(spec) if set(edge) <= row_ids]
    layers = topo_layers(row_ids, edges)
    layer_of = {unit_id: index for index, layer in enumerate(layers, 1) for unit_id in layer}
    ordered = sorted(row_ids, key=lambda unit_id: (layer_of[unit_id], unit_id))
    number_of = {unit_id: number for number, unit_id in enumerate(ordered, 1)}
    return [
        _row(number_of[unit_id], layer_of[unit_id], drafts_by_id[unit_id], number_of, spec)
        for unit_id in ordered
    ]


def _row(number: int, layer: int, draft: _Draft, number_of: Mapping[str, int], spec: Spec) -> Row:
    """한 행의 칸을 채웁니다. `depends_on_rows`는 행이 있는 직접 제공자의 행 번호입니다."""
    unit = draft.unit
    to = draft.to_version
    conventions = spec.conventions
    providers = {dependency.unit for dependency in unit.depends_on if dependency.unit in number_of}
    return Row.model_validate(
        {
            "row": number,
            "id": unit.id,
            "path": unit.path,
            "kind": draft.kind,
            "depends_on_rows": sorted(number_of[provider] for provider in providers),
            "layer": layer,
            "from": draft.from_version,
            "to": to,
            "level": draft.level.model_dump(),
            "tag": None if to is None else conventions.tag_format.format(id=unit.id, version=to),
            "changelog": _changelog(unit.path, conventions.changelog),
            "verify": None if unit.check is None else unit.check.verify,
            "changed_files": list(draft.changed_files),
            "range_updates": [update.model_dump() for update in draft.range_updates],
        }
    )


def _changelog(path: str, changelog: str) -> str:
    """루트(".") 단위는 관례 값 그대로, 아니면 path 아래의 posix 경로입니다."""
    if path == _ROOT:
        return changelog
    return str(PurePosixPath(path) / changelog)


# ── build_plan: 검사·변경 없음 (C13 규칙 4·10) ──


def _checks(
    spec: Spec,
    scan: ScanResult,
    changes: Mapping[str, UnitChange],
    proposals: Mapping[str, str],
    pending: set[str],
    unreadable_new: Collection[str] = frozenset(),
) -> list[CheckResult]:
    """C11 순서대로 다섯 불변식을 냅니다. 각 함수가 안에서 target 정렬까지 합니다.

    현재 버전을 읽지 못한 신규 단위(unreadable_new)는 pending이 아니어서 그 제공자의 항목이
    통과로 남으므로, `with_unreadable_new_providers`가 그 사실을 알리는 결과로 바꿉니다.
    """
    return [
        *provider_first(spec),
        *with_unreadable_new_providers(
            consumer_range(spec, _current(scan.facts), proposals, pending), unreadable_new
        ),
        *single_source(spec, scan.facts),
        *one_commit_one_unit(spec),
        *changed_same_version(changes, scan.facts),
    ]


def _unchanged(
    spec: Spec, changes: Mapping[str, UnitChange], proposals: Mapping[str, str], row_ids: set[str]
) -> list[Unchanged]:
    """행이 없는 existing 단위를 담습니다. no-baseline·읽지 못한 단위는 `changes`에 없습니다."""
    unchanged = [
        Unchanged(id=unit.id, reason=_unchanged_reason(unit, proposals))
        for unit in spec.units
        if unit.id in changes and not changes[unit.id].changed_files and unit.id not in row_ids
    ]
    return sorted(unchanged, key=lambda entry: entry.id)


def _unchanged_reason(unit: Unit, proposals: Mapping[str, str]) -> str:
    """제공자가 올랐는데 범위가 충족된 의존마다 그 사실을 덧붙입니다."""
    met = sorted(
        {(d.unit, d.range) for d in unit.depends_on if _is_met(d.unit, d.range, proposals)}
    )
    suffix = "".join(
        _UNCHANGED_MET.format(provider=provider, version=proposals[provider], range=range_text)
        for provider, range_text in met
    )
    return _UNCHANGED_REASON + suffix


def _is_met(provider: str, range_text: str | None, proposals: Mapping[str, str]) -> bool:
    """제공자에게 제안값이 있고 그 값이 범위 안인지. 범위가 없거나 읽을 수 없으면 아닙니다."""
    proposal = proposals.get(provider)
    if proposal is None or range_text is None:
        return False
    try:
        return range_contains(range_text, proposal)
    except (RangeSyntaxError, VersionFormatError):
        return False


# ── build_plan: 모드 new와 계획 조립 (C13 규칙 11~13) ──


def _new_plan(
    scan: ScanResult, spec_source: str, levels: LevelsFile | None, git: Git | None
) -> Plan:
    """모든 단위가 planned이면 신규 행과 구조안을 만듭니다. 순환이면 행을 만들지 않습니다 (규칙 4)."""
    spec = scan.spec
    # planned 단위의 신규 행은 levels.json이 가리킬 수 없으니(C12) 빈 집합과 비교합니다.
    _reject_levels(levels, set(), set())
    checks = _checks(spec, scan, {}, {}, set())
    drafts, questions = _drafts(spec, [], {}, scan.facts, _blocked(checks))
    return _finish(
        "new",
        spec_source,
        git,
        _rows(spec, drafts),
        checks,
        scan.mismatches,
        [],
        questions,
        _structure(spec),
    )


def _structure(spec: Spec) -> Structure:
    """구조안. 단위 표는 명세에 적은 순서(질의 결과) 그대로 두고 나머지는 정렬합니다."""
    units = [
        StructureUnit(
            id=unit.id,
            path=unit.path,
            manifest=unit.version.file,
            initial=effective_initial(unit),
            why=unit.why,
        )
        for unit in spec.units
    ]
    dependencies = sorted(
        (
            StructureDep(provider=d.unit, consumer=unit.id, range=d.range, via=d.via)
            for unit in spec.units
            for d in unit.depends_on
        ),
        key=lambda dep: (dep.provider, dep.consumer, dep.range or "", dep.via),
    )
    undecided = sorted(
        _UNDECIDED_FIELD.format(unit=unit.id) for unit in spec.units if unit.version.file is None
    )
    return Structure(units=units, dependencies=dependencies, undecided=undecided)


def _finish(
    mode: Literal["existing", "new"],
    spec_source: str,
    git: Git | None,
    rows: Sequence[Row],
    checks: Sequence[CheckResult],
    mismatches: Sequence[Mismatch],
    unchanged: Sequence[Unchanged],
    questions: Sequence[OpenQuestion],
    structure: Structure | None,
    baseline_inferences: Sequence[BaselineInference] = (),
) -> Plan:
    """목록을 정렬하고 판정을 정해 plan.json 모델을 만듭니다 (C13 규칙 11·12)."""
    ordered_questions = sorted(
        questions, key=lambda question: (question.unit or "", question.code, question.message)
    )
    ordered_mismatches = sorted(mismatches, key=lambda mismatch: (mismatch.unit, mismatch.field))
    return Plan.model_validate(
        {
            "schema": 1,
            "mode": mode,
            "spec_source": spec_source,
            "head": _head(git),
            "verdict": _verdict(checks, ordered_mismatches, ordered_questions, baseline_inferences),
            "rows": [row.model_dump(by_alias=True) for row in rows],
            "checks": [check.model_dump() for check in checks],
            "mismatches": [mismatch.model_dump() for mismatch in ordered_mismatches],
            "unchanged": [entry.model_dump() for entry in unchanged],
            "open_questions": [question.model_dump() for question in ordered_questions],
            "structure": None if structure is None else structure.model_dump(),
            "baseline_inferences": [inf.model_dump() for inf in baseline_inferences],
        }
    )


def _head(git: Git | None) -> str | None:
    """기준 커밋 (C13). git이 없거나 아직 커밋이 없으면(unborn HEAD) None입니다.

    `git.head()`는 HEAD가 가리키는 커밋이 없는 저장소에서 GitError를 내므로, 부르기 전에
    HEAD가 존재하는 rev인지 봅니다.
    """
    return None if git is None or not git.rev_exists("HEAD") else git.head()


def _verdict(
    checks: Sequence[CheckResult],
    mismatches: Sequence[Mismatch],
    questions: Sequence[OpenQuestion],
    inferences: Sequence[BaselineInference] = (),
) -> _Verdict:
    """위에서부터 처음 맞는 것: block > unverified > warn > pass (C13 규칙 11, A43)."""
    results = {check.result for check in checks}
    severities = {SEVERITY[question.code] for question in questions}
    if "block" in results:
        return "block"
    if "unverified" in results or "unverified" in severities:
        return "unverified"
    if "warn" in results or mismatches or "warn" in severities or inferences:
        return "warn"
    return "pass"


def _question(code: QuestionCode, unit: str | None, message: str) -> OpenQuestion:
    return OpenQuestion(code=code, unit=unit, message=message)


# ── run_validate·parse_levels 보조 ──


_EXIT_CODES: dict[str, Literal[0, 1, 3, 4]] = {
    "pass": 0,
    "warn": 1,
    "unverified": 3,
    "block": 4,
}


def _cycle_issue(spec: Spec) -> list[ValidationIssue]:
    """단위 사이 순환이 있으면 code "cycle", loc "units" 한 건, 없으면 빈 목록."""
    cycle = find_cycle({unit.id for unit in spec.units}, _unit_edges(spec))
    if cycle is None:
        return []
    message = "순환이 있습니다: " + " → ".join((*cycle, cycle[0]))
    return [ValidationIssue(code=_CYCLE_CODE, loc=_CYCLE_LOC, message=message, severity="error")]


def _is_schema_one(raw: object) -> bool:
    """schema는 정수 1이어야 합니다. JSON의 true는 Python에서 1과 같으므로 따로 거릅니다."""
    return isinstance(raw, int) and not isinstance(raw, bool) and raw == 1
