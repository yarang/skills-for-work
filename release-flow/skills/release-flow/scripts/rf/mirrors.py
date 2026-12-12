"""단위의 미러 스캔 (설계서 C8, 계약 보완 A16, 실사용 시험 반영 A29).

병합(`rf.scan.merge_scan`)이 단위 하나의 미러 목록과 값을 계산할 때 씁니다.
같은 path의 미러는 정본 아닌 4종 매니페스트에서 다시 계산하고, path에 "/"가 든 중첩 미러는
저작값을 그대로 두고 값을 읽습니다(A29). 파일 읽기는 모두 `rf.repofs.read_text`를 거칩니다.
"""

from __future__ import annotations

from pathlib import Path

from rf.errors import ManifestParseError
from rf.manifests import read_value
from rf.repofs import read_text, unit_dir
from rf.report import OpenQuestion
from rf.scanmodel import Manifests, MirrorValue
from rf.spec import FileKey, Unit


def scan_mirrors(
    root: Path, unit: Unit, manifests: Manifests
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
    directory = unit_dir(root, unit)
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

    text = read_text(directory / mirror.file, root)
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
    unit: Unit, manifests: Manifests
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
