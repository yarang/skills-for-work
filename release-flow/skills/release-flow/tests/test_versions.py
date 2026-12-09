"""rf.versions 인수 테스트 (설계서 C4, 인수 조건 행 1).

공개 API는 문자열만 받고 돌려줍니다. 실패는 ReleaseFlowError 계층의
에러로만 나와야 합니다. packaging 타입은 밖으로 내보내지 않습니다.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal

import pytest
from packaging.version import InvalidVersion
from rf.errors import PrereleaseBumpError, RangeSyntaxError, VersionFormatError
from rf.versions import (
    Level,
    bump,
    canonical,
    check_range_syntax,
    default_range,
    level_between,
    normalize_range,
    range_contains,
)

# ── normalize_range ──


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (">=0.2.0 <0.3", ">=0.2.0,<0.3"),
        (">= 0.2.0, < 0.3", ">=0.2.0,<0.3"),
        ("~0.1.3", "~=0.1.3"),
        ("~=0.1.3", "~=0.1.3"),
    ],
    ids=["space-joined", "space-after-operator", "tilde-shorthand", "compatible-operator"],
)
def test_normalize_range(text: str, expected: str) -> None:
    assert normalize_range(text) == expected


# ── check_range_syntax ──


@pytest.mark.parametrize("text", ["^0.2.0", ""], ids=["caret", "empty"])
def test_check_range_syntax_rejects_unreadable_range(text: str) -> None:
    with pytest.raises(RangeSyntaxError):
        check_range_syntax(text)


@pytest.mark.parametrize(
    "text",
    [">=0.2.0 <0.3", ">= 0.2.0, < 0.3", "~0.1.3", "~=0.1.3", "==1.2.3"],
)
def test_check_range_syntax_accepts_readable_range(text: str) -> None:
    # 정규화 뒤에 읽으므로 공백·"~" 표기도 통과합니다. 반환값은 없고 예외만 안 납니다.
    check_range_syntax(text)


# ── range_contains ──


@pytest.mark.parametrize(
    ("range_text", "version_text", "expected"),
    [
        (">=0.2.0 <0.3", "0.2.5", True),
        (">=0.2.0 <0.3", "0.3.0rc1", False),
        (">=1.0,<3", "2.0.0a1", False),
        (">=2.0.0a1", "2.0.0a1", True),
        ("~0.1.3", "0.1.9", True),
        ("~0.1.3", "0.2.0", False),
        ("==1.2.3", "1.2.4", False),
        (">=1.0.0,<1.1", "1.0.0+build.5", True),
    ],
)
def test_range_contains(range_text: str, version_text: str, expected: bool) -> None:
    # prereleases 허용은 범위의 지정자가 사전 릴리스인지로 정해집니다.
    # 버전은 local 세그먼트를 뗀 공개 부분으로 비교합니다.
    assert range_contains(range_text, version_text) is expected


# ── canonical ──


@pytest.mark.parametrize(
    ("text", "expected"),
    [("v1.2.3", "1.2.3"), ("1.0.0-rc.1", "1.0.0rc1")],
)
def test_canonical_normalizes_version_text(text: str, expected: str) -> None:
    assert canonical(text) == expected


def test_canonical_rejects_non_version_text() -> None:
    with pytest.raises(VersionFormatError):
        canonical("not-a-version")


# ── bump ──


@pytest.mark.parametrize(
    ("version_text", "level", "pre_1_0_breaking", "expected"),
    [
        ("0.2.2", "minor", "minor", "0.3.0"),
        ("0.2.2", "major", "minor", "0.3.0"),
        ("0.2.2", "major", "major", "1.0.0"),
        ("1.4.2", "major", "minor", "2.0.0"),
        ("1.2", "patch", "minor", "1.2.1"),
    ],
    ids=["minor", "0.x-major-as-minor", "0.x-major-as-major", "major", "pad-short-release"],
)
def test_bump_pads_release_to_three_digits(
    version_text: str,
    level: Level,
    pre_1_0_breaking: Literal["minor", "major"],
    expected: str,
) -> None:
    assert bump(version_text, level, pre_1_0_breaking) == expected


@pytest.mark.parametrize(
    "version_text",
    ["1.0.0rc1", "1.0.0+b.1", "1.0.0dev1"],
    ids=["pre", "local", "dev"],
)
def test_bump_rejects_pre_dev_local_segments(version_text: str) -> None:
    with pytest.raises(PrereleaseBumpError):
        bump(version_text, "patch", "minor")


def test_bump_rejects_four_or_more_release_segments() -> None:
    with pytest.raises(VersionFormatError):
        bump("1.2.3.4", "patch", "minor")


# ── level_between ──


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ("0.2.2", "0.3.0", "minor"),
        ("1.2.3", "2.0.0", "major"),
        ("1.2.3", "1.2.4", "patch"),
        ("1.2.3", "1.2.3", None),
        ("1.2.3", "1.2.2", None),
        ("1.2", "1.3", "minor"),
    ],
    ids=["minor", "major", "patch", "same", "downgrade", "padded-3-digits"],
)
def test_level_between(old: str, new: str, expected: Level | None) -> None:
    # 공개 release를 3자리로 채워 비교합니다. new <= old이면 None입니다.
    assert level_between(old, new) == expected


# ── default_range ──


@pytest.mark.parametrize(
    ("initial", "expected"),
    [("0.1.0", ">=0.1.0 <0.2"), ("1.2.0", ">=1.2.0 <2")],
)
def test_default_range(initial: str, expected: str) -> None:
    assert default_range(initial) == expected


# ── 계약 보완 A6: PEP 440으로 못 읽는 입력 ──

# packaging이 InvalidVersion을 내는 문자열들입니다.
UNREADABLE_VERSIONS = [
    pytest.param("not-a-version", id="words"),
    pytest.param("", id="empty"),
    pytest.param("1.0.0-", id="dangling-pre-separator"),
    pytest.param("one.two", id="non-numeric-release"),
    pytest.param("1.x", id="x-in-release"),
]


@pytest.mark.parametrize("text", UNREADABLE_VERSIONS)
def test_canonical_unreadable_version_is_version_format_error(text: str) -> None:
    with pytest.raises(VersionFormatError):
        canonical(text)


@pytest.mark.parametrize("text", UNREADABLE_VERSIONS)
def test_range_contains_unreadable_version_is_version_format_error(text: str) -> None:
    # 범위는 읽을 수 있고 버전만 못 읽는 입력입니다.
    with pytest.raises(VersionFormatError):
        range_contains(">=1.0", text)


@pytest.mark.parametrize("text", UNREADABLE_VERSIONS)
@pytest.mark.parametrize("where", ["old", "new"])
def test_level_between_unreadable_version_is_version_format_error(text: str, where: str) -> None:
    old, new = (text, "1.0.0") if where == "old" else ("1.0.0", text)
    with pytest.raises(VersionFormatError):
        level_between(old, new)


@pytest.mark.parametrize("text", UNREADABLE_VERSIONS)
def test_default_range_unreadable_version_is_version_format_error(text: str) -> None:
    with pytest.raises(VersionFormatError):
        default_range(text)


@pytest.mark.parametrize("text", UNREADABLE_VERSIONS)
def test_bump_unreadable_version_is_version_format_error(text: str) -> None:
    with pytest.raises(VersionFormatError):
        bump(text, "patch", "minor")


@pytest.mark.parametrize(
    "call",
    [
        pytest.param(lambda: canonical("not-a-version"), id="canonical"),
        pytest.param(lambda: range_contains(">=1.0", "not-a-version"), id="range_contains"),
        pytest.param(lambda: level_between("not-a-version", "1.0.0"), id="level_between-old"),
        pytest.param(lambda: level_between("1.0.0", "not-a-version"), id="level_between-new"),
        pytest.param(lambda: default_range("not-a-version"), id="default_range"),
        pytest.param(lambda: bump("not-a-version", "patch", "minor"), id="bump"),
    ],
)
def test_unreadable_version_never_leaks_packaging_invalid_version(
    call: Callable[[], object],
) -> None:
    # InvalidVersion은 ValueError 계열이라 ReleaseFlowError가 아닙니다.
    # 그래서 VersionFormatError만 나와야 하고 InvalidVersion은 밖으로 새지 않습니다.
    with pytest.raises(VersionFormatError) as exc_info:
        call()
    assert not isinstance(exc_info.value, InvalidVersion)
