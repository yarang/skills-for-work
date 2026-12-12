"""전이·신규 행 초안과 행 번호·층·칸 조립 (설계서 C13 규칙 6~9, A31).

`rf.plan.build_plan`이 결정된 변경 목록에 전이·신규 행을 더하고(`build_drafts`),
부분 그래프의 위상 층과 행 번호를 매겨 최종 `Row` 목록을 만들 때(`build_rows`) 씁니다.
단위 간선(`unit_edges`)과 현재 버전 사전(`current_versions`)도 함께 둡니다.
어느 함수도 저장소에 쓰지 않습니다.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import PurePosixPath

from rf.decide import FACT, INITIAL, PLANNED, Change, make_question
from rf.graph import topo_layers
from rf.impact import Transfer, propagate
from rf.planmodel import Level, RangeUpdate, Row, RowKind
from rf.report import OpenQuestion
from rf.scanmodel import UnitFacts
from rf.spec import Spec, Unit, effective_initial

_ROOT = "."
_UNDECIDED_MESSAGE = "{unit}의 version.file이 정해지지 않았습니다"
_TRANSFER_WHY = "{provider} {version}가 범위 {range} 밖"


@dataclass(frozen=True, slots=True)
class Draft:
    """행 번호를 매기기 전의 행."""

    unit: Unit
    kind: RowKind
    from_version: str | None
    to_version: str | None
    level: Level
    changed_files: tuple[str, ...] = ()
    range_updates: tuple[RangeUpdate, ...] = ()


# ── 전이 행과 신규 행 (C13 규칙 6·7) ──


def build_drafts(
    spec: Spec,
    decided: Sequence[Change],
    proposals: Mapping[str, str],
    facts: Mapping[str, UnitFacts],
    blocked: bool,
) -> tuple[list[Draft], list[OpenQuestion]]:
    """순환이면 행을 만들지 않습니다. 아니면 변경·신규 행에 전이를 더합니다."""
    if blocked:
        return [], []
    planned = [unit for unit in spec.units if unit.status == PLANNED]
    drafts = [_change_draft(change) for change in decided]
    drafts += [_new_draft(unit) for unit in planned]
    transfers = propagate(
        spec, current_versions(facts), proposals, _layers(spec), spec.conventions.pre_1_0_breaking
    )
    drafts += _transfer_drafts(spec, drafts, transfers.transfers, facts)
    updates = _range_updates(transfers.transfers)
    questions = [_undecided_question(unit) for unit in planned if unit.version.file is None]
    return [_with_updates(draft, updates.get(draft.unit.id, ())) for draft in drafts], questions


def _change_draft(change: Change) -> Draft:
    """변경 파일이 있는 단위의 행. baseline에 없던 단위는 신규 행입니다 (A31)."""
    kind: RowKind = "신규" if change.change.is_new else "변경"
    return Draft(
        change.unit,
        kind,
        change.from_version,
        change.to_version,
        change.level,
        tuple(change.change.changed_files),
    )


def _new_draft(unit: Unit) -> Draft:
    """planned 단위는 `from=None`, `to=effective_initial`, 수준 initial [사실]."""
    level = Level(value=INITIAL, basis=FACT, why=PLANNED)
    return Draft(unit, "신규", None, effective_initial(unit), level)


def _transfer_drafts(
    spec: Spec,
    drafts: Sequence[Draft],
    transfers: Sequence[Transfer],
    facts: Mapping[str, UnitFacts],
) -> list[Draft]:
    """Transfer의 소비자에 행이 아직 없고 제안값이 있으면 전이 행을 만듭니다."""
    units = {unit.id: unit for unit in spec.units}
    current = current_versions(facts)
    having_rows = {draft.unit.id for draft in drafts}
    added: dict[str, Draft] = {}
    for transfer in transfers:
        consumer = transfer.consumer
        if consumer in having_rows or consumer in added or transfer.consumer_to is None:
            continue
        why = _TRANSFER_WHY.format(
            provider=transfer.provider, version=transfer.provider_to, range=transfer.range
        )
        added[consumer] = Draft(
            units[consumer],
            "전이",
            current.get(consumer),
            transfer.consumer_to,
            Level(value="patch", basis=FACT, why=why),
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


def _with_updates(draft: Draft, updates: tuple[RangeUpdate, ...]) -> Draft:
    return replace(draft, range_updates=updates) if updates else draft


def current_versions(facts: Mapping[str, UnitFacts]) -> dict[str, str | None]:
    return {unit_id: unit_facts.current for unit_id, unit_facts in facts.items()}


def _undecided_question(unit: Unit) -> OpenQuestion:
    return make_question("undecided", unit.id, _UNDECIDED_MESSAGE.format(unit=unit.id))


# ── 행 번호·층·칸 (C13 규칙 8·9) ──


def unit_edges(spec: Spec) -> list[tuple[str, str]]:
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
    return topo_layers({unit.id for unit in spec.units}, unit_edges(spec))


def build_rows(spec: Spec, drafts: Sequence[Draft]) -> list[Row]:
    """행 부분 그래프에서 층을 계산하고 (layer, id) 순서로 1부터 번호를 매깁니다."""
    row_ids = {draft.unit.id for draft in drafts}
    drafts_by_id = {draft.unit.id: draft for draft in drafts}
    edges = [edge for edge in unit_edges(spec) if set(edge) <= row_ids]
    layers = topo_layers(row_ids, edges)
    layer_of = {unit_id: index for index, layer in enumerate(layers, 1) for unit_id in layer}
    ordered = sorted(row_ids, key=lambda unit_id: (layer_of[unit_id], unit_id))
    number_of = {unit_id: number for number, unit_id in enumerate(ordered, 1)}
    return [
        _row(number_of[unit_id], layer_of[unit_id], drafts_by_id[unit_id], number_of, spec)
        for unit_id in ordered
    ]


def _row(number: int, layer: int, draft: Draft, number_of: Mapping[str, int], spec: Spec) -> Row:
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
