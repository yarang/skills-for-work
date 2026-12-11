"""rf.manifests 인수 테스트 (설계서 C6, 인수 조건 행 1).

파싱은 접미사(.json·.toml)로 고르고, 이름은 normalize_name을 적용합니다.
"""

from __future__ import annotations

import pytest
from rf.errors import ManifestParseError
from rf.manifests import (
    MANIFEST_KINDS,
    DeclaredDep,
    ManifestKind,
    declared_dependencies,
    default_key,
    normalize_name,
    read_package_name,
    read_value,
)

CONTRACT_KINDS = (
    ManifestKind(".claude-plugin/plugin.json", "version", "name"),
    ManifestKind("package.json", "version", "name"),
    ManifestKind("pyproject.toml", "project.version", "project.name"),
    ManifestKind("Cargo.toml", "package.version", "package.name"),
)


def _by_name(deps: list[DeclaredDep]) -> list[DeclaredDep]:
    """출력 순서는 계약에 없으므로 이름순으로 묶어 비교합니다."""
    return sorted(deps, key=lambda dep: dep.name)


# ── MANIFEST_KINDS·default_key ──


def test_manifest_kinds_match_contract_order_file_key_name_key() -> None:
    # 이 순서가 정본 우선순위입니다.
    assert MANIFEST_KINDS == CONTRACT_KINDS


@pytest.mark.parametrize(
    ("file", "expected"),
    [
        (".claude-plugin/plugin.json", "version"),
        ("package.json", "version"),
        ("pyproject.toml", "project.version"),
        ("Cargo.toml", "package.version"),
        ("sub/package.json", None),
        ("VERSION", None),
    ],
)
def test_default_key_only_for_exact_known_file(file: str, expected: str | None) -> None:
    assert default_key(file) == expected


# ── read_value ──


def test_read_value_json_top_level_and_nested_dotted_key() -> None:
    text = '{"name": "a", "version": "0.1.0", "x": {"y": {"z": "deep"}}}'
    assert read_value(text, "package.json", "version") == "0.1.0"
    assert read_value(text, "package.json", "x.y.z") == "deep"


def test_read_value_toml_dotted_key() -> None:
    text = '[package]\nname = "a"\nversion = "0.2.0"\n'
    assert read_value(text, "Cargo.toml", "package.version") == "0.2.0"
    assert read_value(text, "pyproject.toml", "package.name") == "a"


def test_read_value_missing_key_is_none() -> None:
    assert read_value('{"name": "a"}', "package.json", "version") is None
    assert read_value('{"a": {"b": "c"}}', "package.json", "a.x") is None
    text = '[project]\nname = "a"\n'
    assert read_value(text, "pyproject.toml", "project.version") is None


def test_read_value_suffix_selects_parser() -> None:
    # 접미사 .json → json, .toml → tomllib. 4종이 아니어도 같습니다.
    assert read_value('{"a": "b"}', "sub/x.json", "a") == "b"
    assert read_value('a = "b"\n', "sub/x.toml", "a") == "b"


def test_read_value_broken_json_is_manifest_parse_error() -> None:
    with pytest.raises(ManifestParseError):
        read_value('{"version": ', "package.json", "version")


def test_read_value_broken_toml_is_manifest_parse_error() -> None:
    with pytest.raises(ManifestParseError):
        read_value("[project", "pyproject.toml", "project.version")


@pytest.mark.parametrize("file", ["a.yaml", "VERSION"])
def test_read_value_unsupported_suffix_is_manifest_parse_error(file: str) -> None:
    with pytest.raises(ManifestParseError):
        read_value("version: 1", file, "version")


# ── read_package_name ──


@pytest.mark.parametrize(
    ("file", "text", "expected"),
    [
        (".claude-plugin/plugin.json", '{"name": "shared", "version": "0.2.2"}', "shared"),
        ("package.json", '{"name": "b", "version": "1.0.0"}', "b"),
        ("pyproject.toml", '[project]\nname = "a"\nversion = "1"\n', "a"),
        ("Cargo.toml", '[package]\nname = "a"\nversion = "1"\n', "a"),
    ],
)
def test_read_package_name_reads_name_key_of_the_kind(file: str, text: str, expected: str) -> None:
    assert read_package_name(text, file) == expected


# ── declared_dependencies ──


def test_declared_dependencies_reads_all_four_package_json_sections() -> None:
    text = """\
{
  "name": "consumer",
  "version": "1.0.0",
  "dependencies": {"Alpha": ">=1.0.0"},
  "devDependencies": {"bravo": "^2.0.0"},
  "peerDependencies": {"charlie": ">=3.1.0 <4.0.0"},
  "optionalDependencies": {"@x/delta": "1.5.0"}
}
"""
    assert _by_name(declared_dependencies(text, "package.json")) == [
        DeclaredDep("alpha", ">=1.0.0"),
        DeclaredDep("bravo", "^2.0.0"),
        DeclaredDep("charlie", ">=3.1.0 <4.0.0"),
        DeclaredDep("x-delta", "1.5.0"),
    ]


def test_declared_dependencies_package_json_without_dependency_sections_is_empty() -> None:
    assert declared_dependencies('{"name": "a", "version": "1.0.0"}', "package.json") == []


def test_declared_dependencies_plugin_json_is_always_empty() -> None:
    # 의존 섹션이 적혀 있어도 plugin.json은 항상 []입니다.
    text = '{"name": "shared", "version": "0.2.2", "dependencies": {"x": "1.0.0"}}'
    assert declared_dependencies(text, ".claude-plugin/plugin.json") == []


def test_declared_dependencies_pyproject_strips_extras_and_marker() -> None:
    # "Foo_Bar[x] >=1; python_version>'3'" → DeclaredDep("foo-bar", ">=1")
    text = """
[project]
name = "a"
version = "1"
dependencies = ["Foo_Bar[x] >=1; python_version>'3'"]
"""
    assert declared_dependencies(text, "pyproject.toml") == [DeclaredDep("foo-bar", ">=1")]


def test_declared_dependencies_pyproject_bare_name_has_no_range() -> None:
    # 범위가 빈 문자열이면 None입니다.
    text = """
[project]
name = "a"
version = "1"
dependencies = ["foo", "bar>=1.0"]
"""
    assert _by_name(declared_dependencies(text, "pyproject.toml")) == [
        DeclaredDep("bar", ">=1.0"),
        DeclaredDep("foo", None),
    ]


def test_declared_dependencies_pyproject_reads_optional_and_groups() -> None:
    text = """
[project]
name = "a"
version = "1"
dependencies = ["base>=1"]

[project.optional-dependencies]
extra1 = ["Opt_1>=1"]
extra2 = ["opt2>=2"]

[dependency-groups]
dev = ["dev1>=1"]
test = ["test1"]
"""
    assert _by_name(declared_dependencies(text, "pyproject.toml")) == [
        DeclaredDep("base", ">=1"),
        DeclaredDep("dev1", ">=1"),
        DeclaredDep("opt-1", ">=1"),
        DeclaredDep("opt2", ">=2"),
        DeclaredDep("test1", None),
    ]


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ('shared = "0.2"', DeclaredDep("shared", "0.2")),
        ('local = { path = "../s" }', DeclaredDep("local", None)),
        ('renamed = { package = "real-name", version = "1" }', DeclaredDep("real-name", "1")),
    ],
    ids=["string-value", "path-table", "package-override"],
)
def test_declared_dependencies_cargo_value_forms(line: str, expected: DeclaredDep) -> None:
    # 값이 문자열이면 범위, 표이면 version(없으면 None), 표에 package가 있으면 그 이름.
    text = f'[package]\nname = "a"\nversion = "0.1.0"\n\n[dependencies]\n{line}\n'
    assert declared_dependencies(text, "Cargo.toml") == [expected]


def test_declared_dependencies_cargo_reads_dev_and_build_tables() -> None:
    text = """
[package]
name = "a"
version = "0.1.0"

[dependencies]
zdep = "1"

[dev-dependencies]
adep = "2"

[build-dependencies]
mdep = "3"
"""
    assert _by_name(declared_dependencies(text, "Cargo.toml")) == [
        DeclaredDep("adep", "2"),
        DeclaredDep("mdep", "3"),
        DeclaredDep("zdep", "1"),
    ]


# ── normalize_name ──


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("@x/My_Pkg", "x-my-pkg"),
        ("@scope/pkg.name", "scope-pkg-name"),
        ("Foo_Bar", "foo-bar"),
        ("a__b", "a-b"),
        ("a.b", "a-b"),
        ("a-b", "a-b"),
        ("foo", "foo"),
    ],
)
def test_normalize_name(name: str, expected: str) -> None:
    assert normalize_name(name) == expected


# ── 계약 보완 A1~A5·A7 (설계서 맨 끝 「계약 보완」 표) ──
#
# 앞서 보류했던 입력을 표로 확정한 것입니다. 공통 규칙은 "맞지 않는 입력은
# 예외가 아니라 None·[]로 돌려준다"입니다.


# ── A1: read_value, 키는 있으나 값이 문자열이 아님 → None ──


@pytest.mark.parametrize(
    ("file", "text", "key"),
    [
        ("package.json", '{"version": 1}', "version"),
        ("package.json", '{"version": 1.5}', "version"),
        ("package.json", '{"version": true}', "version"),
        ("package.json", '{"version": null}', "version"),
        ("package.json", '{"version": ["0.1.0"]}', "version"),
        ("package.json", '{"version": {"x": "0.1.0"}}', "version"),
        ("pyproject.toml", "version = 1\n", "version"),
        ("pyproject.toml", "version = 1.5\n", "version"),
        ("pyproject.toml", "version = true\n", "version"),
        ("pyproject.toml", 'version = ["0.1.0"]\n', "version"),
        ("pyproject.toml", '[version]\nx = "0.1.0"\n', "version"),
        ("pyproject.toml", '[project]\nname = "a"\nversion = 1\n', "project.version"),
        ("Cargo.toml", '[package]\nname = "a"\nversion = 1\n', "package.version"),
        ("package.json", '{"project": {"version": 1}}', "project.version"),
    ],
    ids=[
        "json-int",
        "json-float",
        "json-bool",
        "json-null",
        "json-array",
        "json-table",
        "toml-int",
        "toml-float",
        "toml-bool",
        "toml-array",
        "toml-table",
        "toml-nested",
        "cargo-nested",
        "json-nested",
    ],
)
def test_read_value_non_string_value_is_none(file: str, text: str, key: str) -> None:
    # 키는 있지만 버전은 문자열이어야 합니다. 예외를 내지 않습니다.
    assert read_value(text, file, key) is None


# ── A2: read_value, 점 구분 key의 중간이 표가 아님 → None ──


@pytest.mark.parametrize(
    ("file", "text", "key"),
    [
        ("pyproject.toml", "project = 1\n", "project.version"),
        ("package.json", '{"project": 1}', "project.version"),
        ("package.json", '{"project": "p"}', "project.version"),
        ("package.json", '{"project": ["1"]}', "project.version"),
        ("package.json", '{"project": null}', "project.version"),
        ("package.json", '{"a": {"b": 1}}', "a.b.c"),
        ("pyproject.toml", "[a]\nb = 1\n", "a.b.c"),
        ("Cargo.toml", "package = 1\n", "package.name"),
    ],
    ids=[
        "toml-int",
        "json-int",
        "json-string",
        "json-array",
        "json-null",
        "json-deep",
        "toml-deep",
        "cargo",
    ],
)
def test_read_value_non_table_in_the_middle_of_dotted_key_is_none(
    file: str, text: str, key: str
) -> None:
    # 경로 도중에 표가 아닌 값을 만나면 더 들어가지 않고 None입니다.
    assert read_value(text, file, key) is None


# ── A3: read_package_name은 4종의 정확한 file일 때만 읽습니다 ──


@pytest.mark.parametrize(
    ("file", "text"),
    [
        ("sub/package.json", '{"name": "x", "version": "1.0.0"}'),
        ("./package.json", '{"name": "x", "version": "1.0.0"}'),
        ("Package.json", '{"name": "x", "version": "1.0.0"}'),
        ("package-lock.json", '{"name": "x", "version": "1.0.0"}'),
        (".claude-plugin/package.json", '{"name": "x", "version": "1.0.0"}'),
        ("sub/.claude-plugin/plugin.json", '{"name": "x", "version": "1.0.0"}'),
        ("sub/pyproject.toml", '[project]\nname = "x"\nversion = "1.0.0"\n'),
        ("sub/Cargo.toml", '[package]\nname = "x"\nversion = "1.0.0"\n'),
        ("Cargo.lock", '[package]\nname = "x"\nversion = "1.0.0"\n'),
        ("VERSION", "1.0.0"),
    ],
    ids=[
        "nested-package-json",
        "dot-slash",
        "upper-case",
        "lock-file",
        "plugin-dir-package-json",
        "nested-plugin-json",
        "nested-pyproject",
        "nested-cargo",
        "cargo-lock",
        "version-file",
    ],
)
def test_read_package_name_is_none_unless_file_exactly_matches_a_known_kind(
    file: str, text: str
) -> None:
    # 이름이 정상적으로 있어도 file이 4종과 정확히 같지 않으면 None입니다.
    # read_value가 접미사만 보는 것과 다릅니다.
    assert read_package_name(text, file) is None


@pytest.mark.parametrize(
    ("file", "text"),
    [
        (".claude-plugin/plugin.json", '{"name": 1, "version": "1.0.0"}'),
        ("package.json", '{"name": 1, "version": "1.0.0"}'),
        ("package.json", '{"name": ["x"], "version": "1.0.0"}'),
        ("package.json", '{"name": null, "version": "1.0.0"}'),
        ("pyproject.toml", '[project]\nname = 1\nversion = "1.0.0"\n'),
        ("Cargo.toml", '[package]\nname = 1\nversion = "1.0.0"\n'),
    ],
    ids=[
        "plugin-json",
        "package-json-int",
        "package-json-array",
        "package-json-null",
        "pyproject",
        "cargo",
    ],
)
def test_read_package_name_is_none_when_name_is_not_a_string(file: str, text: str) -> None:
    assert read_package_name(text, file) is None


@pytest.mark.parametrize(
    ("file", "text"),
    [
        (".claude-plugin/plugin.json", '{"version": "1.0.0"}'),
        ("package.json", '{"version": "1.0.0"}'),
        ("pyproject.toml", '[project]\nversion = "1.0.0"\n'),
        ("pyproject.toml", "[tool]\nx = 1\n"),
        ("Cargo.toml", '[package]\nversion = "1.0.0"\n'),
        ("Cargo.toml", "package = 1\n"),
    ],
    ids=[
        "plugin-json",
        "package-json",
        "pyproject-no-name",
        "pyproject-no-project-table",
        "cargo-no-name",
        "cargo-package-not-a-table",
    ],
)
def test_read_package_name_is_none_when_name_is_absent(file: str, text: str) -> None:
    assert read_package_name(text, file) is None


def test_read_package_name_does_not_parse_file_outside_the_known_kinds() -> None:
    # "정확히 같을 때만 읽습니다": 4종 밖이면 내용을 보지 않으므로
    # 깨진 JSON·TOML도 ManifestParseError가 아니라 None입니다.
    assert read_package_name('{"name": ', "sub/package.json") is None
    assert read_package_name("[project", "sub/pyproject.toml") is None


# ── A4: declared_dependencies도 정확한 file일 때만 처리합니다 ──


@pytest.mark.parametrize(
    ("file", "text"),
    [
        ("sub/package.json", '{"dependencies": {"x": "1"}}'),
        ("./package.json", '{"dependencies": {"x": "1"}}'),
        ("package-lock.json", '{"dependencies": {"x": "1"}}'),
        ("sub/pyproject.toml", '[project]\ndependencies = ["x>=1"]\n'),
        ("sub/Cargo.toml", '[dependencies]\nx = "1"\n'),
        ("sub/.claude-plugin/plugin.json", '{"dependencies": {"x": "1"}}'),
        ("requirements.txt", "x>=1"),
        ("x.yaml", "dependencies:\n  x: '1'\n"),
        ("VERSION", "1.0.0"),
    ],
    ids=[
        "nested-package-json",
        "dot-slash",
        "lock-file",
        "nested-pyproject",
        "nested-cargo",
        "nested-plugin-json",
        "requirements",
        "yaml",
        "version-file",
    ],
)
def test_declared_dependencies_is_empty_unless_file_exactly_matches_a_known_kind(
    file: str, text: str
) -> None:
    # 의존이 적혀 있어도 4종 밖이면 []입니다. read_value와 달리 접미사가
    # .json·.toml이 아니어도 ManifestParseError가 아닙니다.
    assert declared_dependencies(text, file) == []


def test_declared_dependencies_plugin_json_is_empty_with_every_dependency_section() -> None:
    # ".claude-plugin/plugin.json은 항상 []": 네 섹션이 모두 있어도 비어 있습니다.
    text = """\
{
  "name": "shared",
  "version": "0.2.2",
  "dependencies": {"a": "1"},
  "devDependencies": {"b": "2"},
  "peerDependencies": {"c": "3"},
  "optionalDependencies": {"d": "4"}
}
"""
    assert declared_dependencies(text, ".claude-plugin/plugin.json") == []


# ── A5: normalize_name은 연속 구분자 전부를 "-" 하나로 바꿉니다 ──


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("a/.b", "a-b"),
        ("a/._-b", "a-b"),
        ("a__//..b", "a-b"),
        ("@scope/Pkg.Name", "scope-pkg-name"),
        ("A/B.C_D-E", "a-b-c-d-e"),
        ("a@b", "a@b"),
        ("", ""),
        ("///", "-"),
    ],
    ids=[
        "slash-dot",
        "mixed-run",
        "long-run",
        "scope-and-dot",
        "every-separator",
        "at-not-leading",
        "empty",
        "separators-only",
    ],
)
def test_normalize_name_collapses_each_separator_run_into_one_dash(
    name: str, expected: str
) -> None:
    # [/\-_.]+ 즉 연속된 구분자 전부가 "-" 하나가 됩니다. "@"는 앞에 있을 때만 떼고,
    # 구분자가 아니므로 중간에 있으면 그대로 둡니다.
    assert normalize_name(name) == expected


# ── A7: pyproject 범위는 앞뒤 공백만 제거하고 원문을 보존합니다 ──


@pytest.mark.parametrize(
    ("line", "expected_range"),
    [
        ("Foo[x] ~0.1.3", "~0.1.3"),
        ("Foo >=0.2.0 <0.3", ">=0.2.0 <0.3"),
        ("Foo >= 0.2.0, < 0.3", ">= 0.2.0, < 0.3"),
        ("Foo[x] ~0.1.3 ; python_version>='3'", "~0.1.3"),
        ("Foo >=1  ", ">=1"),
    ],
    ids=[
        "tilde-kept",
        "space-kept",
        "inner-spaces-kept",
        "stripped-before-marker",
        "trailing-spaces-stripped",
    ],
)
def test_declared_dependencies_pyproject_keeps_range_text_as_written(
    line: str, expected_range: str
) -> None:
    # normalize_range는 적용하지 않습니다. "~0.1.3"을 "~=0.1.3"으로,
    # ">=0.2.0 <0.3"을 ">=0.2.0,<0.3"으로 바꾸면 안 됩니다.
    text = f'[project]\nname = "a"\nversion = "1"\ndependencies = ["{line}"]\n'
    assert declared_dependencies(text, "pyproject.toml") == [DeclaredDep("foo", expected_range)]


@pytest.mark.parametrize(
    "line",
    ["Foo   ", "Foo ; python_version>='3'"],
    ids=["spaces-only", "blank-before-marker"],
)
def test_declared_dependencies_pyproject_blank_range_is_none(line: str) -> None:
    # 범위 자리가 비었으면(공백만이거나 마커만 있으면) None입니다.
    text = f'[project]\nname = "a"\nversion = "1"\ndependencies = ["{line}"]\n'
    assert declared_dependencies(text, "pyproject.toml") == [DeclaredDep("foo", None)]
