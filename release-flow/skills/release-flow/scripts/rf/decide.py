"""변경 행의 수준 결정과 levels.json 검증 (설계서 C12, C13 규칙 3~5, A30·A31·A33, D8).

`rf.plan.build_plan`이 변경 단위를 모으고(`collect_changes`) 각 변경 행의 올림 수준과 제안값을
정할 때(`decide_changes`) 쓰는 내부 계산입니다. `levels.json`의 항목 검증(`reject_levels`)과
공통 상수(`PLANNED`, `INITIAL`, `FACT`) 및 질문 생성 도우미(`make_question`)도 여기 둡니다.
어느 함수도 저장소에 쓰지 않습니다.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from rf.errors import LevelsError, PrereleaseBumpError
from rf.gitq import Git
from rf.impact import UnitChange, unit_changes
from rf.planmodel import ABSENT_FROM_BASELINE, Level, LevelEntry, LevelsFile
from rf.report import CheckResult, OpenQuestion, QuestionCode
from rf.scanmodel import UnitFacts
from rf.spec import Spec, Unit
from rf.versions import _same_version, bump, level_between

PLANNED = "planned"
INITIAL: Literal["initial"] = "initial"
FACT: Literal["fact"] = "fact"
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


@dataclass(frozen=True, slots=True)
class Change:
    """변경 파일이 있는 단위 하나의 수준 결정 (C13 규칙 5)."""

    unit: Unit
    change: UnitChange
    from_version: str | None
    to_version: str | None
    level: Level
    already_bumped: bool = False
    questions: tuple[OpenQuestion, ...] = ()


def collect_changes(
    spec: Spec, git: Git | None, failure_reasons: Mapping[str, str] | None = None
) -> tuple[dict[str, UnitChange], list[OpenQuestion]]:
    """git이 없으면 영향 분석 없이 existing 단위마다 git-unavailable 질문 (C13 규칙 3)."""
    if git is None:
        return {}, [
            make_question("git-unavailable", unit.id, _GIT_UNAVAILABLE_MESSAGE.format(unit=unit.id))
            for unit in spec.units
            if unit.status == "existing"
        ]
    return unit_changes(spec, git, baseline_failure_reasons=failure_reasons)


def is_blocked(checks: Sequence[CheckResult]) -> bool:
    """순환이 있어 행을 만들지 말아야 하는지 (C13 규칙 4). checks[0]은 언제나 provider-first입니다."""
    return checks[0].result == "block"


def decide_changes(
    spec: Spec,
    changes: Mapping[str, UnitChange],
    facts: Mapping[str, UnitFacts],
    levels: LevelsFile | None,
) -> list[Change]:
    """변경 파일이 있는 단위의 수준을 정하고 levels.json 규칙으로 거절합니다 (C12, 규칙 5)."""
    decided = [
        _decide(
            unit, changes[unit.id], facts.get(unit.id), levels, spec.conventions.pre_1_0_breaking
        )
        for unit in spec.units
        if unit.id in changes and changes[unit.id].changed_files
    ]
    decidable = {c.unit.id for c in decided if not c.already_bumped}
    reject_levels(levels, decidable, collect_fresh_ids(decided))
    return decided


def collect_fresh_ids(decided: Sequence[Change]) -> set[str]:
    """baseline에 없던 단위, 곧 신규 행의 id (A30·A31)."""
    return {change.unit.id for change in decided if change.change.is_new}


def collect_unreadable_new(decided: Sequence[Change]) -> set[str]:
    """현재 버전을 읽지 못한 신규 단위의 id. 신규 행의 from·to는 현재 버전이라 from이 None이면 읽지 못한 것입니다."""
    return {
        change.unit.id for change in decided if change.change.is_new and change.from_version is None
    }


def reject_levels(levels: LevelsFile | None, decidable_ids: set[str], fresh_ids: set[str]) -> None:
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


# ── 변경 행의 수준 (C13 규칙 5, C12) ──


def _decide(
    unit: Unit,
    change: UnitChange,
    facts: UnitFacts | None,
    levels: LevelsFile | None,
    pre_1_0_breaking: Literal["minor", "major"],
) -> Change:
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


def _bumped(unit: Unit, change: UnitChange, baseline_version: str, current: str) -> Change:
    """이미 올린 행: `level_between` 결과가 수준, 내려갔거나 같으면 수준 없음."""
    level_value = level_between(baseline_version, current)
    why = (
        f"{baseline_version} → {current}로 이미 올라 있습니다"
        if level_value
        else "버전이 내려가거나 같음"
    )
    level = Level(value=level_value, basis=FACT, why=why)
    return Change(unit, change, baseline_version, current, level, already_bumped=True)


def _fresh(unit: Unit, change: UnitChange, current: str | None) -> Change:
    """baseline에 없던 단위의 신규 행 (A31): 현재 → 현재로 올리지 않고 수준은 initial [사실].

    비교할 baseline이 없으니 수준을 정할 일이 없어 질문도 내지 않습니다.
    """
    level = Level(value=INITIAL, basis=FACT, why=ABSENT_FROM_BASELINE)
    return Change(unit, change, current, current, level)


def _undecided(unit: Unit, change: UnitChange, current: str | None) -> Change:
    """수준 미정인 변경 행: 계약 일치가 있으면 모델에게, 없으면 사람에게 묻습니다 (D8)."""
    code: QuestionCode = "level-needs-estimate" if change.contract_matched else "level-needs-user"
    # 파일 목록은 행의 level.why와 changed_files에 있으니 질문에는 개수만 적습니다 (A33).
    message = _LEVEL_UNDECIDED_MESSAGE.format(
        unit=unit.id, n=len(change.changed_files), k=len(change.contract_matched)
    )
    level = Level(value=None, basis="estimate", why=change.summary)
    return Change(
        unit, change, current, None, level, questions=(make_question(code, unit.id, message),)
    )


def _ignored_estimate(unit: Unit, change: UnitChange, current: str | None) -> Change:
    """계약이 없거나 일치 파일이 없는 행의 estimate는 무시하고 사람에게 묻습니다 (D8)."""
    ignored = make_question(
        "estimate-ignored", unit.id, _ESTIMATE_IGNORED_MESSAGE.format(unit=unit.id)
    )
    undecided = _undecided(unit, change, current)
    return replace(undecided, questions=(ignored, *undecided.questions))


def _leveled(
    unit: Unit,
    change: UnitChange,
    current: str | None,
    entry: LevelEntry,
    pre_1_0_breaking: Literal["minor", "major"],
) -> Change:
    """levels.json의 수준을 적용해 제안값을 올립니다. 못 올리면 제안값 없이 질문만 남깁니다."""
    level = Level(value=entry.value, basis=entry.basis, why=entry.why)
    if current is None:
        return Change(unit, change, None, None, level)
    try:
        to = bump(current, entry.value, pre_1_0_breaking)
    except PrereleaseBumpError as e:
        message = _PRERELEASE_MESSAGE.format(unit=unit.id, reason=e)
        return Change(
            unit,
            change,
            current,
            None,
            level,
            questions=(make_question("prerelease-bump", unit.id, message),),
        )
    return Change(unit, change, current, to, level)


def make_question(code: QuestionCode, unit: str | None, message: str) -> OpenQuestion:
    return OpenQuestion(code=code, unit=unit, message=message)
