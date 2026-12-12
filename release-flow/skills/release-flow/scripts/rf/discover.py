"""저장소 단위 발견 (`rf.scan.infer_spec`의 내부, 설계서 C5·C8, 계약 보완 A10·A26·A28).

저장소를 정렬된 순서(A10)로 걸어 저작 필드만 든 명세를 만듭니다. 추정한 id는 C5의 id
규칙에 맞고 서로 겹치지 않습니다(A26). 다른 단위 path 아래의 매니페스트가 정본이
plugin.json이 아니고 버전이 같으면 단위로 두지 않고 그 단위의 미러로 둡니다(A28,
`rf._nested`). 파일 읽기는 모두 `rf.repofs`를 거치며 저장소에 쓰지 않습니다.
"""

from __future__ import annotations

import re
from pathlib import Path

from rf._nested import Candidate, Placement, place
from rf.manifests import normalize_name
from rf.repofs import absolute, package_name, read_manifests, relative, version_at, walk
from rf.report import OpenQuestion
from rf.scanmodel import Manifests
from rf.spec import Project, Spec, Unit, VersionSpec

_ROOT = "."
# C5: id는 ^[a-z0-9][a-z0-9._-]*$ 입니다. 알파벳 밖 문자는 "-"로 바꾸고, 첫 글자가 될 수 없는
# "._-"는 앞에서 뗍니다.
_OUTSIDE_ID = re.compile(r"[^a-z0-9._-]")
_ID_SEPARATORS = "._-"
# path에서도 id가 나오지 않을 때(디렉터리 이름이 "._-"뿐인 경우) 쓰는 바탕 말입니다.
_ID_FALLBACK = "unit"


def discover_spec(repo: Path) -> tuple[Spec | None, list[OpenQuestion]]:
    """단위가 없으면 (None, [...]). 중첩 매니페스트는 상위 단위의 미러입니다(A28)."""
    root = absolute(repo)
    candidates, questions = _candidates(root)
    placement = place(candidates)
    if not placement.units:
        return None, questions
    units = _assemble(root, placement)
    return Spec(project=Project(name=root.name), units=units), questions


def _unit_directories(root: Path) -> list[Path]:
    """매니페스트를 확인할 디렉터리. 루트 단위는 저장소 전체를 뜻하므로 마지막, 나머지는 경로 순."""
    directories = [directory for directory, _ in walk(root)]
    return sorted(directories, key=lambda directory: _root_last(relative(directory, root)))


def _root_last(path: str) -> tuple[bool, str]:
    return path == _ROOT, path


def _candidates(root: Path) -> tuple[list[Candidate], list[OpenQuestion]]:
    """단위 후보를 A10 순서로 모읍니다. 버전 키가 있는 매니페스트가 없는 경로는 후보가
    아니고 `version-key-missing` 질문을 남깁니다."""
    candidates: list[Candidate] = []
    questions: list[OpenQuestion] = []
    for directory in _unit_directories(root):
        manifests = read_manifests(root, directory)
        if not manifests:
            continue
        candidate = _candidate(root, directory, manifests)
        if candidate is None:
            questions.append(_key_missing(root, directory, manifests))
        else:
            candidates.append(candidate)
    return candidates, questions


def _candidate(root: Path, directory: Path, manifests: Manifests) -> Candidate | None:
    """directory의 후보. 정본은 버전 키가 있는 매니페스트 중 MANIFEST_KINDS 순서로 첫 번째.

    버전 키가 있는 매니페스트가 하나도 없으면 후보가 아닙니다(C8).
    """
    for kind, text in manifests:
        version = version_at(kind, text)
        if version is not None:
            return Candidate(
                path=relative(directory, root),
                source=kind,
                version=version,
                name=package_name(kind.file, text),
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


def _key_missing(root: Path, directory: Path, manifests: Manifests) -> OpenQuestion:
    path = relative(directory, root)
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
