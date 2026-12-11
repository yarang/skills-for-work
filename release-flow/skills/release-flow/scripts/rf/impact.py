"""영향 분석 (설계서 C10).

`unit_changes`는 baseline이 있는 existing 단위마다 baseline 뒤에 바뀐 파일과
계약 일치를 모읍니다. baseline 커밋의 트리에 단위 path가 없었으면 신규 단위로
표시합니다 (A30). `propagate`는 제공자의 제안값이 소비자 범위를 깨면
소비자를 patch로 올리는 전이를 층 순서로 계산합니다. git 호출은 주입받은
`Git`으로만 하고 어느 함수도 저장소에 쓰지 않습니다.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Literal

from rf.errors import ManifestParseError, PrereleaseBumpError, RangeSyntaxError, VersionFormatError
from rf.gitq import Git
from rf.manifests import read_value
from rf.planmodel import ABSENT_FROM_BASELINE
from rf.report import OpenQuestion
from rf.scan import glob_match
from rf.spec import Spec, Unit, effective_key
from rf.versions import bump, check_version_format, range_contains

__all__ = [
    "ABSENT_FROM_BASELINE",
    "Propagation",
    "Transfer",
    "UnitChange",
    "propagate",
    "unit_changes",
]
"""바깥이 쓰는 이름. `ABSENT_FROM_BASELINE`은 plan.json의 `level.why` 값이라 `rf.planmodel`이 정본입니다(A12).

신규 행의 level.why(A31)와 `changed-same-version`의 detail(A32)이 같은 뜻으로 쓰므로 바깥의
`from rf.impact import ABSENT_FROM_BASELINE`을 위해 그대로 다시 내보냅니다.
"""

logger = logging.getLogger(__name__)

_ROOT = "."
# 요약에는 변경 파일과 계약 일치를 각각 앞 20개까지만 적습니다(C10).
_SUMMARY_HEAD = 20


@dataclass(frozen=True, slots=True)
class UnitChange:
    """existing 단위 하나의 baseline 이후 변경.

    `is_new`는 baseline 커밋의 트리에 단위 path 아래 파일이 하나도 없었다는 뜻입니다(A30).
    path는 있는데 매니페스트만 없거나 못 읽은 단위는 신규가 아니고 `baseline_version=None`입니다.
    """

    unit_id: str
    baseline: str | None
    baseline_version: str | None
    changed_files: tuple[str, ...]  # 단위 기준 상대, 정렬
    contract_matched: tuple[str, ...]
    summary: str
    is_new: bool = False


@dataclass(frozen=True, slots=True)
class Transfer:
    """제공자의 제안값이 소비자 범위 밖이라 소비자도 올라야 한다는 기록."""

    consumer: str
    provider: str
    range: str
    provider_to: str
    consumer_to: str | None


@dataclass(frozen=True, slots=True)
class Propagation:
    """전이 계산 뒤의 제안값과 전이 목록."""

    proposed: dict[str, str]
    transfers: tuple[Transfer, ...]


def unit_changes(spec: Spec, git: Git) -> tuple[dict[str, UnitChange], list[OpenQuestion]]:
    """existing이고 baseline이 있는 단위의 변경 파일·계약 일치·요약을 모읍니다.

    planned 단위는 결과에도 질문에도 없습니다. baseline이 없으면 `no-baseline`
    질문을 냅니다. 변경이 없는 단위도 빈 `changed_files`로 결과에 들어가므로
    호출자가 "변경 없음"과 no-baseline을 구분할 수 있습니다.
    """
    changes: dict[str, UnitChange] = {}
    questions: list[OpenQuestion] = []
    for unit in spec.units:
        if unit.status == "planned":
            continue
        baseline = unit.version.baseline
        if baseline is None:
            questions.append(_no_baseline(unit))
            continue
        changes[unit.id] = _unit_change(unit, baseline, git)
    return changes, questions


def propagate(
    spec: Spec,
    current: Mapping[str, str | None],
    proposed: Mapping[str, str],
    layers: Sequence[Sequence[str]],
    pre_1_0_breaking: Literal["minor", "major"],
) -> Propagation:
    """층 순서로 소비자의 의존 항목을 보아 범위가 깨진 소비자를 patch로 올립니다.

    제공자가 단위(`spec.units`)에 있고, 그 제안값이 소비자의 range 안에 있지
    않으면 `Transfer`로 남깁니다. 소비자가 아직 제안값이 없으면 patch로 올리고,
    올릴 수 없으면(`consumer_to=None`) 제안값에 넣지 않아 연쇄가 멈춥니다. externals에
    대한 의존과 범위를 읽을 수 없는 항목은 지나갑니다. 입력 `proposed`는 바꾸지
    않습니다.
    """
    units = {unit.id: unit for unit in spec.units}
    versions = dict(proposed)
    transfers: list[Transfer] = []
    for layer in layers:
        for consumer in layer:
            unit = units.get(consumer)
            if unit is not None:
                transfers.extend(
                    _consumer_transfers(unit, units, current, versions, pre_1_0_breaking)
                )
    return Propagation(proposed=versions, transfers=tuple(transfers))


# ── propagate: 소비자 하나의 전이 ──


def _consumer_transfers(
    consumer: Unit,
    units: Mapping[str, Unit],
    current: Mapping[str, str | None],
    versions: dict[str, str],
    pre_1_0_breaking: Literal["minor", "major"],
) -> list[Transfer]:
    """소비자의 의존 항목 가운데 제안값이 범위를 깨는 것의 Transfer. 새 제안값은 곧 versions에 반영됩니다."""
    transfers: list[Transfer] = []
    for dependency in consumer.depends_on:
        provider = dependency.unit
        provider_to = versions.get(provider)
        range_text = dependency.range
        if provider not in units or provider_to is None or range_text is None:
            continue
        if not _breaks(range_text, provider_to):
            continue
        consumer_to = versions.get(consumer.id)
        if consumer_to is None:
            consumer_to = _patch(current.get(consumer.id), pre_1_0_breaking)
            if consumer_to is not None:
                versions[consumer.id] = consumer_to
        transfers.append(Transfer(consumer.id, provider, range_text, provider_to, consumer_to))
    return transfers


def _breaks(range_text: str, version_text: str) -> bool:
    """제안값이 범위 밖인지. 범위를 읽을 수 없으면 깨지 않은 것으로 봅니다(C10)."""
    try:
        return not range_contains(range_text, version_text)
    except RangeSyntaxError:
        return False


def _patch(version_text: str | None, pre_1_0_breaking: Literal["minor", "major"]) -> str | None:
    """patch로 올린 값. 사전 릴리스·dev·local 버전은 올릴 수 없으므로 None입니다."""
    if version_text is None:
        return None
    try:
        return bump(version_text, "patch", pre_1_0_breaking)
    except PrereleaseBumpError:
        return None


# ── unit_changes: 단위 하나 ──


def _unit_change(unit: Unit, baseline: str, git: Git) -> UnitChange:
    """한 단위의 변경. 파일은 단위 기준 상대 경로로 바꾸고 정렬합니다.

    baseline 커밋에 단위 path가 없었으면 신규 단위로 두어 비교할 baseline 버전을 읽지 않습니다(A30).
    """
    files = tuple(
        sorted(_unit_relative(unit.path, file) for file in git.changed_files(baseline, unit.path))
    )
    matched = _contract_matched(unit, files)
    is_new = not git.has_path(baseline, unit.path)
    return UnitChange(
        unit_id=unit.id,
        baseline=baseline,
        baseline_version=None if is_new else _baseline_version(unit, baseline, git),
        changed_files=files,
        contract_matched=matched,
        summary=_summary(files, matched),
        is_new=is_new,
    )


def _unit_relative(path: str, file: str) -> str:
    """저장소 기준 경로에서 단위 path 접두사를 뗍니다. 루트(".") 단위는 그대로입니다."""
    if path == _ROOT:
        return file
    return file.removeprefix(f"{PurePosixPath(path)}/")


def _contract_matched(unit: Unit, files: Sequence[str]) -> tuple[str, ...]:
    """계약의 public 글롭 가운데 하나라도 맞는 변경 파일. 글롭 규칙은 scan.glob_match(A8)입니다."""
    patterns = () if unit.contract is None else unit.contract.public
    return tuple(file for file in files if any(glob_match(file, pattern) for pattern in patterns))


def _baseline_version(unit: Unit, baseline: str, git: Git) -> str | None:
    """baseline 시점 매니페스트의 버전. 파일이 없거나 읽지 못하거나 쓸 수 없는 형식이면 None입니다.

    None은 `changed_same_version`이 unverified로 보고합니다(C11). 여기서는 별도
    질문을 내지 않고 원인은 로그에만 남깁니다. 쓸 수 없는 형식(PEP 440이 아니거나
    release가 네 자리 이상)은 현재 버전을 읽을 때(rf.scan)와 같은 기준입니다. 여기서
    막지 않으면 그 값을 비교하는 계획 계산이 예외로 멈춥니다.
    """
    file, key = unit.version.file, effective_key(unit)
    if file is None or key is None:
        return None
    text = git.show(baseline, str(PurePosixPath(unit.path) / file))
    if text is None:
        return None
    try:
        value = read_value(text, file, key)
        if value is not None:
            check_version_format(value)
    except ManifestParseError as e:
        logger.warning("%s의 baseline %s 매니페스트를 읽을 수 없습니다: %s", unit.id, baseline, e)
        return None
    except VersionFormatError as e:
        logger.warning(
            "%s의 baseline %s 매니페스트 버전을 쓸 수 없습니다: %s", unit.id, baseline, e
        )
        return None
    return value


def _summary(files: Sequence[str], matched: Sequence[str]) -> str:
    """변경 파일 수와 앞 20개, 넘치면 남은 개수. 계약 일치가 있으면 "/ 계약 일치" 절을 덧붙입니다."""
    rest = len(files) - _SUMMARY_HEAD
    summary = f"변경 파일 {len(files)}개: {_head(files)}"
    if rest > 0:
        summary += f" 외 {rest}개"
    if matched:
        summary += f" / 계약 일치 {len(matched)}개: {_head(matched)}"
    return summary


def _head(items: Sequence[str]) -> str:
    return ", ".join(items[:_SUMMARY_HEAD])


def _no_baseline(unit: Unit) -> OpenQuestion:
    message = f"{unit.id}에 baseline이 없어 변경을 비교할 수 없습니다"
    return OpenQuestion(code="no-baseline", unit=unit.id, message=message)
