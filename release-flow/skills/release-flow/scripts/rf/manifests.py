"""매니페스트 4종 읽기 (설계서 C6).

파싱은 접미사(.json·.toml)로 고르고, 이름은 normalize_name을 적용합니다.
맞지 않는 입력은 예외가 아니라 None·[]로 돌려줍니다(계약 보완 A1~A4).
"""

from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from rf.errors import ManifestParseError

_PLUGIN_JSON = ".claude-plugin/plugin.json"
_PACKAGE_JSON = "package.json"
_PYPROJECT_TOML = "pyproject.toml"
_CARGO_TOML = "Cargo.toml"


@dataclass(frozen=True, slots=True)
class ManifestKind:
    file: str
    key: str
    name_key: str


# 이 순서가 정본 우선순위입니다.
MANIFEST_KINDS: tuple[ManifestKind, ...] = (
    ManifestKind(_PLUGIN_JSON, "version", "name"),
    ManifestKind(_PACKAGE_JSON, "version", "name"),
    ManifestKind(_PYPROJECT_TOML, "project.version", "project.name"),
    ManifestKind(_CARGO_TOML, "package.version", "package.name"),
)


@dataclass(frozen=True, slots=True)
class DeclaredDep:
    name: str  # normalize_name 적용
    range: str | None


def default_key(file: str) -> str | None:
    """file이 4종의 file과 정확히 같을 때만 key."""
    kind = _kind_for(file)
    return None if kind is None else kind.key


def read_value(text: str, file: str, key: str) -> str | None:
    """접미사 .json → json, .toml → tomllib. 그 밖은 ManifestParseError. 점 구분 key, 없으면 None."""
    return _text_at(_parse(text, file), key)


def read_package_name(text: str, file: str) -> str | None:
    """file이 4종의 file과 정확히 같을 때만 그 name_key로 읽습니다(계약 보완 A3)."""
    kind = _kind_for(file)
    if kind is None:
        return None
    return _text_at(_parse(text, file), kind.name_key)


def declared_dependencies(text: str, file: str) -> list[DeclaredDep]:
    """package.json, Cargo.toml, pyproject.toml의 선언된 의존. plugin.json은 []."""
    kind = _kind_for(file)
    if kind is None:
        return []
    reader = _DEPENDENCY_READERS.get(kind.file)
    return [] if reader is None else reader(_parse(text, file))


def normalize_name(name: str) -> str:
    """소문자, 앞의 "@" 제거, "/"와 [-_.]+ 연속을 "-"로."""
    return _SEPARATOR_RUN.sub("-", name.lower().removeprefix("@"))


# ── 파싱과 값 찾기 ──


def _kind_for(file: str) -> ManifestKind | None:
    """file이 4종의 file과 정확히 같을 때만 그 종류를 돌려줍니다."""
    return next((kind for kind in MANIFEST_KINDS if kind.file == file), None)


def _parse(text: str, file: str) -> object:
    """접미사로 파서를 골라 문서 전체를 읽습니다. 실패하면 ManifestParseError."""
    if file.endswith(".json"):
        try:
            return json.loads(text)
        except (ValueError, RecursionError) as e:
            # JSONDecodeError는 ValueError 하위이고, 과다 자릿수 정수 변환도 ValueError입니다(A52).
            raise ManifestParseError(f"{file}: JSON을 읽을 수 없습니다: {e}") from e
    if file.endswith(".toml"):
        try:
            return tomllib.loads(text)
        except (ValueError, RecursionError) as e:
            # TOMLDecodeError는 ValueError 하위이고, 과다 자릿수 정수 변환도 ValueError입니다(A52).
            raise ManifestParseError(f"{file}: TOML을 읽을 수 없습니다: {e}") from e
    raise ManifestParseError(f"지원하지 않는 매니페스트 형식입니다: {file!r} (.json, .toml만)")


def _lookup(document: object, dotted_key: str) -> object | None:
    """점 구분 key로 값을 찾습니다. 길에 표가 아닌 값이나 없는 키를 만나면 None(계약 보완 A2)."""
    current = document
    for part in dotted_key.split("."):
        if not isinstance(current, dict):
            return None
        current = current.get(part)
    return current


def _text_at(document: object, dotted_key: str) -> str | None:
    """점 구분 key의 값이 문자열일 때만 돌려줍니다. 아니면 None(계약 보완 A1)."""
    value = _lookup(document, dotted_key)
    return value if isinstance(value, str) else None


_SEPARATOR_RUN = re.compile(r"[/\-_.]+")


# ── 종류별 의존 읽기 ──

_PACKAGE_JSON_SECTIONS = (
    "dependencies",
    "devDependencies",
    "peerDependencies",
    "optionalDependencies",
)
_CARGO_TABLES = ("dependencies", "dev-dependencies", "build-dependencies")
# 이름, 선택 extras, 범위(마커 앞까지). 설계서 C6의 정규식입니다.
_REQUIREMENT = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(\[[^\]]*\])?\s*([^;]*)")


def _package_json_dependencies(document: object) -> list[DeclaredDep]:
    """dependencies, devDependencies, peerDependencies, optionalDependencies."""
    deps: list[DeclaredDep] = []
    for section in _PACKAGE_JSON_SECTIONS:
        table = _lookup(document, section)
        if isinstance(table, dict):
            deps.extend(_name_to_range_table(table))
    return deps


def _pyproject_dependencies(document: object) -> list[DeclaredDep]:
    """project.dependencies, project.optional-dependencies.*, dependency-groups.*."""
    project = _lookup(document, "project")
    arrays = [_lookup(project, "dependencies")]
    arrays.extend(_group_arrays(_lookup(project, "optional-dependencies")))
    arrays.extend(_group_arrays(_lookup(document, "dependency-groups")))
    deps: list[DeclaredDep] = []
    for array in arrays:
        deps.extend(_requirements(array))
    return deps


def _cargo_dependencies(document: object) -> list[DeclaredDep]:
    """[dependencies], [dev-dependencies], [build-dependencies]."""
    deps: list[DeclaredDep] = []
    for table_name in _CARGO_TABLES:
        table = _lookup(document, table_name)
        if not isinstance(table, dict):
            continue
        for raw_name, raw_value in table.items():
            dep = _cargo_dependency(raw_name, raw_value)
            if dep is not None:
                deps.append(dep)
    return deps


_DEPENDENCY_READERS: Mapping[str, Callable[[object], list[DeclaredDep]]] = MappingProxyType(
    {
        _PACKAGE_JSON: _package_json_dependencies,
        _PYPROJECT_TOML: _pyproject_dependencies,
        _CARGO_TOML: _cargo_dependencies,
    }
)


# ── 표·배열의 한 값을 DeclaredDep로 바꾸기 ──


def _name_to_range_table(table: dict[object, object]) -> list[DeclaredDep]:
    """{이름: 범위 문자열} 표. 범위가 문자열이 아니면 None입니다."""
    deps: list[DeclaredDep] = []
    for raw_name, raw_range in table.items():
        if isinstance(raw_name, str):
            range_text = raw_range if isinstance(raw_range, str) else None
            deps.append(DeclaredDep(normalize_name(raw_name), range_text))
    return deps


def _cargo_dependency(raw_name: object, raw_value: object) -> DeclaredDep | None:
    """값이 문자열이면 범위, 표이면 version(없으면 None). 표에 package가 있으면 그 이름."""
    if not isinstance(raw_name, str):
        return None
    if isinstance(raw_value, str):
        return DeclaredDep(normalize_name(raw_name), raw_value)
    if not isinstance(raw_value, dict):
        return None
    package = _text_at(raw_value, "package")
    name = package if package is not None else raw_name
    return DeclaredDep(normalize_name(name), _text_at(raw_value, "version"))


def _group_arrays(table: object) -> list[object]:
    """{그룹 이름: [요구 문자열, ...]} 표에서 배열만 모읍니다."""
    if not isinstance(table, dict):
        return []
    return [value for value in table.values() if isinstance(value, list)]


def _requirements(array: object) -> list[DeclaredDep]:
    """PEP 508 문자열 배열. 이름을 찾지 못한 줄은 건너뜁니다."""
    if not isinstance(array, list):
        return []
    deps: list[DeclaredDep] = []
    for line in array:
        if isinstance(line, str):
            dep = _requirement(line)
            if dep is not None:
                deps.append(dep)
    return deps


def _requirement(line: str) -> DeclaredDep | None:
    """이름과 범위로 나눕니다. 범위는 앞뒤 공백만 떼고 원문을 보존합니다(계약 보완 A7)."""
    match = _REQUIREMENT.match(line)
    if match is None:
        return None
    name: str = match.group(1)
    spec: str = match.group(3)
    return DeclaredDep(normalize_name(name), spec.strip() or None)
