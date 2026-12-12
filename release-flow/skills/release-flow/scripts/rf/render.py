"""마크다운 렌더 (설계서 C14).

같은 Plan이면 바이트가 같습니다. 저장소에서 온 문자열(id, path, why, target, detail,
message)이 칸에 들어갈 때는 `|`를 `\\|`로, 줄 바꿈을 공백으로 바꿔 표와 줄이
깨지지 않게 합니다(출력 경계). 이스케이프는 줄을 맞추는 함수가 한 번만 합니다.
표 절은 비어 있어도 머리줄을 그대로 두고, 목록 절(변경 없음·열린 질문·미정
항목)은 비어 있으면 `없음` 한 줄을 씁니다.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping, Sequence

from rf.planmodel import ABSENT_FROM_BASELINE, Plan, Row, Structure
from rf.report import SEVERITY, CheckResult

_TITLE = "# 릴리스 계획: "
_NO_SPEC = "none"
_NO_SPEC_TITLE = "(명세 없음)"
_META = "- 모드: {mode}     명세: {source}     기준 커밋: {head}"
_VERDICT = "- 판정: "
_PASS = "통과"
_COUNTS: tuple[tuple[str, str], ...] = (
    ("block", "차단"),
    ("unverified", "확인 못 함"),
    ("warn", "경고"),
)
_NONE = "—"
_EMPTY = "없음"
_SEPARATOR = " · "
_ARROW = " → "
_NO_CURRENT = "→ {proposal}"
_TODO = "버전 올림·CHANGELOG·태그"
_RANGE_UPDATE = "; 범위 갱신: {provider} {range}"
_NEW_TODO = "신규(생성은 2차)·초기 버전 {version}"
# baseline에 없던 기존 단위의 신규 행(A31): 이미 있으니 생성이 아니고 올리지도 않습니다.
_ABSENT_TODO = "baseline에 없던 단위·올리지 않음(현재 {version})"
_NEW_ROW = "신규"
_YES = "예"
_NO = "아니오"
_UNDECIDED = "미정"
_WHOLE = "전체"
_CHECK_HEADERS = ("불변식", "결과", "대상", "내용")
_BREAKDOWN_HEADERS = ("행", "디렉터리", "할 일", "의존 행", "병렬 가능")
_VERSION_HEADERS = ("행", "단위", "종류", "현재 → 제안", "수준", "근거", "태그 / CHANGELOG")
_MISMATCH_HEADERS = ("단위", "필드", "저작값", "추정값")
_INFERENCE_HEADERS = ("단위", "baseline", "근거")
_CHECK_LABELS: Mapping[str, str] = {
    "provider-first": "제공자 먼저",
    "consumer-range": "소비자 범위",
    "single-source": "버전 정본 한 곳",
    "one-commit-one-unit": "한 커밋 한 단위",
    "changed-same-version": "변경 후 버전 그대로",
}
_RESULT_LABELS: Mapping[str, str] = {
    "pass": "통과",
    "warn": "경고",
    "block": "차단",
    "unverified": "확인 못 함",
}
_BASIS_LABELS: Mapping[str, str] = {"fact": "사실", "estimate": "추정", "user": "사용자"}
_STRUCTURE = "## 구조안"
_UNIT_COUNT = "- 단위 수: {count} — {reason}"
_SINGLE_UNIT_REASON = "분리할 근거 없음"
_MULTIPLE_UNITS_REASON = "분리 근거는 단위 표 참고"
_UNIT_HEADERS = ("단위", "디렉터리", "매니페스트", "초기 버전", "분리 근거")
_DEPENDENCY_HEADERS = ("제공자", "소비자", "범위", "선언 방식")
_UNDECIDED_ITEM = "- {item} — 미정 (계획표 경고로 이어짐)"
# str.splitlines가 줄 바꿈으로 보는 문자 전부(C0 줄 바꿈, NEL, LS, PS). 소스에 직접 쓰면
# 포매터가 보이지 않는 문자로 바꿔 읽기 어려워서 코드포인트로 조립합니다.
_LINE_BREAKS = "".join(map(chr, (0x0A, 0x0B, 0x0C, 0x0D, 0x1C, 0x1D, 0x1E, 0x85, 0x2028, 0x2029)))
_NEWLINE = re.compile(r"\r\n|[" + re.escape(_LINE_BREAKS) + "]")


def render(plan: Plan) -> str:
    """같은 Plan이면 바이트가 같습니다. 끝에 개행이 하나 있습니다."""
    lines = [
        f"{_TITLE}{_title_name(plan.spec_source)}",
        "",
        _meta(plan),
        f"{_VERDICT}{_verdict(plan)}",
    ]
    if plan.mode == "new" and plan.structure is not None:
        lines += _structure(plan.structure)
    lines += _body(plan)
    return "\n".join(lines) + "\n"


# ── 머리 셋 ──


def _title_name(spec_source: str) -> str:
    """Plan에는 project.name이 없어 명세 출처로 제목을 씁니다. 명세 없음이면 자리표시자."""
    return _NO_SPEC_TITLE if spec_source == _NO_SPEC else _cell(spec_source)


def _meta(plan: Plan) -> str:
    return _META.format(mode=plan.mode, source=_cell(plan.spec_source), head=_cell(plan.head))


def _verdict(plan: Plan) -> str:
    """pass면 "통과", 아니면 0이 아닌 항목만 "차단 N · 확인 못 함 N · 경고 N"."""
    if plan.verdict == "pass":
        return _PASS
    counts = _counts(plan)
    return _SEPARATOR.join(
        f"{label} {counts[result]}" for result, label in _COUNTS if counts[result]
    )


def _counts(plan: Plan) -> Counter[str]:
    """차단 = block check, 확인 못 함 = unverified check + unverified 질문,
    경고 = warn check + mismatch + warn 질문 + 추정한 baseline (A49)."""
    counts: Counter[str] = Counter(check.result for check in plan.checks)
    for question in plan.open_questions:
        counts[SEVERITY[question.code]] += 1
    counts["warn"] += len(plan.mismatches) + len(plan.baseline_inferences)
    return counts


# ── 몸통: 절 여섯 개 ──


def _body(plan: Plan) -> list[str]:
    layers = Counter(row.layer for row in plan.rows)
    lines = _table(
        "작업 분해", _BREAKDOWN_HEADERS, [_breakdown_row(row, layers) for row in plan.rows]
    )
    lines += _table("버전", _VERSION_HEADERS, [_version_row(row) for row in plan.rows])
    lines += _table("정합성 검사", _CHECK_HEADERS, [_check_row(check) for check in plan.checks])
    lines += _table(
        "불일치 (추정값 ≠ 저작값)",
        _MISMATCH_HEADERS,
        [_line(item.unit, item.field, item.authored, item.scanned) for item in plan.mismatches],
    )
    if plan.baseline_inferences:
        lines += _table(
            "추정한 baseline",
            _INFERENCE_HEADERS,
            [_line(item.unit, item.baseline, item.evidence) for item in plan.baseline_inferences],
        )
    unchanged = [f"- {_cell(entry.id)}: {_cell(entry.reason)}" for entry in plan.unchanged]
    questions = [
        f"- {_cell(item.unit) if item.unit is not None else _WHOLE}: {_cell(item.message)}"
        for item in plan.open_questions
    ]
    lines += _list("변경 없음", unchanged)
    lines += _list("열린 질문", questions)
    return lines


def _breakdown_row(row: Row, layers: Mapping[int, int]) -> str:
    """행, 디렉터리, 할 일, 의존 행, 병렬 가능. 병렬 가능은 같은 층에 다른 행이 있을 때 `예`."""
    depends = (
        _NONE
        if not row.depends_on_rows
        else ", ".join(str(number) for number in row.depends_on_rows)
    )
    parallel = _YES if layers[row.layer] > 1 else _NO
    return _line(str(row.row), row.path, _todo(row), depends, parallel)


def _todo(row: Row) -> str:
    """변경·전이 행은 버전 올림·CHANGELOG·태그에 범위 갱신을 덧붙입니다. 신규 행은 초기 버전을 쓰되,
    baseline에 없던 기존 단위(A31)는 이미 있으니 올리지 않는다는 할 일을 씁니다."""
    if row.kind == _NEW_ROW:
        version = _NONE if row.to_version is None else row.to_version
        if row.level.why == ABSENT_FROM_BASELINE:
            return _ABSENT_TODO.format(version=version)
        return _NEW_TODO.format(version=version)
    text = _TODO
    for update in row.range_updates:
        text += _RANGE_UPDATE.format(provider=update.provider, range=update.range)
    return text


def _version_row(row: Row) -> str:
    """현재 → 제안. from이 없으면 `→ X`, to가 없으면 `X → —`."""
    proposal = _NONE if row.to_version is None else row.to_version
    transition = (
        _NO_CURRENT.format(proposal=proposal)
        if row.from_version is None
        else f"{row.from_version}{_ARROW}{proposal}"
    )
    level = f"{row.level.value or _UNDECIDED} [{_BASIS_LABELS[row.level.basis]}]"
    tag = f"{_NONE if row.tag is None else row.tag} / {row.changelog}"
    return _line(str(row.row), row.id, row.kind, transition, level, row.level.why, tag)


def _check_row(check: CheckResult) -> str:
    return _line(
        _CHECK_LABELS[check.name], _RESULT_LABELS[check.result], check.target, check.detail
    )


# ── 구조안 (신규 모드, new-mode 문서 §4) ──


def _structure(structure: Structure) -> list[str]:
    """계획표 위에 붙는 절: 단위 수, 단위 표, 의존 방향 표, 미정 항목."""
    units = [
        _line(unit.id, unit.path, unit.manifest, unit.initial, unit.why) for unit in structure.units
    ]
    dependencies = [
        _line(dependency.provider, dependency.consumer, dependency.range, dependency.via)
        for dependency in structure.dependencies
    ]
    undecided = [_UNDECIDED_ITEM.format(item=_cell(item)) for item in structure.undecided]
    return [
        "",
        _STRUCTURE,
        _UNIT_COUNT.format(count=len(structure.units), reason=_unit_reason(len(structure.units))),
        *_table("단위", _UNIT_HEADERS, units, level=3),
        *_table("의존 방향", _DEPENDENCY_HEADERS, dependencies, level=3),
        *_list("미정 항목", undecided, level=3),
    ]


def _unit_reason(count: int) -> str:
    """단위가 하나이하면 분리할 근거가 없습니다."""
    return _SINGLE_UNIT_REASON if count <= 1 else _MULTIPLE_UNITS_REASON


# ── 표·목록·칸 ──


def _table(heading: str, headers: Sequence[str], rows: Sequence[str], level: int = 2) -> list[str]:
    """머리말, 머리줄, 구분선, 행. 비어 있어도 머리줄은 그대로 둡니다."""
    return [
        "",
        f"{'#' * level} {heading}",
        _line(*headers),
        "|" + "|".join("---" for _ in headers) + "|",
        *rows,
    ]


def _list(heading: str, items: Sequence[str], level: int = 2) -> list[str]:
    """머리말과 목록. 비어 있으면 `없음` 한 줄."""
    return ["", f"{'#' * level} {heading}", *(items or [_EMPTY])]


def _line(*cells: str | None) -> str:
    """표의 한 줄. 칸 수는 머리줄과 같아야 하므로 None도 `—` 칸으로 남깁니다."""
    return "| " + " | ".join(_cell(cell) for cell in cells) + " |"


def _cell(text: str | None) -> str:
    """칸 안의 줄 바꿈은 공백으로, `|`는 `\\|`로. None은 `—`."""
    if text is None:
        return _NONE
    return _NEWLINE.sub(" ", text).replace("|", "\\|")
