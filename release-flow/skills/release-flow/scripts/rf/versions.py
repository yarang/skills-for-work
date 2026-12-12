"""버전·범위 (설계서 C4). 공개 API는 문자열만 받고 돌려줍니다.

packaging 타입은 밖으로 내보내지 않습니다. PEP 440으로 못 읽는 입력은
packaging.InvalidVersion 대신 VersionFormatError로 나옵니다(계약 보완 A6).
"""

from __future__ import annotations

import re
from typing import Literal

from packaging.specifiers import InvalidSpecifier, Specifier, SpecifierSet
from packaging.version import Version

from rf.errors import PrereleaseBumpError, RangeSyntaxError, VersionFormatError

Level = Literal["major", "minor", "patch"]

# 연산자 뒤 공백을 지웁니다. "~="가 "~"보다 앞에 있어야 "~= 1.0"이 "~=1.0"이 됩니다.
_OPERATOR_SPACE = re.compile(r"(>=|<=|==|!=|~=|>|<|~)\s+")
_TOKEN_SEPARATOR = re.compile(r"[,\s]+")


def canonical(text: str) -> str:
    """str(Version(text)). 실패 시 VersionFormatError."""
    return str(_parse_version(text))


def check_version_format(text: str) -> None:
    """PEP 440이고 release가 세 자리 이하여야 합니다. 아니면 VersionFormatError.

    `bump`·`level_between`·`default_range`이 받는 형식입니다. 사전 릴리스·local 버전은
    받습니다(올림 수준은 사람이 정합니다).
    """
    _release3(_parse_version(text), text)


def normalize_range(text: str) -> str:
    """연산자 뒤 공백 제거, 토큰 분리, "~" → "~=", 쉼표로 이음."""
    compact = _OPERATOR_SPACE.sub(r"\1", text)
    tokens = [token for token in _TOKEN_SEPARATOR.split(compact) if token]
    return ",".join(_tilde_to_compatible(token) for token in tokens)


def check_range_syntax(text: str) -> None:
    """정규화 뒤 SpecifierSet 실패나 빈 문자열이면 RangeSyntaxError."""
    _parse_range(text)


def range_contains(range_text: str, version_text: str) -> bool:
    """정규화 → SpecifierSet. 버전은 공개 부분으로 비교. prereleases는 범위가 정합니다."""
    specs = _parse_range(range_text)
    version = _parse_version(version_text)
    return specs.contains(version.public, prereleases=_allows_prereleases(specs))


def bump(version_text: str, level: Level, pre_1_0_breaking: Literal["minor", "major"]) -> str:
    """release를 3자리로 채워 올립니다. 출력은 "X.Y.Z"."""
    version = _parse_version(version_text)
    if version.is_prerelease or version.local is not None:
        raise PrereleaseBumpError(
            f"사전 릴리스·dev·local 버전은 올림 수준을 사람이 정합니다: {version_text!r}"
        )
    major, minor, patch = _release3(version, version_text)
    if level == "major":
        if major == 0 and pre_1_0_breaking == "minor":
            return f"0.{minor + 1}.0"
        return f"{major + 1}.0.0"
    if level == "minor":
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"


def level_between(old: str, new: str) -> Level | None:
    """공개 release 3자리 비교. 처음 다른 자리. new <= old이면 None."""
    old_release = _release3(_parse_version(old), old)
    new_release = _release3(_parse_version(new), new)
    if new_release <= old_release:
        return None
    if new_release[0] != old_release[0]:
        return "major"
    if new_release[1] != old_release[1]:
        return "minor"
    return "patch"


def default_range(initial: str) -> str:
    """major>0: ">=X.Y.Z <X+1", major==0: ">=0.Y.Z <0.(Y+1)"."""
    major, minor, patch = _release3(_parse_version(initial), initial)
    lower = f">={major}.{minor}.{patch}"
    upper = f"<{major + 1}" if major > 0 else f"<0.{minor + 1}"
    return f"{lower} {upper}"


def _parse_version(text: str) -> Version:
    """PEP 440으로 읽습니다. 못 읽거나 정수 변환 상한을 넘기면 VersionFormatError (A6·A52)."""
    try:
        return Version(text)
    except ValueError as e:
        # packaging.InvalidVersion은 ValueError 하위이고, 과다 자릿수 정수 변환도 ValueError입니다.
        raise VersionFormatError(f"PEP 440 버전이 아닙니다: {text!r}") from e


def _same_version(first: str, second: str) -> bool:
    """두 버전이 PEP 440으로 같은지. 표기만 다른 값("v0.2.2"와 "0.2.2")은 같습니다.

    「같은 버전」의 뜻을 한 곳에 둡니다. C11의 changed-same-version과 C13 규칙 5의
    「이미 올림」 판정이 문자열을 그대로 비교하면 표기가 다른 같은 버전을 놓칩니다.
    못 읽으면 `canonical`과 같은 VersionFormatError입니다(들어오는 값은 경계에서
    이미 검증했습니다).
    """
    return canonical(first) == canonical(second)


def _parse_range(text: str) -> SpecifierSet:
    """정규화한 뒤 SpecifierSet으로 읽습니다. 빈 문자열이면 읽을 수 없는 범위입니다."""
    normalized = normalize_range(text)
    if not normalized:
        raise RangeSyntaxError(f"범위가 비어 있습니다: {text!r}")
    try:
        return SpecifierSet(normalized)
    except InvalidSpecifier as e:
        raise RangeSyntaxError(
            f"범위를 읽을 수 없습니다: {text!r} (정규화하면 {normalized!r})"
        ) from e


def _tilde_to_compatible(token: str) -> str:
    """틸데 약식("~0.1.3")을 호환 연산자("~=0.1.3")로 바꿉니다. "~="는 그대로 둡니다."""
    if token.startswith("~") and not token.startswith("~="):
        return "~=" + token[1:]
    return token


def _allows_prereleases(specs: SpecifierSet) -> bool:
    """범위 안 지정자 버전 중 하나라도 사전 릴리스면 True, 아니면 False.

    packaging 26부터 prereleases=None은 사전 릴리스를 받아들이므로 항상 명시합니다.
    """
    return any(_specifier_is_prerelease(spec) for spec in specs)


def _specifier_is_prerelease(spec: Specifier) -> bool:
    # 와일드카드("==1.0.*")와 임의 문자열("===foo")은 사전 릴리스를 적을 수 없습니다.
    try:
        return _parse_version(spec.version).is_prerelease
    except VersionFormatError:
        return False


def _release3(version: Version, text: str) -> tuple[int, int, int]:
    """release를 3자리로 채웁니다. 4자리 이상이면 VersionFormatError."""
    release = version.release
    if len(release) > 3:
        raise VersionFormatError(f"release는 세 자리까지입니다: {text!r}")
    padded = release + (0,) * (3 - len(release))
    return padded[0], padded[1], padded[2]
