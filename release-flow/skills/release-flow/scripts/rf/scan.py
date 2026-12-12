"""스캔과 소유권 병합 (설계서 C8, 계약 보완 A8·A9, 실사용 시험 반영 A28·A29).

발견(`infer_spec`, 내부 구현은 `rf.discover`)은 저장소를 정렬된 순서로 걸어 저작 필드만 든
명세를 만듭니다. 추정한 id는 C5의 id 규칙에 맞고 서로 겹치지 않습니다. 다른 단위 path 아래의
매니페스트가 정본이 plugin.json이 아니고 버전이 같으면 단위로 두지 않고 그 단위의 미러로
둡니다(A28, `rf._nested`).
병합(`merge_scan`)은 스키마 §4의 소유권 규칙대로 스캔 소유 필드를 다시 계산합니다.
저작값과 다르면 덮어쓰지 않고 `Mismatch`로, 읽을 수 없으면 `OpenQuestion`으로 알립니다.
미러(`rf.mirrors`)는 같은 path의 것만 다시 계산하고, path에 "/"가 든 중첩 미러는 저작값을
그대로 두고 값을 읽습니다(A29).
`implicit_rules[].pattern`은 신뢰하지 않는 입력이라 실행 시간 상한을 두고 `regex`로
실행합니다(ReDoS 방어, A20·A21). 시간을 넘긴 규칙은 그 단위의 남은 파일에 적용하지 않고
`rule-timeout` 질문으로 알립니다.
직렬화(`to_toml`)는 None·빈 배열·빈 표인 키를 뺍니다. 기본값이 있는 필드는 다시 읽으면
원래대로 채워집니다.
결과 모델(`MirrorValue`·`UnitFacts`·`ScanResult`)은 `rf.scanmodel`에 있고 여기서 그대로
다시 내보냅니다. 저장소에서 파일을 읽는 길은 모두 `rf.repofs.read_text` 하나입니다.
어느 함수도 저장소에 쓰지 않습니다.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import replace
from fnmatch import fnmatchcase
from pathlib import Path

import regex  # type: ignore[import-untyped]  # py.typed 없이 배포됨
import tomli_w

from rf.baseline import BaselineOutcome, infer_baseline
from rf.discover import discover_spec
from rf.errors import ManifestParseError, VersionFormatError
from rf.gitq import Git
from rf.manifests import (
    MANIFEST_KINDS,
    normalize_name,
    read_value,
)
from rf.mirrors import scan_mirrors
from rf.repofs import (
    absolute,
    dependencies,
    package_name,
    read_manifests,
    read_text,
    unit_dir,
    walk_files,
)
from rf.report import Mismatch, OpenQuestion
from rf.scanmodel import Manifests, MirrorValue, ScanResult, UnitFacts, UnitScan
from rf.spec import (
    Dependency,
    ImplicitRule,
    Spec,
    Unit,
    effective_key,
)
from rf.versions import check_version_format

__all__ = [
    "RULE_TIMEOUT_SECONDS",
    "MirrorValue",
    "ScanResult",
    "UnitFacts",
    "glob_match",
    "infer_spec",
    "merge_scan",
    "to_toml",
]
"""바깥이 쓰는 이름. 결과 모델은 `rf.scanmodel`에서 가져온 것입니다."""

# implicit 규칙 하나가 파일 하나를 검사할 수 있는 시간(초)입니다 (ReDoS 방어, A21). 실행 중에
# 바꿀 수 있는 값이라 Final이 아니고, 쓰는 쪽은 호출 시점에 이 전역을 읽습니다.
RULE_TIMEOUT_SECONDS: float = 2.0


def infer_spec(repo: Path) -> tuple[Spec | None, list[OpenQuestion]]:
    """단위가 없으면 (None, [...]). 중첩 매니페스트는 상위 단위의 미러입니다(A28)."""
    return discover_spec(repo)


def merge_scan(spec: Spec, repo: Path, git: Git | None) -> ScanResult:
    """스캔 소유 필드를 다시 계산해 명세에 덮어씁니다. 저작 필드는 그대로 둡니다."""
    root = absolute(repo)
    tags = git.tags() if git is not None else ()
    scans = [_scan_unit(root, spec, unit, git, tags) for unit in spec.units]
    index = _name_index(scans)
    unit_ids = {unit.id for unit in spec.units}
    merged = [_merge_dependencies(root, spec, scan, index, unit_ids) for scan in scans]
    return _scan_result(spec, merged)


def to_toml(spec: Spec) -> str:
    """tomli-w. None·빈 배열·빈 표를 제거(계약 보완 A9), "schema = 1"을 맨 앞에 둠."""
    return tomli_w.dumps({"schema": 1, **_pruned_table(spec.model_dump())})


def glob_match(rel: str, pattern: str) -> bool:
    """단위 기준 상대 posix 경로 rel이 글롭 pattern에 맞는지 (계약 보완 A8)."""
    if fnmatchcase(rel, pattern):
        return True
    return pattern.startswith("**/") and fnmatchcase(rel, pattern[3:])


# ── 직렬화(to_toml) 보조 ──


def _pruned_table(table: Mapping[str, object]) -> dict[str, object]:
    """표에서 None·빈 배열·빈 표를 재귀적으로 뺀 복사본. 다 빠진 값은 키째 뺍니다."""
    kept: dict[str, object] = {}
    for key, value in table.items():
        pruned = _pruned_value(value)
        if pruned is not None:
            kept[key] = pruned
    return kept


def _pruned_value(value: object) -> object:
    """표와 배열은 정리한 뒤, 비었으면 None(뺄 값). 나머지 값은 그대로입니다."""
    if isinstance(value, dict):
        return _pruned_table(value) or None
    if isinstance(value, list):
        items = [_pruned_value(item) for item in value]
        return [item for item in items if item is not None] or None
    return value


# ── 병합(merge_scan): 단위 하나의 스캔 소유 필드 ──


def _scan_unit(
    root: Path, spec: Spec, unit: Unit, git: Git | None, tags: Sequence[str]
) -> UnitScan:
    """existing 단위(매니페스트를 발견한 planned 단위 포함)의 status·current·baseline·mirrors를 채웁니다."""
    if unit.status == "planned" and not _manifest_found(root, unit):
        return UnitScan(unit, (), None)
    directory = unit_dir(root, unit)
    manifests = read_manifests(root, directory)
    source = (
        read_text(directory / unit.version.file, root) if unit.version.file is not None else None
    )
    current, questions = _scan_current(unit, source)
    mismatches: list[Mismatch] = []
    authored = unit.version.current
    if authored is not None and current is not None and authored != current:
        mismatches.append(
            Mismatch(unit=unit.id, field="version.current", authored=authored, scanned=current)
        )
    baseline, baseline_mismatch, outcome = _merge_baseline(
        unit, current, spec.conventions.tag_format, git, tags
    )
    if baseline_mismatch is not None:
        mismatches.append(baseline_mismatch)
    mirrors, mirror_values, unreadable = scan_mirrors(root, unit, manifests)
    version = unit.version.model_copy(
        update={"current": current, "baseline": baseline, "mirrors": mirrors}
    )
    facts = UnitFacts(
        current=current,
        mirror_values=mirror_values,
        package_name=package_name(unit.version.file, source),
    )
    merged = unit.model_copy(update={"status": "existing", "version": version})
    return UnitScan(
        merged,
        tuple(manifests),
        facts,
        tuple(mismatches),
        (*questions, *unreadable),
        outcome.inference,
        outcome.failure_reason,
    )


def _manifest_found(root: Path, unit: Unit) -> bool:
    """planned 단위의 path에 version.file(없으면 4종 중 하나)이 있는지."""
    directory = unit_dir(root, unit)
    if unit.version.file is not None:
        return (directory / unit.version.file).is_file()
    return any((directory / kind.file).is_file() for kind in MANIFEST_KINDS)


def _scan_current(unit: Unit, text: str | None) -> tuple[str | None, list[OpenQuestion]]:
    """버전 파일에서 현재 버전을 읽습니다. 못 읽으면 None과 manifest-unreadable 질문.

    버전 문자열이 이 도구가 올리거나 비교할 수 없는 형식(PEP 440이 아니거나 release가
    네 자리 이상)이어도 읽지 못한 것으로 봅니다. 여기서 한 번 막아 뒤의 계획 계산이
    예외로 멈추지 않습니다 (C8).
    """
    file, key = unit.version.file, effective_key(unit)
    if file is None or key is None:
        return None, [_unreadable(unit, "version.file이나 key가 정해지지 않았습니다")]
    if text is None:
        return None, [_unreadable(unit, f"{file}이(가) 없거나 읽을 수 없습니다")]
    try:
        value = read_value(text, file, key)
    except ManifestParseError as e:
        return None, [_unreadable(unit, f"{file}을(를) 파싱할 수 없습니다: {e}")]
    if value is None:
        return None, [_unreadable(unit, f"{file}에 문자열 키 {key}이(가) 없습니다")]
    try:
        check_version_format(value)
    except VersionFormatError as e:
        return None, [_unreadable(unit, f"{file}의 버전 {value!r}을(를) 쓸 수 없습니다: {e}")]
    return value, []


def _unreadable(unit: Unit, reason: str) -> OpenQuestion:
    message = f"{unit.id}의 버전을 읽을 수 없습니다. {reason}"
    return OpenQuestion(code="manifest-unreadable", unit=unit.id, message=message)


def _merge_baseline(
    unit: Unit, current: str | None, tag_format: str, git: Git | None, tags: Sequence[str]
) -> tuple[str | None, Mismatch | None, BaselineOutcome]:
    """① 현재 버전 태그 → ② 존재하는 저작값 → ③ 추정(저작값이 None일 때만). git이 None이면 저작값 유지(Q2)."""
    authored = unit.version.baseline
    if git is None:
        return authored, None, BaselineOutcome()
    scanned, outcome = _scanned_baseline(unit, current, tag_format, git, tags)
    if authored is None or scanned is None or scanned == authored:
        return scanned, None, outcome
    return (
        scanned,
        Mismatch(unit=unit.id, field="version.baseline", authored=authored, scanned=scanned),
        outcome,
    )


def _scanned_baseline(
    unit: Unit, current: str | None, tag_format: str, git: Git, tags: Sequence[str]
) -> tuple[str | None, BaselineOutcome]:
    if current is not None:
        tag = tag_format.format(id=unit.id, version=current)
        if tag in tags:
            return tag, BaselineOutcome()
    authored = unit.version.baseline
    if authored is not None:
        return (authored if git.rev_exists(authored) else None), BaselineOutcome()
    outcome = infer_baseline(unit, current, tag_format, git, tags)
    if outcome.inference is not None:
        return outcome.inference.baseline, outcome
    return None, outcome


# ── 병합(merge_scan): 의존 ──


def _merge_dependencies(
    root: Path,
    spec: Spec,
    scan: UnitScan,
    index: Mapping[str, list[str]],
    unit_ids: set[str],
) -> UnitScan:
    """declared 항목을 다시 계산하고 저작 implicit 항목을 둔 채 규칙으로 찾은 항목을 더합니다."""
    if scan.facts is None:
        return scan
    unit = scan.unit
    declared = _scan_declared(unit, scan.manifests, index)
    implicit = [dependency for dependency in unit.depends_on if dependency.via == "implicit"]
    pairs = {dependency.unit for dependency in declared + implicit}
    additions, questions = _rule_additions(root, spec, unit, unit_ids, pairs)
    return replace(
        scan,
        unit=unit.model_copy(update={"depends_on": [*declared, *implicit, *additions]}),
        mismatches=scan.mismatches + tuple(_range_mismatches(unit.id, implicit, declared)),
        questions=scan.questions + tuple(questions),
    )


def _scan_result(spec: Spec, scans: Sequence[UnitScan]) -> ScanResult:
    return ScanResult(
        spec=spec.model_copy(update={"units": [scan.unit for scan in scans]}),
        facts={scan.unit.id: scan.facts for scan in scans if scan.facts is not None},
        mismatches=[mismatch for scan in scans for mismatch in scan.mismatches],
        questions=[question for scan in scans for question in scan.questions],
        inferred_baselines=[
            scan.inferred_baseline for scan in scans if scan.inferred_baseline is not None
        ],
        baseline_failure_reasons={
            scan.unit.id: scan.baseline_failure_reason
            for scan in scans
            if scan.baseline_failure_reason is not None
        },
    )


def _name_index(scans: Sequence[UnitScan]) -> dict[str, list[str]]:
    """정규화한 패키지 이름 → 단위 id 목록. 이름이 없는 단위는 들어가지 않습니다."""
    index: dict[str, list[str]] = {}
    for scan in scans:
        name = None if scan.facts is None else scan.facts.package_name
        if name is not None:
            index.setdefault(normalize_name(name), []).append(scan.unit.id)
    return index


def _scan_declared(
    unit: Unit, manifests: Manifests, index: Mapping[str, list[str]]
) -> list[Dependency]:
    """4종 매니페스트에서 선언된 의존을 모읍니다. 다른 단 하나의 단위에 맞는 것만 쌍당 하나 둡니다."""
    declared: list[Dependency] = []
    seen: set[str] = set()
    for kind, text in manifests:
        for dependency in dependencies(kind, text):
            targets = [target for target in index.get(dependency.name, []) if target != unit.id]
            if len(targets) == 1 and targets[0] not in seen:
                seen.add(targets[0])
                declared.append(Dependency(unit=targets[0], range=dependency.range, via="declared"))
    return declared


def _range_mismatches(
    unit_id: str, implicit: Sequence[Dependency], declared: Sequence[Dependency]
) -> list[Mismatch]:
    """저작 implicit 항목과 같은 쌍의 declared 범위가 다르면 불일치입니다. 두 항목 모두 남습니다."""
    scanned = {dependency.unit: dependency.range for dependency in declared}
    mismatches: list[Mismatch] = []
    for dependency in implicit:
        declared_range = scanned.get(dependency.unit)
        if dependency.range is None or declared_range is None:
            continue
        if declared_range != dependency.range:
            mismatches.append(
                Mismatch(
                    unit=unit_id,
                    field="depends_on.range",
                    authored=dependency.range,
                    scanned=declared_range,
                )
            )
    return mismatches


def _rule_additions(
    root: Path, spec: Spec, unit: Unit, unit_ids: set[str], pairs: set[str]
) -> tuple[list[Dependency], list[OpenQuestion]]:
    """implicit_rules로 찾은 의존을 더합니다. 그 쌍의 항목이 이미 있으면 더하지 않습니다.

    규칙 하나가 파일 하나를 `RULE_TIMEOUT_SECONDS` 안에 다 검사하지 못하면 그 단위에서 그 규칙을
    남은 파일에 적용하지 않습니다(단위·규칙당 한 번만 기다립니다, A21). 그때까지 찾은 의존은
    실제로 매치한 것이므로 그대로 두고, 다른 규칙과 다른 단위는 계속 처리합니다.
    """
    additions: list[Dependency] = []
    questions: list[OpenQuestion] = []
    for rule in spec.implicit_rules:
        pattern = regex.compile(rule.pattern)
        for rel, text in _rule_texts(root, unit_dir(root, unit), rule):
            captured_units, timed_out = _captured_units(pattern, text)
            for captured in captured_units:
                if captured in unit_ids and captured != unit.id and captured not in pairs:
                    pairs.add(captured)
                    additions.append(
                        Dependency(unit=captured, via="implicit", note=f"rule:{rule.name}: {rel}")
                    )
            if timed_out:
                questions.append(_rule_timeout(unit, rule, rel))
                break
    return additions, questions


def _rule_timeout(unit: Unit, rule: ImplicitRule, rel: str) -> OpenQuestion:
    """규칙이 파일 하나를 시간 안에 다 검사하지 못했다는 질문(unverified, A21)."""
    message = (
        f"{unit.id}의 implicit 규칙 {rule.name}이(가) {rel}을(를) "
        f"{RULE_TIMEOUT_SECONDS:g}초 안에 검사하지 못해 이 단위의 남은 파일에는 적용하지 않았습니다"
    )
    return OpenQuestion(code="rule-timeout", unit=unit.id, message=message)


def _rule_texts(root: Path, directory: Path, rule: ImplicitRule) -> Iterator[tuple[str, str]]:
    """규칙의 files 글롭에 맞는 파일을 경로 순으로 읽습니다(1 MiB 상한, UTF-8 errors="replace").

    저장소 밖으로 풀리는 파일은 `read_text`가 읽지 않으므로 그 내용으로 의존을 찾지 않습니다.
    """
    for rel, path in walk_files(directory):
        if any(glob_match(rel, pattern) for pattern in rule.files):
            text = read_text(path, root, errors="replace")
            if text is not None:
                yield rel, text


def _captured_units(pattern: regex.Pattern[str], text: str) -> tuple[list[str], bool]:
    """text에서 `unit` 이름 그룹 값을 순서대로 모읍니다.

    시간을 넘기면 거기까지 찾은 값과 True를 돌려줍니다(ReDoS 방어, A21). `TimeoutError`는
    `finditer`의 이터레이션 전체에 누적되는 상한이 넘었다는 뜻입니다. 상한은 import 때
    값이 굳지 않도록 호출 시점에 모듈 전역에서 읽습니다.
    """
    found: list[str] = []
    try:
        for match in pattern.finditer(text, timeout=RULE_TIMEOUT_SECONDS):
            captured = match.group("unit")
            if isinstance(captured, str):
                found.append(captured)
    except TimeoutError:
        return found, True
    return found, False
