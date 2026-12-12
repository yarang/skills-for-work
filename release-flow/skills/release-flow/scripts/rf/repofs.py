"""저장소 파일 시스템 접근과 매니페스트 읽기 도우미 (설계서 C8, 계약 보완 A18).

저장소에서 파일을 읽는 길은 모두 `read_text` 하나입니다. 심볼릭 링크를 따라 해석한 실제
경로가 저장소 루트 밖이면 읽지 않으므로(C8, A18의 남은 제한 해소), 링크된 매니페스트·문서의
내용이 값·의존·질문으로 새어 나가지 않습니다.
발견(`rf.discover`)과 병합(`rf.scan`)이 함께 쓰는 4종 매니페스트 읽기·파싱 도우미도 여기
둡니다. 어느 함수도 저장소에 쓰지 않습니다.
"""

from __future__ import annotations

import os
import stat as stat_module
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TypeVar

from rf.errors import ManifestParseError
from rf.manifests import (
    MANIFEST_KINDS,
    DeclaredDep,
    ManifestKind,
    declared_dependencies,
    read_package_name,
    read_value,
)
from rf.spec import Unit

_MAX_BYTES = 1024 * 1024
# 이름이 "."로 시작하는 디렉터리도 들어가지 않습니다. .claude-plugin은 발견이 plugin.json만 직접 봅니다.
_EXCLUDED_DIR_NAMES = frozenset({"node_modules", "__pycache__", "target", "dist", "build"})
_T = TypeVar("_T")


# ── 파일 시스템 걷기와 읽기 ──


def walk(root: Path) -> Iterator[tuple[Path, list[str]]]:
    """(디렉터리, 그 아래 파일 이름들). 제외 디렉터리는 들어가지 않습니다."""
    for current, dir_names, file_names in os.walk(root):
        dir_names[:] = [name for name in dir_names if _walkable(name)]
        yield Path(current), file_names


def _walkable(name: str) -> bool:
    return not name.startswith(".") and name not in _EXCLUDED_DIR_NAMES


def walk_files(root: Path) -> list[tuple[str, Path]]:
    """root 아래 파일을 (root 기준 상대 posix 경로, 경로)로 모아 경로 순으로 정렬합니다."""
    files: list[tuple[str, Path]] = []
    for directory, names in walk(root):
        files.extend((relative(directory / name, root), directory / name) for name in names)
    return sorted(files)


def read_text(path: Path, root: Path, errors: str = "strict") -> str | None:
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


def absolute(path: Path) -> Path:
    return Path(os.path.abspath(path))


def relative(path: Path, base: Path) -> str:
    return path.relative_to(base).as_posix()


def unit_dir(root: Path, unit: Unit) -> Path:
    return root / unit.path


# ── 매니페스트 읽기 공유 도우미 ──


def read_manifests(root: Path, directory: Path) -> list[tuple[ManifestKind, str | None]]:
    """directory의 4종 매니페스트를 우선순위대로. 있는 파일만 담고, 읽지 못한 파일은 text가 None.

    plugin.json은 `.claude-plugin`의 부모가 단위 경로이므로 다른 3종과 같은 기준으로
    `directory/.claude-plugin/plugin.json`을 봅니다. `.claude-plugin` 안의 다른 파일은 보지 않습니다.
    """
    found: list[tuple[ManifestKind, str | None]] = []
    for kind in MANIFEST_KINDS:
        path = directory / kind.file
        if path.is_file():
            found.append((kind, read_text(path, root)))
    return found


def _parsed(text: str | None, read: Callable[[str], _T], fallback: _T) -> _T:
    """매니페스트 하나의 내용을 read로 읽습니다. 내용이 없거나 파싱에 실패하면 fallback.

    발견에서 정본 후보를 고를 때, 그리고 정본의 이름과 선언된 의존을 모을 때 씁니다. 병합에서
    파싱에 실패한 매니페스트는 이미 `_scan_current`(정본)·`scan_mirrors`(보조)가 질문으로
    알렸으므로 여기서는 그 매니페스트가 기여하지 않을 뿐입니다.
    """
    if text is None:
        return fallback
    try:
        return read(text)
    except ManifestParseError:
        return fallback


def version_at(kind: ManifestKind, text: str | None) -> str | None:
    """그 종류의 기본 키 값. 파싱에 실패하면 None(키가 있는지 확인할 수 없음)."""
    return _parsed(text, lambda content: read_value(content, kind.file, kind.key), None)


def package_name(file: str | None, text: str | None) -> str | None:
    """매니페스트 file의 이름. file이 없거나 4종 밖이거나, 이름이 없거나 파싱에 실패하면 None.

    발견에서는 후보의 정본 이름(id의 재료)을, 병합에서는 단위의 정본 이름(선언된 의존을
    단위에 맞추는 기준)을 읽을 때 씁니다.
    """
    if file is None:
        return None
    return _parsed(text, lambda content: read_package_name(content, file), None)


def dependencies(kind: ManifestKind, text: str | None) -> list[DeclaredDep]:
    """매니페스트 하나의 선언된 의존. 읽지 못했거나 파싱에 실패한 매니페스트는 기여하지 않습니다."""
    return _parsed(text, lambda content: declared_dependencies(content, kind.file), [])
