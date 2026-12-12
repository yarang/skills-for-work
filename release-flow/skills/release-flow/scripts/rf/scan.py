"""스캔과 소유권 병합 (설계서 C8, 계약 보완 A8·A9, 실사용 시험 반영 A28·A29).

발견(`infer_spec`)은 저장소를 정렬된 순서로 걸어 저작 필드만 든 명세를 만듭니다.
추정한 id는 C5의 id 규칙에 맞고 서로 겹치지 않습니다. 다른 단위 path 아래의 매니페스트가
정본이 plugin.json이 아니고 버전이 같으면 단위로 두지 않고 그 단위의 미러로 둡니다(A28,
`rf._nested`).
병합(`merge_scan`)은 스키마 §4의 소유권 규칙대로 스캔 소유 필드를 다시 계산합니다.
저작값과 다르면 덮어쓰지 않고 `Mismatch`로, 읽을 수 없으면 `OpenQuestion`으로 알립니다.
미러는 같은 path의 것만 다시 계산하고, path에 "/"가 든 중첩 미러는 저작값을 그대로 두고
값을 읽습니다(A29).
`implicit_rules[].pattern`은 신뢰하지 않는 입력이라 실행 시간 상한을 두고 `regex`로
실행합니다(ReDoS 방어, A20·A21). 시간을 넘긴 규칙은 그 단위의 남은 파일에 적용하지 않고
`rule-timeout` 질문으로 알립니다.
직렬화(`to_toml`)는 None·빈 배열·빈 표인 키를 뺍니다. 기본값이 있는 필드는 다시 읽으면
원래대로 채워집니다.
저장소에서 파일을 읽는 길은 모두 `_read_text` 하나입니다. 심볼릭 링크를 따라 해석한 실제 경로가
저장소 루트 밖이면 읽지 않으므로(C8, A18의 남은 제한 해소), 링크된 매니페스트·문서의 내용이
값·의존·질문으로 새어 나가지 않습니다.
어느 함수도 저장소에 쓰지 않습니다.
"""

from __future__ import annotations

import os
import re
import stat as stat_module
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from fnmatch import fnmatchcase
from pathlib import Path
from typing import TypeAlias, TypeVar

import regex  # type: ignore[import-untyped]  # py.typed 없이 배포됨
import tomli_w

from rf._nested import Candidate, Placement, place
from rf.baseline import BaselineOutcome, infer_baseline
from rf.errors import ManifestParseError, VersionFormatError
from rf.gitq import Git
from rf.manifests import (
    MANIFEST_KINDS,
    DeclaredDep,
    ManifestKind,
    declared_dependencies,
    normalize_name,
    read_package_name,
    read_value,
)
from rf.planmodel import BaselineInference
from rf.report import Mismatch, OpenQuestion
from rf.spec import (
    Dependency,
    FileKey,
    ImplicitRule,
    Project,
    Spec,
    Unit,
    VersionSpec,
    effective_key,
)
from rf.versions import check_version_format

_MAX_BYTES = 1024 * 1024
# implicit 규칙 하나가 파일 하나를 검사할 수 있는 시간(초)입니다 (ReDoS 방어, A21). 실행 중에
# 바꿀 수 있는 값이라 Final이 아니고, 쓰는 쪽은 호출 시점에 이 전역을 읽습니다.
RULE_TIMEOUT_SECONDS: float = 2.0
# 이름이 "."로 시작하는 디렉터리도 들어가지 않습니다. .claude-plugin은 발견이 plugin.json만 직접 봅니다.
_EXCLUDED_DIR_NAMES = frozenset({"node_modules", "__pycache__", "target", "dist", "build"})
_ROOT = "."
# C5: id는 ^[a-z0-9][a-z0-9._-]*$ 입니다. 알파벳 밖 문자는 "-"로 바꾸고, 첫 글자가 될 수 없는
# "._-"는 앞에서 뗍니다.
_OUTSIDE_ID = re.compile(r"[^a-z0-9._-]")
_ID_SEPARATORS = "._-"
# path에서도 id가 나오지 않을 때(디렉터리 이름이 "._-"뿐인 경우) 쓰는 바탕 말입니다.
_ID_FALLBACK = "unit"
# (매니페스트 종류, 내용). 읽지 못한 파일은 내용이 None입니다.
_Manifests: TypeAlias = "Sequence[tuple[ManifestKind, str | None]]"
_T = TypeVar("_T")


@dataclass(frozen=True, slots=True)
class MirrorValue:
    file: str
    key: str
    value: str | None


@dataclass(frozen=True, slots=True)
class UnitFacts:
    current: str | None
    mirror_values: tuple[MirrorValue, ...]
    package_name: str | None


@dataclass(frozen=True, slots=True)
class ScanResult:
    spec: Spec  # 병합된 메모리 명세 (파일에 쓰지 않음)
    facts: dict[str, UnitFacts]  # existing 단위 id → 사실
    mismatches: list[Mismatch]
    questions: list[OpenQuestion]
    inferred_baselines: list[BaselineInference] = field(default_factory=list)
    baseline_failure_reasons: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class _UnitScan:
    """한 단위의 병합 중간 결과. facts는 existing 단위에만 있습니다."""

    unit: Unit
    manifests: _Manifests  # 단위 디렉터리의 4종 (있는 것만)
    facts: UnitFacts | None
    mismatches: tuple[Mismatch, ...] = ()
    questions: tuple[OpenQuestion, ...] = ()
    inferred_baseline: BaselineInference | None = None
    baseline_failure_reason: str | None = None


def infer_spec(repo: Path) -> tuple[Spec | None, list[OpenQuestion]]:
    """단위가 없으면 (None, [...]). 중첩 매니페스트는 상위 단위의 미러입니다(A28)."""
    root = _absolute(repo)
    candidates, questions = _candidates(root)
    placement = place(candidates)
    if not placement.units:
        return None, questions
    units = _assemble(root, placement)
    return Spec(project=Project(name=root.name), units=units), questions


def merge_scan(spec: Spec, repo: Path, git: Git | None) -> ScanResult:
    """스캔 소유 필드를 다시 계산해 명세에 덮어씁니다. 저작 필드는 그대로 둡니다."""
    root = _absolute(repo)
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


# ── 발견(infer_spec) 보조 ──


def _unit_directories(root: Path) -> list[Path]:
    """매니페스트를 확인할 디렉터리. 루트 단위는 저장소 전체를 뜻하므로 마지막, 나머지는 경로 순."""
    directories = [directory for directory, _ in _walk(root)]
    return sorted(directories, key=lambda directory: _root_last(_relative(directory, root)))


def _root_last(path: str) -> tuple[bool, str]:
    return path == _ROOT, path


def _candidates(root: Path) -> tuple[list[Candidate], list[OpenQuestion]]:
    """단위 후보를 A10 순서로 모읍니다. 버전 키가 있는 매니페스트가 없는 경로는 후보가
    아니고 `version-key-missing` 질문을 남깁니다."""
    candidates: list[Candidate] = []
    questions: list[OpenQuestion] = []
    for directory in _unit_directories(root):
        manifests = _read_manifests(root, directory)
        if not manifests:
            continue
        candidate = _candidate(root, directory, manifests)
        if candidate is None:
            questions.append(_key_missing(root, directory, manifests))
        else:
            candidates.append(candidate)
    return candidates, questions


def _candidate(root: Path, directory: Path, manifests: _Manifests) -> Candidate | None:
    """directory의 후보. 정본은 버전 키가 있는 매니페스트 중 MANIFEST_KINDS 순서로 첫 번째.

    버전 키가 있는 매니페스트가 하나도 없으면 후보가 아닙니다(C8).
    """
    for kind, text in manifests:
        version = _version_at(kind, text)
        if version is not None:
            return Candidate(
                path=_relative(directory, root),
                source=kind,
                version=version,
                name=_package_name(kind.file, text),
            )
    return None


def _assemble(root: Path, placement: Placement) -> list[Unit]:
    """단위로 남은 후보로 단위를 만듭니다. id는 A10 순서로 지어 서로 겹치지 않습니다(A26).

    미러로 접힌 후보는 id를 쓰지 않으므로, 단위로 남은 후보만 id 규칙을 거칩니다.
    """
    taken_ids: set[str] = set()
    units: list[Unit] = []
    for candidate in placement.units:
        unit_id = _infer_id(root, candidate, taken_ids)
        taken_ids.add(unit_id)
        version = VersionSpec(
            file=candidate.source.file,
            key=candidate.source.key,
            mirrors=placement.mirrors.get(candidate.path, []),
        )
        units.append(Unit(id=unit_id, path=candidate.path, version=version))
    return units


def _read_manifests(root: Path, directory: Path) -> list[tuple[ManifestKind, str | None]]:
    """directory의 4종 매니페스트를 우선순위대로. 있는 파일만 담고, 읽지 못한 파일은 text가 None.

    plugin.json은 `.claude-plugin`의 부모가 단위 경로이므로 다른 3종과 같은 기준으로
    `directory/.claude-plugin/plugin.json`을 봅니다. `.claude-plugin` 안의 다른 파일은 보지 않습니다.
    """
    found: list[tuple[ManifestKind, str | None]] = []
    for kind in MANIFEST_KINDS:
        path = directory / kind.file
        if path.is_file():
            found.append((kind, _read_text(path, root)))
    return found


def _parsed(text: str | None, read: Callable[[str], _T], fallback: _T) -> _T:
    """매니페스트 하나의 내용을 read로 읽습니다. 내용이 없거나 파싱에 실패하면 fallback.

    발견에서 정본 후보를 고를 때, 그리고 정본의 이름과 선언된 의존을 모을 때 씁니다. 병합에서
    파싱에 실패한 매니페스트는 이미 `_scan_current`(정본)·`_scan_mirrors`(보조)가 질문으로
    알렸으므로 여기서는 그 매니페스트가 기여하지 않을 뿐입니다.
    """
    if text is None:
        return fallback
    try:
        return read(text)
    except ManifestParseError:
        return fallback


def _version_at(kind: ManifestKind, text: str | None) -> str | None:
    """그 종류의 기본 키 값. 파싱에 실패하면 None(키가 있는지 확인할 수 없음)."""
    return _parsed(text, lambda content: read_value(content, kind.file, kind.key), None)


def _key_missing(root: Path, directory: Path, manifests: _Manifests) -> OpenQuestion:
    path = _relative(directory, root)
    files = ", ".join(kind.file for kind, _ in manifests)
    message = f"{path}의 매니페스트에 버전 키가 없어 단위로 보지 않습니다: {files}"
    return OpenQuestion(code="version-key-missing", unit=path, message=message)


def _infer_id(root: Path, candidate: Candidate, taken_ids: set[str]) -> str:
    """정본 매니페스트 이름에서 id를 만듭니다. 비었거나 겹치면 path에서 만듭니다.

    어느 쪽이든 C5의 id 규칙에 맞고 taken_ids와 겹치지 않습니다. 그래서 추정한 명세는
    `validate_spec`의 invalid-id·duplicate-id에 걸리지 않습니다.
    """
    from_name = _as_id(normalize_name(candidate.name or ""))
    if from_name and from_name not in taken_ids:
        return from_name
    return _fresh_id(_as_id(_path_id(root, candidate.path)), taken_ids)


def _path_id(root: Path, path: str) -> str:
    """path에서 만든 id의 재료: "/"는 "-"로, 루트(".")면 저장소 디렉터리 이름입니다."""
    if path == _ROOT:
        return normalize_name(root.name)
    return path.replace("/", "-")


def _as_id(raw: str) -> str:
    """raw를 C5의 id 규칙에 맞춥니다: 소문자로, 알파벳 밖 문자는 "-", 앞의 "._-"는 뗍니다.

    이름과 path가 같은 규칙을 거칩니다. 소문자로 바꾸는 것은 이름의 `normalize_name`과
    루트 단위의 처리와 같습니다. 결과는 비어 있거나 id 규칙에 맞습니다.
    """
    return _OUTSIDE_ID.sub("-", raw.lower()).lstrip(_ID_SEPARATORS)


def _fresh_id(base: str, taken_ids: set[str]) -> str:
    """base를 바탕으로 taken_ids와 겹치지 않는 id를 만듭니다.

    겹치면 "-2", "-3" …을 붙이고, base가 비었으면 `_ID_FALLBACK`을 씁니다. taken_ids가
    유한하므로 반드시 끝나고, base가 id 규칙에 맞으면 결과도 맞습니다.
    """
    stem = base or _ID_FALLBACK
    candidate = stem
    number = 1
    while candidate in taken_ids:
        number += 1
        candidate = f"{stem}-{number}"
    return candidate


# ── 병합(merge_scan): 단위 하나의 스캔 소유 필드 ──


def _scan_unit(
    root: Path, spec: Spec, unit: Unit, git: Git | None, tags: Sequence[str]
) -> _UnitScan:
    """existing 단위(매니페스트를 발견한 planned 단위 포함)의 status·current·baseline·mirrors를 채웁니다."""
    if unit.status == "planned" and not _manifest_found(root, unit):
        return _UnitScan(unit, (), None)
    directory = _unit_dir(root, unit)
    manifests = _read_manifests(root, directory)
    source = (
        _read_text(directory / unit.version.file, root) if unit.version.file is not None else None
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
    mirrors, mirror_values, unreadable = _scan_mirrors(root, unit, manifests)
    version = unit.version.model_copy(
        update={"current": current, "baseline": baseline, "mirrors": mirrors}
    )
    facts = UnitFacts(
        current=current,
        mirror_values=mirror_values,
        package_name=_package_name(unit.version.file, source),
    )
    merged = unit.model_copy(update={"status": "existing", "version": version})
    return _UnitScan(
        merged,
        tuple(manifests),
        facts,
        tuple(mismatches),
        (*questions, *unreadable),
        outcome.inference,
        outcome.failure_reason,
    )


def _unit_dir(root: Path, unit: Unit) -> Path:
    return root / unit.path


def _manifest_found(root: Path, unit: Unit) -> bool:
    """planned 단위의 path에 version.file(없으면 4종 중 하나)이 있는지."""
    directory = _unit_dir(root, unit)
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


def _package_name(file: str | None, text: str | None) -> str | None:
    """매니페스트 file의 이름. file이 없거나 4종 밖이거나, 이름이 없거나 파싱에 실패하면 None.

    발견에서는 후보의 정본 이름(id의 재료)을, 병합에서는 단위의 정본 이름(선언된 의존을
    단위에 맞추는 기준)을 읽을 때 씁니다.
    """
    if file is None:
        return None
    return _parsed(text, lambda content: read_package_name(content, file), None)


def _scan_mirrors(
    root: Path, unit: Unit, manifests: _Manifests
) -> tuple[list[FileKey], tuple[MirrorValue, ...], list[OpenQuestion]]:
    """단위의 미러를 정합니다(A29). 저작 중첩 미러가 앞에, 다시 계산한 같은 path 미러가 뒤에 옵니다."""
    nested, nested_values, nested_questions = _scan_nested_mirrors(root, unit)
    same_path, same_values, unreadable = _scan_same_path_mirrors(unit, manifests)
    return [*nested, *same_path], (*nested_values, *same_values), [*nested_questions, *unreadable]


def _scan_nested_mirrors(
    root: Path, unit: Unit
) -> tuple[list[FileKey], list[MirrorValue], list[OpenQuestion]]:
    """저작된 중첩 미러(file에 "/"가 든 것)를 그대로 두고 값을 읽습니다(A29).

    읽지 못한 미러는 목록에 둔 채 질문으로 알리고, 값을 비우고, 다른 미러는 계속 처리합니다.
    """
    mirrors: list[FileKey] = []
    values: list[MirrorValue] = []
    questions: list[OpenQuestion] = []
    directory = _unit_dir(root, unit)
    for mirror in unit.version.mirrors:
        if "/" in mirror.file:  # 같은 path 미러의 file은 디렉터리 이름이 없습니다.
            mirrors.append(mirror)
            value, question = _read_nested_mirror(root, unit, directory, mirror)
            if question is not None:
                questions.append(question)
            elif value is not None:
                values.append(value)
    return mirrors, values, questions


def _read_nested_mirror(
    root: Path, unit: Unit, directory: Path, mirror: FileKey
) -> tuple[MirrorValue | None, OpenQuestion | None]:
    """중첩 미러 파일에서 값을 읽습니다. 파일이 없거나, 파싱에 실패했거나, 키가 없으면 값 대신 질문."""

    def unreadable(reason: str) -> tuple[MirrorValue | None, OpenQuestion | None]:
        question = _unreadable_mirror(unit, "중첩 미러", mirror.file, mirror.key, reason)
        return None, question

    text = _read_text(directory / mirror.file, root)
    if text is None:
        return unreadable(f"{mirror.file}이(가) 없거나 읽을 수 없습니다")
    try:
        value = read_value(text, mirror.file, mirror.key)
    except ManifestParseError as e:
        return unreadable(str(e))
    if value is None:
        return unreadable(f"{mirror.file}에 문자열 키 {mirror.key}이(가) 없습니다")
    return MirrorValue(file=mirror.file, key=mirror.key, value=value), None


def _scan_same_path_mirrors(
    unit: Unit, manifests: _Manifests
) -> tuple[list[FileKey], tuple[MirrorValue, ...], list[OpenQuestion]]:
    """같은 path의 정본 아닌 4종 중 기본 키가 있는 것을 미러로 다시 계산합니다. 저작 같은 path
    미러는 버립니다(A29).

    파싱에 실패한 보조 매니페스트는 미러가 될 수 없고 정본과 같은지도 비교할 수 없으므로
    조용히 넘기지 않고 `manifest-unreadable` 질문으로 알립니다 (C8).
    """
    mirrors: list[FileKey] = []
    values: list[MirrorValue] = []
    questions: list[OpenQuestion] = []
    for kind, text in manifests:
        if kind.file == unit.version.file:
            continue
        try:
            value = None if text is None else read_value(text, kind.file, kind.key)
        except ManifestParseError as e:
            questions.append(
                _unreadable_mirror(unit, "보조 매니페스트", kind.file, kind.key, str(e))
            )
            continue
        if value is not None:
            mirrors.append(FileKey(file=kind.file, key=kind.key))
            values.append(MirrorValue(file=kind.file, key=kind.key, value=value))
    return mirrors, tuple(values), questions


def _unreadable_mirror(unit: Unit, what: str, file: str, key: str, reason: str) -> OpenQuestion:
    """미러 값을 읽지 못해 정본과 같은지 비교하지 못했다는 질문(A16 방식). what은 미러의 종류입니다."""
    message = (
        f"{unit.id}의 {what} {file}을(를) 읽을 수 없어 {key} 값이 "
        f"정본과 같은지 비교하지 못했습니다: {reason}"
    )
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
    scan: _UnitScan,
    index: Mapping[str, list[str]],
    unit_ids: set[str],
) -> _UnitScan:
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


def _scan_result(spec: Spec, scans: Sequence[_UnitScan]) -> ScanResult:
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


def _name_index(scans: Sequence[_UnitScan]) -> dict[str, list[str]]:
    """정규화한 패키지 이름 → 단위 id 목록. 이름이 없는 단위는 들어가지 않습니다."""
    index: dict[str, list[str]] = {}
    for scan in scans:
        name = None if scan.facts is None else scan.facts.package_name
        if name is not None:
            index.setdefault(normalize_name(name), []).append(scan.unit.id)
    return index


def _scan_declared(
    unit: Unit, manifests: _Manifests, index: Mapping[str, list[str]]
) -> list[Dependency]:
    """4종 매니페스트에서 선언된 의존을 모읍니다. 다른 단 하나의 단위에 맞는 것만 쌍당 하나 둡니다."""
    declared: list[Dependency] = []
    seen: set[str] = set()
    for kind, text in manifests:
        for dependency in _dependencies(kind, text):
            targets = [target for target in index.get(dependency.name, []) if target != unit.id]
            if len(targets) == 1 and targets[0] not in seen:
                seen.add(targets[0])
                declared.append(Dependency(unit=targets[0], range=dependency.range, via="declared"))
    return declared


def _dependencies(kind: ManifestKind, text: str | None) -> list[DeclaredDep]:
    """매니페스트 하나의 선언된 의존. 읽지 못했거나 파싱에 실패한 매니페스트는 기여하지 않습니다."""
    return _parsed(text, lambda content: declared_dependencies(content, kind.file), [])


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
        for rel, text in _rule_texts(root, _unit_dir(root, unit), rule):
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

    저장소 밖으로 풀리는 파일은 `_read_text`가 읽지 않으므로 그 내용으로 의존을 찾지 않습니다.
    """
    for rel, path in _walk_files(directory):
        if any(glob_match(rel, pattern) for pattern in rule.files):
            text = _read_text(path, root, errors="replace")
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


# ── 파일 시스템 걷기와 읽기 ──


def _walk(root: Path) -> Iterator[tuple[Path, list[str]]]:
    """(디렉터리, 그 아래 파일 이름들). 제외 디렉터리는 들어가지 않습니다."""
    for current, dir_names, file_names in os.walk(root):
        dir_names[:] = [name for name in dir_names if _walkable(name)]
        yield Path(current), file_names


def _walkable(name: str) -> bool:
    return not name.startswith(".") and name not in _EXCLUDED_DIR_NAMES


def _walk_files(root: Path) -> list[tuple[str, Path]]:
    """root 아래 파일을 (root 기준 상대 posix 경로, 경로)로 모아 경로 순으로 정렬합니다."""
    files: list[tuple[str, Path]] = []
    for directory, names in _walk(root):
        files.extend((_relative(directory / name, root), directory / name) for name in names)
    return sorted(files)


def _read_text(path: Path, root: Path, errors: str = "strict") -> str | None:
    """1 MiB 넘거나 일반 파일이 아니거나 읽을 수 없으면 None. 규칙이 읽는 파일은 errors="replace"로 부릅니다.

    심볼릭 링크를 따라 해석한 실제 경로가 저장소 루트 밖이면 읽지 않고 None입니다. 명세의
    경로는 `unsafe-path`로 ".."과 절대 경로를 막지만 저장소 안의 링크가 밖 파일을 가리키는
    것까지는 못 막습니다(A18의 남은 제한). 읽지 못한 매니페스트는 다른 읽지 못한 파일과 같은
    규칙으로 처리됩니다 (`manifest-unreadable`, C8).
    """
    try:
        if not _inside_repository(path, root):
            return None
        status = path.stat()
        if not stat_module.S_ISREG(status.st_mode) or status.st_size > _MAX_BYTES:
            return None
        return path.read_text(encoding="utf-8", errors=errors)
    except (OSError, UnicodeDecodeError):
        return None


def _inside_repository(path: Path, root: Path) -> bool:
    """path의 실제 경로가 저장소 루트의 실제 경로 안인지.

    두 경로 모두 `realpath`로 해석합니다. 루트가 링크를 거쳐 주어진 경우(macOS의 /tmp처럼)
    안쪽의 일반 파일까지 밖으로 보이면 안 되기 때문입니다. 없는 경로도 예외 없이 해석되므로
    실제로 없는지는 호출자가 stat으로 봅니다.
    """
    return Path(os.path.realpath(path)).is_relative_to(Path(os.path.realpath(root)))


def _absolute(path: Path) -> Path:
    return Path(os.path.abspath(path))


def _relative(path: Path, base: Path) -> str:
    return path.relative_to(base).as_posix()
