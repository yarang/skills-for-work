"""levels.json과 plan.json (설계서 C12, C13).

`build_plan`은 저장소·명세·levels.json·git을 모아 계획을 만듭니다. 같은 입력이면
같은 계획이 나오도록 시각·난수를 쓰지 않고 모든 목록을 정렬합니다. 저장소는
읽기만 하고, git 호출은 주입받은 `Git`으로만 합니다. 실패는 예외로 알립니다
(`SpecError`·`LevelsError` → 종료 2).

plan.json·levels.json의 모델과 `dump_plan`·`load_plan`은 `rf.planmodel`에 있고, 여기서
그대로 다시 내보냅니다. 변경 행의 수준 결정은 `rf.decide`, 전이·신규 행과 행 조립은
`rf.rows`에 있으며 바깥은 계속 `from rf.plan import ...`로 씁니다.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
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
from rf.decide import (
    PLANNED,
    collect_changes,
    collect_fresh_ids,
    collect_unreadable_new,
    decide_changes,
    is_blocked,
    make_question,
    reject_levels,
)
from rf.errors import (
    LevelsError,
    RangeSyntaxError,
    SpecError,
    VersionFormatError,
)
from rf.gitq import Git
from rf.graph import find_cycle
from rf.impact import UnitChange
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
from rf.report import SEVERITY, CheckResult, Mismatch, OpenQuestion, ValidationIssue
from rf.rows import (
    build_drafts,
    build_rows,
    current_versions,
    unit_edges,
)
from rf.scan import ScanResult, infer_spec, merge_scan
from rf.spec import Spec, Unit, effective_initial, parse_spec, validate_spec
from rf.versions import range_contains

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
_NO_SPEC_MESSAGE = "release-flow.toml이 없어 스캔 추정으로 계획했습니다"
_NEW_MODE_MESSAGE = "명세도 매니페스트도 없어 신규 모드로 계획했습니다"
_UNCHANGED_REASON = "baseline 이후 변경 없음"
_UNCHANGED_MET = "; 제공자 {provider} {version}가 범위 {range} 충족"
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
    if all(unit.status == PLANNED for unit in scan.spec.units):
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


# ── build_plan: 모드 (C13 규칙 1·2) ──


def _plan_without_spec(repo: Path, levels: LevelsFile | None, git: Git | None) -> Plan:
    """명세가 없으면 `infer_spec`로 단위를 추정합니다.

    명세 출처는 여기서 정해집니다. 단위가 있으면 "inferred", 없으면 "none"입니다.
    추정한 단위가 있으면 levels.json도 명세가 있을 때와 같은 규칙(C12)으로 적용·거절합니다.
    """
    spec, questions = infer_spec(repo)
    if spec is None:
        questions.append(make_question("new-mode", None, _NEW_MODE_MESSAGE))
        structure = Structure(units=[], dependencies=[], undecided=[])
        return _finish("new", "none", git, [], [], [], [], questions, structure)
    questions.append(make_question("no-spec", None, _NO_SPEC_MESSAGE))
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
    changes, found = collect_changes(spec, git, scan.baseline_failure_reasons)
    decided = decide_changes(spec, changes, scan.facts, levels)
    proposals = {c.unit.id: c.to_version for c in decided if c.to_version is not None}
    # 신규 행(A31)은 올라가지 않았으니 전이의 시작점과 "범위 충족" 설명의 제공자가 되지 않으며(A32),
    # 수준을 정할 일이 없어 pending도 아닙니다.
    fresh = collect_fresh_ids(decided)
    pending = {c.unit.id for c in decided if c.to_version is None} - fresh
    checks = _checks(spec, scan, changes, proposals, pending, collect_unreadable_new(decided))
    raised = {unit_id: to for unit_id, to in proposals.items() if unit_id not in fresh}
    drafts, new_questions = build_drafts(spec, decided, raised, scan.facts, is_blocked(checks))
    questions = [*questions, *scan.questions, *found, *new_questions]
    questions += [question for change in decided for question in change.questions]
    row_ids = {draft.unit.id for draft in drafts}
    unchanged = _unchanged(spec, changes, raised, row_ids)
    return _finish(
        "existing",
        spec_source,
        git,
        build_rows(spec, drafts),
        checks,
        scan.mismatches,
        unchanged,
        questions,
        None,
        scan.inferred_baselines,
    )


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
            consumer_range(spec, current_versions(scan.facts), proposals, pending), unreadable_new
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
    reject_levels(levels, set(), set())
    checks = _checks(spec, scan, {}, {}, set())
    drafts, questions = build_drafts(spec, [], {}, scan.facts, is_blocked(checks))
    return _finish(
        "new",
        spec_source,
        git,
        build_rows(spec, drafts),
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


# ── run_validate·parse_levels 보조 ──


_EXIT_CODES: dict[str, Literal[0, 1, 3, 4]] = {
    "pass": 0,
    "warn": 1,
    "unverified": 3,
    "block": 4,
}


def _cycle_issue(spec: Spec) -> list[ValidationIssue]:
    """단위 사이 순환이 있으면 code "cycle", loc "units" 한 건, 없으면 빈 목록."""
    cycle = find_cycle({unit.id for unit in spec.units}, unit_edges(spec))
    if cycle is None:
        return []
    message = "순환이 있습니다: " + " → ".join((*cycle, cycle[0]))
    return [ValidationIssue(code=_CYCLE_CODE, loc=_CYCLE_LOC, message=message, severity="error")]


def _is_schema_one(raw: object) -> bool:
    """schema는 정수 1이어야 합니다. JSON의 true는 Python에서 1과 같으므로 따로 거릅니다."""
    return isinstance(raw, int) and not isinstance(raw, bool) and raw == 1
