"""rf.scan 인수 테스트 (설계서 C8·계약 보완 A8·A9·A10, 인수 조건 행 2).

명세는 rf.spec 모델로 직접 짓고, git이 필요한 병합은 가짜 Git(Protocol 구현)을
주입합니다. 태그·커밋이 실제로 있어야 하는 경우와 "저장소가 오염되지 않는다"는
조건만 임시 저장소(tests/gitrepo.py)로 확인합니다.

이 파일이 `gitrepo`를 import하지 않는 이유는 test_gitq.py 머리말과 같습니다.
"""

from __future__ import annotations

import tomllib
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Literal, Protocol

import pytest
from rf.gitq import Git, open_git
from rf.report import Mismatch, OpenQuestion
from rf.scan import MirrorValue, ScanResult, glob_match, infer_spec, merge_scan, to_toml
from rf.spec import (
    Conventions,
    Dependency,
    External,
    FileKey,
    ImplicitRule,
    Project,
    Spec,
    Unit,
    VersionSpec,
    parse_spec,
    validate_spec,
)

pytest_plugins = ["gitrepo"]

PLUGIN_JSON = ".claude-plugin/plugin.json"
HEAD_SHA = "a" * 40
MIB = 1024 * 1024
SKILL_REF_RULE = ImplicitRule(
    name="skill-ref",
    files=["**/*.md"],
    pattern="(?P<unit>[a-z-]+):[a-z-]+",
)
Files = Mapping[str, str]
Status = Literal["existing", "planned"]


class Repo(Protocol):
    """gitrepo.GitRepo 중 이 파일이 쓰는 멤버만."""

    path: Path

    def write(self, rel: str, content: str) -> Path: ...

    def commit(self, message: str = "commit") -> str: ...

    def tag(self, name: str) -> None: ...

    def head(self) -> str: ...

    def status_porcelain(self) -> str: ...


MakeRepo = Callable[..., Repo]


# ── 픽스처 문자열과 모델 헬퍼 ──


def _plugin_json(name: str, version: str | None = None) -> str:
    version_line = "" if version is None else f', "version": "{version}"'
    return f'{{\n  "name": "{name}"{version_line}\n}}\n'


def _package_json(
    name: str, version: str | None = None, deps: Mapping[str, str] | None = None
) -> str:
    """name·version(옵션)·dependencies를 가진 package.json."""
    lines = [f'  "name": "{name}"']
    if version is not None:
        lines.append(f'  "version": "{version}"')
    if deps:
        declared = ", ".join(f'"{key}": "{value}"' for key, value in deps.items())
        lines.append(f'  "dependencies": {{{declared}}}')
    return "{\n" + ",\n".join(lines) + "\n}\n"


def _pyproject(name: str, version: str) -> str:
    return f'[project]\nname = "{name}"\nversion = "{version}"\n'


def _unit(
    unit_id: str,
    path: str | None = None,
    *,
    file: str = "package.json",
    key: str | None = None,
    current: str | None = None,
    baseline: str | None = None,
    mirrors: list[FileKey] | None = None,
    status: Status = "existing",
    depends_on: list[Dependency] | None = None,
) -> Unit:
    return Unit(
        id=unit_id,
        path=path if path is not None else unit_id,
        status=status,
        version=VersionSpec(
            file=file, key=key, current=current, baseline=baseline, mirrors=mirrors or []
        ),
        depends_on=depends_on or [],
    )


def _spec(
    *units: Unit,
    rules: list[ImplicitRule] | None = None,
    tag_format: str = "{id}-v{version}",
    externals: list[External] | None = None,
) -> Spec:
    return Spec(
        project=Project(name="repo"),
        conventions=Conventions(tag_format=tag_format),
        units=list(units),
        externals=externals or [],
        implicit_rules=rules or [],
    )


def _declared(unit: str, range_text: str) -> Dependency:
    return Dependency(unit=unit, range=range_text, via="declared")


def _implicit(unit: str, range_text: str) -> Dependency:
    return Dependency(unit=unit, range=range_text, via="implicit", note="참조")


class FakeGit:
    """계약 C7의 Git을 흉내 냅니다. 읽기만 있고 저장소는 없습니다."""

    def __init__(
        self, *, tags: list[str] | None = None, existing_revs: list[str] | None = None
    ) -> None:
        self._tags = tags or []
        self._revs = set(existing_revs or [])

    def head(self) -> str:
        return HEAD_SHA

    def tags(self) -> list[str]:
        return sorted(self._tags)

    def rev_exists(self, rev: str) -> bool:
        return rev in self._revs

    def changed_files(self, base: str, path: str) -> list[str]:
        return []

    def show(self, rev: str, file: str) -> str | None:
        return None

    def has_path(self, rev: str, path: str) -> bool:
        """A30. 이 가짜는 파일을 모르고 신규 단위 판정은 `unit_changes`(C10)의 일이므로, 여기서는
        어느 단위도 신규으로 보지 않도록 언제나 True입니다(루트 "."도 True)."""
        return True

    def file_commits(self, path: str, limit: int) -> list[str]:
        """A42. 기존 테스트 동작을 유지하기 위해 기본은 빈 목록입니다."""
        return []

    def is_shallow(self) -> bool:
        """A42. 기존 테스트 동작을 유지하기 위해 기본은 False입니다."""
        return False


def _git(fake: FakeGit) -> Git:
    """FakeGit이 Git Protocol을 만족하는지 mypy가 확인하도록 합니다."""
    git: Git = fake
    return git


# ── 저장소 준비 헬퍼 ──


def _repo_with(make_repo: MakeRepo, files: Files) -> Repo:
    repo = make_repo()
    for rel, content in files.items():
        repo.write(rel, content)
    return repo


def _infer_in(repo: Repo) -> tuple[Spec, list[OpenQuestion]]:
    """파일을 이미 쓴 저장소에서 infer_spec을 돌립니다. 단위가 있어야 하는 테스트용입니다."""
    spec, questions = infer_spec(repo.path)
    assert spec is not None, "단위가 있어야 하는데 infer_spec이 None을 돌려줬습니다"
    return spec, questions


def _infer(make_repo: MakeRepo, files: Files) -> tuple[Spec, list[OpenQuestion]]:
    """files를 쓴 저장소를 새로 만들어 infer_spec을 돌립니다. 단위가 있어야 하는 테스트용입니다."""
    return _infer_in(_repo_with(make_repo, files))


def _merge(make_repo: MakeRepo, files: Files, spec: Spec, git: Git | None = None) -> ScanResult:
    return merge_scan(spec, _repo_with(make_repo, files).path, git)


# ── 단언 헬퍼 ──


def _unit_of(spec: Spec, unit_id: str) -> Unit:
    return next(unit for unit in spec.units if unit.id == unit_id)


def _current(result: ScanResult, unit_id: str) -> str | None:
    return _unit_of(result.spec, unit_id).version.current


def _baseline(result: ScanResult, unit_id: str) -> str | None:
    return _unit_of(result.spec, unit_id).version.baseline


def _mirrors(result: ScanResult, unit_id: str) -> list[FileKey]:
    return _unit_of(result.spec, unit_id).version.mirrors


def _deps(result: ScanResult, unit_id: str) -> list[Dependency]:
    return _unit_of(result.spec, unit_id).depends_on


def _dep_units(result: ScanResult, unit_id: str) -> list[str]:
    return [dep.unit for dep in _deps(result, unit_id)]


def _asked(result: ScanResult) -> list[tuple[str, str | None]]:
    return [(question.code, question.unit) for question in result.questions]


def _toml_keys(node: object, prefix: str = "") -> set[str]:
    """tomllib로 읽은 트리의 모든 키(점 구분 경로)."""
    found: set[str] = set()
    if isinstance(node, dict):
        for key, value in node.items():
            name = f"{prefix}.{key}" if prefix else key
            found.add(name)
            found |= _toml_keys(value, name)
    elif isinstance(node, list):
        for item in node:
            found |= _toml_keys(item, prefix)
    return found


def _keys_by_unit_id(text: str) -> dict[str, set[str]]:
    """to_toml 출력에서 단위 id별 키 집합."""
    units = tomllib.loads(text)["units"]
    assert isinstance(units, list)
    return {
        unit["id"]: _toml_keys(unit, "units")
        for unit in units
        if isinstance(unit, dict) and isinstance(unit.get("id"), str)
    }


# ── glob_match (계약 보완 A8) ──


@pytest.mark.parametrize(
    ("rel", "pattern", "expected"),
    [
        # 첫 규칙: fnmatchcase(rel, pattern). *는 /도 맞춥니다.
        ("README.md", "*.md", True),
        ("docs/x.md", "*.md", True),
        ("docs/sub/x.md", "docs/*.md", True),
        ("docs/x.txt", "*.md", False),
        ("skills/x/SKILL.md", "skills/*/SKILL.md", True),
        ("agents/x/SKILL.md", "skills/*/SKILL.md", False),
        ("SKILL.md", "SKILL.md", True),
        ("sub/SKILL.md", "SKILL.md", False),
        # 두 번째 규칙: pattern이 "**/"로 시작하면 "**/"를 떼고 rel 전체와 비교합니다.
        # 이 분기가 필요한 경우: rel에 디렉터리가 없어 첫 규칙은 거짓이지만 [3:]은 참.
        ("x.md", "**/*.md", True),
        ("docs/x.md", "**/*.md", True),  # 첫 규칙에서도 참
        ("docs/sub/x.md", "**/*.md", True),
        ("a/b/c.txt", "**/*.md", False),
        ("hooks/a.json", "**/hooks/**", True),  # [3:] 비교("hooks/**")로 참
        ("docs/hooks/a.json", "**/hooks/**", True),  # 첫 규칙에서 참(**가 docs를 맞춤)
        ("docs/other/a.json", "**/hooks/**", False),  # 어느 규칙으로도 거짓
        ("b/c.md", "**/b/*.md", True),  # [3:] 비교로 참
        ("a/b/c.md", "**/b/*.md", True),  # 첫 규칙에서 참(**/b/ 앞의 **가 a를 맞춤)
        ("a/x/c.md", "**/b/*.md", False),
        ("docs/x.md", "**/docs/*.md", True),
        ("x.md", "**/docs/*.md", False),
    ],
)
def test_glob_match_follows_contract_rule(rel: str, pattern: str, expected: bool) -> None:
    assert glob_match(rel, pattern) is expected


# ── infer_spec: 인수 조건의 입력 a·b·c·z ──

INFER_FILES: Files = {
    "a/.claude-plugin/plugin.json": _plugin_json("a", "0.1.0"),
    "b/package.json": _package_json("@x/b", "1.0.0"),
    "c/pyproject.toml": '[project]\nname = "c"\ndynamic = ["version"]\n',
    "node_modules/z/package.json": _package_json("z", "1.0.0"),
}


def test_infer_spec_units_are_a_and_x_b_in_path_order(make_repo: MakeRepo) -> None:
    spec, _ = _infer(make_repo, INFER_FILES)
    assert [(unit.id, unit.path) for unit in spec.units] == [("a", "a"), ("x-b", "b")]


def test_infer_spec_leaves_one_version_key_missing_question(make_repo: MakeRepo) -> None:
    # "c에 대한" 질문입니다. 질문의 unit 값 형식은 계약에 없어 code와 개수만 봅니다.
    _, questions = _infer(make_repo, INFER_FILES)
    assert [question.code for question in questions] == ["version-key-missing"]


def test_infer_spec_ignores_node_modules_so_z_is_absent(make_repo: MakeRepo) -> None:
    spec, questions = _infer(make_repo, INFER_FILES)
    assert [unit.id for unit in spec.units] == ["a", "x-b"]
    assert [unit.path for unit in spec.units] == ["a", "b"]
    assert "z" not in [question.unit for question in questions]


def test_infer_spec_writes_only_authored_fields(make_repo: MakeRepo) -> None:
    spec, _ = _infer(make_repo, INFER_FILES)
    assert spec.project.name == "repo"
    assert spec.project.root == "."
    assert spec.conventions == Conventions()
    assert spec.externals == []
    assert spec.implicit_rules == []
    for unit in spec.units:
        assert unit.status == "existing"
        assert unit.kind is None
        assert unit.why is None
        assert unit.contract is None
        assert unit.check is None
        assert unit.depends_on == []
        assert unit.version.initial is None
        assert unit.version.current is None
        assert unit.version.baseline is None
        assert unit.version.mirrors == []
    a = _unit_of(spec, "a")
    assert (a.version.file, a.version.key) == (PLUGIN_JSON, "version")
    b = _unit_of(spec, "x-b")
    assert (b.version.file, b.version.key) == ("package.json", "version")


def test_infer_spec_project_name_is_repository_directory_name(make_repo: MakeRepo) -> None:
    repo = make_repo("my-plugin")
    repo.write("a/package.json", _package_json("a", "1.0.0"))
    spec, _ = infer_spec(repo.path)
    assert spec is not None
    assert spec.project.name == "my-plugin"


@pytest.mark.parametrize(
    "directory",
    [".github", ".venv", "__pycache__", "target", "dist", "build", "node_modules"],
)
def test_infer_spec_does_not_enter_excluded_directory(make_repo: MakeRepo, directory: str) -> None:
    files: Files = {f"{directory}/package.json": _package_json("hidden", "1.0.0")}
    spec, _ = infer_spec(_repo_with(make_repo, files).path)
    assert spec is None


def test_infer_spec_returns_none_when_there_is_no_unit(make_repo: MakeRepo) -> None:
    spec, _ = infer_spec(make_repo().path)
    assert spec is None


def test_infer_spec_plugin_json_unit_path_is_its_parent_and_root_is_dot(
    make_repo: MakeRepo,
) -> None:
    files: Files = {
        ".claude-plugin/plugin.json": _plugin_json("root", "1.0.0"),
        "deep/nested/package.json": _package_json("deep", "2.0.0"),
    }
    spec, questions = _infer(make_repo, files)
    assert questions == []
    assert [(unit.id, unit.path) for unit in spec.units] == [("deep", "deep/nested"), ("root", ".")]


def test_infer_spec_orders_units_by_path_with_root_unit_last(make_repo: MakeRepo) -> None:
    # 계약 보완 A10: path의 posix 문자열 오름차순. 루트 단위(path == ".")는 문자열로는 가장
    # 앞이지만 맨 뒤에 둡니다. 파일은 정렬된 순서가 아니게 써서 결과가 쓴 순서에 좌우되지 않는지 봅니다.
    files: Files = {
        ".claude-plugin/plugin.json": _plugin_json("root", "1.0.0"),
        "deep/nested/package.json": _package_json("deep", "2.0.0"),
        "a/package.json": _package_json("a", "3.0.0"),
    }
    spec, _ = _infer(make_repo, files)
    assert [(unit.id, unit.path) for unit in spec.units] == [
        ("a", "a"),
        ("deep", "deep/nested"),
        ("root", "."),
    ]


def test_infer_spec_orders_nested_paths_by_posix_string(make_repo: MakeRepo) -> None:
    # 계약 보완 A10: 정렬 기준은 path의 posix 문자열입니다. "-"가 "/"보다 앞이므로
    # "lib-util"이 "lib/util"보다 앞입니다. 구성요소별로 비교하면 lib/util이 먼저 옵니다.
    # A28: lib와 lib/util의 버전이 같으면 lib/util이 lib의 미러가 되어 정렬 대상에서 빠지므로
    # 버전을 다르게 둡니다. lib와 lib-util은 버전이 같아도 경로로 서로 포함하지 않아 둘 다 단위입니다.
    files: Files = {
        "lib/util/package.json": _package_json("util", "2.0.0"),
        "lib-util/package.json": _package_json("lib-util", "1.0.0"),
        "lib/package.json": _package_json("lib", "1.0.0"),
    }
    spec, _ = _infer(make_repo, files)
    assert [unit.path for unit in spec.units] == ["lib", "lib-util", "lib/util"]


def test_infer_spec_first_manifest_kind_with_version_is_the_source(make_repo: MakeRepo) -> None:
    # 한 경로에 버전 키가 있는 매니페스트가 여럿이면 MANIFEST_KINDS 순서로 첫 번째.
    files: Files = {
        "x/.claude-plugin/plugin.json": _plugin_json("x", "0.2.2"),
        "x/package.json": _package_json("x", "0.2.3"),
    }
    spec, questions = _infer(make_repo, files)
    assert questions == []
    assert _unit_of(spec, "x").version.file == PLUGIN_JSON


def test_infer_spec_package_json_becomes_source_when_plugin_json_has_no_version(
    make_repo: MakeRepo,
) -> None:
    # 버전 키가 있는 매니페스트가 하나라도 있으면 단위이고 질문이 없습니다.
    files: Files = {
        "x/.claude-plugin/plugin.json": _plugin_json("x"),
        "x/package.json": _package_json("x", "0.2.3"),
    }
    spec, questions = _infer(make_repo, files)
    assert questions == []
    assert _unit_of(spec, "x").version.file == "package.json"


@pytest.mark.parametrize(
    ("name", "expected_id"),
    [
        ("a+b", "a-b"),  # "+"만 알파벳 밖
        ("a b", "a-b"),  # 공백은 normalize_name의 구분자가 아니라 알파벳 밖 문자입니다
        ("a@b", "a-b"),
        ("a-b", "a-b"),  # 그대로
        ("A.B_C", "a-b-c"),  # normalize_name이 먼저: 소문자, "_"·"." → "-"
        ("@x/b", "x-b"),  # 인수 조건의 b 단위 이름
    ],
    ids=["plus", "space", "at", "kept", "normalize-name-first", "scoped"],
)
def test_infer_spec_replaces_characters_outside_id_alphabet(
    make_repo: MakeRepo, name: str, expected_id: str
) -> None:
    # 정본 매니페스트의 이름에 normalize_name을 적용하고 [a-z0-9._-] 밖의 문자를 "-"로.
    files: Files = {"x/package.json": _package_json(name, "1.0.0")}
    spec, _ = _infer(make_repo, files)
    assert [unit.id for unit in spec.units] == [expected_id]


def test_infer_spec_falls_back_to_path_when_names_collide(make_repo: MakeRepo) -> None:
    files: Files = {
        "x/package.json": _package_json("dup", "1.0.0"),
        "y/package.json": _package_json("dup", "1.0.0"),
    }
    spec, _ = _infer(make_repo, files)
    assert [(unit.id, unit.path) for unit in spec.units] == [("dup", "x"), ("y", "y")]


# ── 한 경로에 plugin.json 과 package.json: 인수 조건 mirrors·mirror_values ──

MIRROR_FILES: Files = {
    "x/.claude-plugin/plugin.json": _plugin_json("x", "0.2.2"),
    "x/package.json": _package_json("x", "0.2.3"),
}
PACKAGE_MIRROR = FileKey(file="package.json", key="version")
PACKAGE_MIRROR_VALUE = MirrorValue("package.json", "version", "0.2.3")


def test_merge_scan_of_inferred_spec_lists_package_json_as_mirror(make_repo: MakeRepo) -> None:
    # 병합 뒤 mirrors==[FileKey("package.json","version")], mirror_values[0].value=="0.2.3".
    # 발견과 병합이 같은 트리를 봐야 하므로 저장소는 한 번만 만들어 재사용합니다.
    repo = _repo_with(make_repo, MIRROR_FILES)
    inferred, _ = _infer_in(repo)
    result = merge_scan(inferred, repo.path, None)
    unit = _unit_of(result.spec, "x")
    assert unit.version.file == PLUGIN_JSON
    assert unit.version.current == "0.2.2"
    assert unit.version.mirrors == [PACKAGE_MIRROR]
    assert result.facts["x"].mirror_values == (PACKAGE_MIRROR_VALUE,)
    assert result.facts["x"].current == "0.2.2"


@pytest.mark.parametrize(
    "authored_mirrors",
    [[], [FileKey(file="Cargo.toml", key="package.version")]],
    ids=["empty", "stale"],
)
def test_merge_scan_recomputes_mirrors_regardless_of_authored(
    make_repo: MakeRepo, authored_mirrors: list[FileKey]
) -> None:
    spec = _spec(_unit("x", file=PLUGIN_JSON, mirrors=authored_mirrors))
    result = _merge(make_repo, MIRROR_FILES, spec)
    assert _mirrors(result, "x") == [PACKAGE_MIRROR]
    assert result.facts["x"].mirror_values == (PACKAGE_MIRROR_VALUE,)


@pytest.mark.parametrize(
    ("unit", "files", "expected_mirrors", "expected_values"),
    [
        (
            _unit("x"),
            {
                "x/package.json": _package_json("x", "1.4.0"),
                "x/pyproject.toml": _pyproject("x", "1.4.0"),
            },
            [FileKey(file="pyproject.toml", key="project.version")],
            (MirrorValue("pyproject.toml", "project.version", "1.4.0"),),
        ),
        (
            _unit("x", file=PLUGIN_JSON),
            {
                "x/.claude-plugin/plugin.json": _plugin_json("x", "0.2.2"),
                "x/package.json": _package_json("x"),  # 버전 키 없음
            },
            [],
            (),
        ),
        (_unit("x"), {"x/package.json": _package_json("x", "1.0.0")}, [], ()),
    ],
    ids=["toml-mirror", "mirror-without-version-key", "single-manifest"],
)
def test_merge_scan_lists_only_other_manifests_with_version_key_as_mirrors(
    make_repo: MakeRepo,
    unit: Unit,
    files: Files,
    expected_mirrors: list[FileKey],
    expected_values: tuple[MirrorValue, ...],
) -> None:
    result = _merge(make_repo, files, _spec(unit))
    assert _mirrors(result, "x") == expected_mirrors
    assert result.facts["x"].mirror_values == expected_values


# ── to_toml ──


def test_to_toml_of_inferred_spec_starts_with_schema_one(make_repo: MakeRepo) -> None:
    spec, _ = _infer(make_repo, INFER_FILES)
    assert to_toml(spec).startswith("schema = 1")


def test_to_toml_of_inferred_spec_has_no_current_baseline_or_same_path_mirror_keys(
    make_repo: MakeRepo,
) -> None:
    # C8 인수 조건의 "current·baseline·mirrors 키가 없다"를 A29로 좁입니다. 출력에 없는 것은
    # 같은 path의 비정본 매니페스트 미러(scan 소유)까지이고, 중첩 미러(저작 소유)는 출력합니다
    # (tests/test_nested_mirrors.py). a에 같은 path 미러 후보(package.json)를 두고 확인합니다.
    files: Files = {**INFER_FILES, "a/package.json": _package_json("a", "0.1.0")}
    spec, _ = _infer(make_repo, files)
    text = to_toml(spec)
    assert _toml_keys(tomllib.loads(text)).isdisjoint({"current", "baseline"})
    mirrors = [
        (mirror.file, mirror.key)
        for unit in parse_spec(text).units
        for mirror in unit.version.mirrors
    ]
    assert ("package.json", "version") not in mirrors


def test_to_toml_of_inferred_spec_round_trips_through_parse_spec(make_repo: MakeRepo) -> None:
    spec, _ = _infer(make_repo, INFER_FILES)
    reparsed = parse_spec(to_toml(spec))
    errors = [issue for issue in validate_spec(reparsed) if issue.severity == "error"]
    assert errors == []
    assert [(u.id, u.path, u.version.file, u.version.key) for u in reparsed.units] == [
        (u.id, u.path, u.version.file, u.version.key) for u in spec.units
    ]


def test_to_toml_drops_none_values_and_keeps_set_values() -> None:
    spec = _spec(
        _unit("a", current="1.2.3", baseline="a-v1.2.3"),
        _unit("b", file="pyproject.toml"),
    )
    keys = _keys_by_unit_id(to_toml(spec))
    assert {"units.version.current", "units.version.baseline"} <= keys["a"]
    assert "units.version.current" not in keys["b"]
    assert "units.version.baseline" not in keys["b"]


def test_to_toml_writes_schema_as_integer_one() -> None:
    schema = tomllib.loads(to_toml(_spec(_unit("a"))))["schema"]
    assert schema == 1 and isinstance(schema, int)


# ── to_toml: 계약 보완 A9 (None뿐 아니라 빈 배열·빈 표도 제거) ──

EMPTY_COLLECTION_KEYS = ("mirrors", "depends_on", "externals", "implicit_rules")


def _spec_with_empty_collections() -> Spec:
    """네 컬렉션이 모두 빈 배열이고 current·baseline만 값이 있는 명세."""
    return _spec(_unit("a", current="1.2.3", baseline="a-v1.2.3", mirrors=[], depends_on=[]))


@pytest.mark.parametrize(
    "key_name",
    ["mirrors", "current", "baseline", "depends_on", "externals", "implicit_rules"],
)
def test_to_toml_of_inferred_spec_text_has_no_empty_or_scan_owned_key_name(
    make_repo: MakeRepo, key_name: str
) -> None:
    # 계약 보완 A9: 추정만 한 명세에는 빈 배열(mirrors, depends_on, externals, implicit_rules)과
    # None(current, baseline)인 키가 출력에 없습니다. 위 _toml_keys 단언은 접두사가 붙은
    # 경로("units.version.mirrors")를 모아 빈 배열 키를 놓치므로 텍스트에서 직접 봅니다.
    spec, _ = _infer(make_repo, INFER_FILES)
    assert key_name not in to_toml(spec)


@pytest.mark.parametrize("key_name", EMPTY_COLLECTION_KEYS)
def test_to_toml_omits_key_of_empty_collection(key_name: str) -> None:
    # 계약 보완 A9: None이 아닌 값이 있는 단위라도 빈 배열인 키는 빠지고, 값이 있는 키는 남습니다.
    text = to_toml(_spec_with_empty_collections())
    assert key_name not in text
    assert {"units.version.current", "units.version.baseline"} <= _keys_by_unit_id(text)["a"]


@pytest.mark.parametrize(
    ("key_name", "spec"),
    [
        (
            "mirrors",
            _spec(_unit("a", mirrors=[FileKey(file="pyproject.toml", key="project.version")])),
        ),
        ("depends_on", _spec(_unit("a", depends_on=[_declared("b", ">=1.0.0")]), _unit("b"))),
        (
            "externals",
            _spec(_unit("a"), externals=[External(id="llm-adapters", ref="libs-py@0.1.3")]),
        ),
        ("implicit_rules", _spec(_unit("a"), rules=[SKILL_REF_RULE])),
    ],
    ids=["mirrors", "depends_on", "externals", "implicit_rules"],
)
def test_to_toml_keeps_key_of_collection_with_values(key_name: str, spec: Spec) -> None:
    # 계약 보완 A9: 값이 있는 배열은 그대로 남습니다.
    text = to_toml(spec)
    assert key_name in text
    assert parse_spec(text) == spec


def test_to_toml_round_trip_of_inferred_spec_equals_original(make_repo: MakeRepo) -> None:
    # 계약 보완 A9: 빈 배열이 빠진 출력을 parse_spec으로 다시 읽으면 기본값([])이 채워져
    # 원래 명세와 같습니다.
    spec, _ = _infer(make_repo, INFER_FILES)
    assert parse_spec(to_toml(spec)) == spec


def test_to_toml_round_trip_of_spec_with_empty_collections_equals_original() -> None:
    # 값이 있는 필드와 빈 배열이 섞인 명세도 왕복합니다.
    spec = _spec_with_empty_collections()
    assert parse_spec(to_toml(spec)) == spec


# ── 병합: version.current ──

SHARED_FILES: Files = {"shared/.claude-plugin/plugin.json": _plugin_json("shared", "0.2.2")}


CURRENT_MISMATCH = Mismatch(
    unit="shared", field="version.current", authored="0.0.9", scanned="0.2.2"
)


@pytest.mark.parametrize(
    ("authored_current", "expected_mismatches"),
    [("0.0.9", [CURRENT_MISMATCH]), ("0.2.2", []), (None, [])],
    ids=["differs", "equal", "absent"],
)
def test_merge_scan_overwrites_current_and_reports_mismatch_only_when_differs(
    make_repo: MakeRepo, authored_current: str | None, expected_mismatches: list[Mismatch]
) -> None:
    # 인수 조건: 저작 current="0.0.9", 매니페스트 0.2.2이면 병합 명세와 facts의 current가
    # "0.2.2"이고 Mismatch(unit, "version.current", "0.0.9", "0.2.2")가 하나 있습니다.
    spec = _spec(_unit("shared", file=PLUGIN_JSON, current=authored_current))
    result = _merge(make_repo, SHARED_FILES, spec)
    assert _current(result, "shared") == "0.2.2"
    assert result.facts["shared"].current == "0.2.2"
    assert result.mismatches == expected_mismatches


@pytest.mark.parametrize(
    ("unit", "files", "expected"),
    [
        (
            _unit("lib", file="pyproject.toml"),
            {"lib/pyproject.toml": _pyproject("lib", "3.1.4")},
            "3.1.4",
        ),
        (_unit("root", path="."), {"package.json": _package_json("root", "7.0.0")}, "7.0.0"),
        (
            _unit("x", key="x-version"),
            {"x/package.json": '{"name": "x", "version": "9.9.9", "x-version": "1.0.0"}\n'},
            "1.0.0",
        ),
    ],
    ids=["toml-dotted-key", "path-dot", "authored-key-over-default"],
)
def test_merge_scan_reads_current_by_path_file_and_key(
    make_repo: MakeRepo, unit: Unit, files: Files, expected: str
) -> None:
    result = _merge(make_repo, files, _spec(unit))
    assert _current(result, unit.id) == expected


# ── 병합: version.baseline ──

SHARED_TAG = "shared-v0.2.2"


def _tagged_shared(make_repo: MakeRepo, tag: str | None = SHARED_TAG) -> Repo:
    repo = _repo_with(make_repo, SHARED_FILES)
    repo.commit("c1")
    if tag is not None:
        repo.tag(tag)
    return repo


def _merge_with_real_git(
    make_repo: MakeRepo, spec: Spec, tag: str | None = SHARED_TAG
) -> ScanResult:
    repo = _tagged_shared(make_repo, tag)
    return merge_scan(spec, repo.path, open_git(repo.path))


BASELINE_MISMATCH = Mismatch(
    unit="shared", field="version.baseline", authored="shared-v0.1.0", scanned=SHARED_TAG
)


@pytest.mark.parametrize(
    ("tag", "authored_baseline", "expected_baseline", "expected_mismatches"),
    [
        (SHARED_TAG, None, SHARED_TAG, []),
        (SHARED_TAG, "shared-v0.1.0", SHARED_TAG, [BASELINE_MISMATCH]),
        (None, "deadbeef" * 5, None, []),
    ],
    ids=["tag-present", "tag-present-authored-differs", "tag-absent-rev-missing"],
)
def test_merge_scan_baseline_from_tag_or_rev_existence(
    make_repo: MakeRepo,
    tag: str | None,
    authored_baseline: str | None,
    expected_baseline: str | None,
    expected_mismatches: list[Mismatch],
) -> None:
    # 태그 shared-v0.2.2가 있으면 baseline이 그 값. 저작값이 다르면 version.baseline 불일치.
    # 태그가 없고 저작값이 존재하지 않는 rev이면 None.
    spec = _spec(_unit("shared", file=PLUGIN_JSON, baseline=authored_baseline))
    result = _merge_with_real_git(make_repo, spec, tag)
    assert _baseline(result, "shared") == expected_baseline
    assert result.mismatches == expected_mismatches


def test_merge_scan_keeps_authored_baseline_that_is_an_existing_commit(make_repo: MakeRepo) -> None:
    # 태그가 없고 저작값이 존재하는 커밋 sha이면 유지합니다.
    repo = _tagged_shared(make_repo, tag=None)
    sha = repo.head()
    spec = _spec(_unit("shared", file=PLUGIN_JSON, baseline=sha))
    result = merge_scan(spec, repo.path, open_git(repo.path))
    assert _baseline(result, "shared") == sha
    assert result.mismatches == []


def test_merge_scan_baseline_tag_follows_tag_format(make_repo: MakeRepo) -> None:
    repo = _tagged_shared(make_repo, tag="shared/0.2.2")
    spec = _spec(_unit("shared", file=PLUGIN_JSON), tag_format="{id}/{version}")
    result = merge_scan(spec, repo.path, open_git(repo.path))
    assert _baseline(result, "shared") == "shared/0.2.2"


def test_merge_scan_git_none_keeps_authored_baseline_without_raising(make_repo: MakeRepo) -> None:
    # 인수 조건: merge_scan(..., git=None)은 예외 없이 저작 baseline을 유지합니다 (Q2).
    spec = _spec(_unit("shared", file=PLUGIN_JSON, baseline="not-a-real-rev"))
    result = _merge(make_repo, SHARED_FILES, spec, None)
    assert _baseline(result, "shared") == "not-a-real-rev"
    assert _current(result, "shared") == "0.2.2"
    assert result.mismatches == []


def test_merge_scan_git_none_does_not_look_for_tags(make_repo: MakeRepo) -> None:
    # 태그가 실제로 있어도 git이 None이면 저작값을 그대로 둡니다.
    repo = _tagged_shared(make_repo)
    spec = _spec(_unit("shared", file=PLUGIN_JSON, baseline="authored-v0.1.0"))
    result = merge_scan(spec, repo.path, None)
    assert _baseline(result, "shared") == "authored-v0.1.0"
    assert result.mismatches == []


def test_merge_scan_fake_git_takes_tag_for_baseline(make_repo: MakeRepo) -> None:
    # 가짜 Git: 태그가 있으면 그 값. 저작값과 다르면 불일치.
    # 태그는 C8대로 tag_format(id=shared, version=current 0.2.2)로 만든 shared-v0.2.2입니다.
    spec = _spec(_unit("shared", file=PLUGIN_JSON, baseline="old"))
    git = _git(FakeGit(tags=[SHARED_TAG]))
    result = _merge(make_repo, SHARED_FILES, spec, git)
    assert _current(result, "shared") == "0.2.2"
    assert _baseline(result, "shared") == SHARED_TAG
    assert result.mismatches == [
        Mismatch(unit="shared", field="version.baseline", authored="old", scanned=SHARED_TAG)
    ]


def test_merge_scan_fake_git_tag_is_built_from_current_version(make_repo: MakeRepo) -> None:
    # 태그 이름은 tag_format.format(id=, version=current)입니다. 다른 버전의 태그는 아닙니다.
    spec = _spec(_unit("shared", file=PLUGIN_JSON))
    result = _merge(make_repo, SHARED_FILES, spec, _git(FakeGit(tags=["shared-v9.9.9"])))
    assert _baseline(result, "shared") is None


def test_merge_scan_fake_git_keeps_authored_baseline_only_when_rev_exists(
    make_repo: MakeRepo,
) -> None:
    # 태그가 없으면 저작값이 rev_exists일 때만 유지합니다.
    files: Files = {
        "a/.claude-plugin/plugin.json": _plugin_json("a", "0.1.0"),
        "b/.claude-plugin/plugin.json": _plugin_json("b", "0.1.0"),
    }
    spec = _spec(
        _unit("a", file=PLUGIN_JSON, baseline="abc123"),
        _unit("b", file=PLUGIN_JSON, baseline="zzz"),
    )
    git = _git(FakeGit(existing_revs=["abc123"]))
    result = _merge(make_repo, files, spec, git)
    assert _baseline(result, "a") == "abc123"
    assert _baseline(result, "b") is None
    assert result.mismatches == []


# ── 병합: declared 의존 ──

A_AND_B_FILES: Files = {
    "a/.claude-plugin/plugin.json": _plugin_json("a", "0.1.0"),
    "b/package.json": _package_json("b", "1.0.0", {"a": ">=0.1.0"}),
}
A_UNIT = _unit("a", file=PLUGIN_JSON)


def test_merge_scan_adds_declared_dependency_matched_by_normalized_name(
    make_repo: MakeRepo,
) -> None:
    spec = _spec(A_UNIT, _unit("b"))
    result = _merge(make_repo, A_AND_B_FILES, spec)
    assert _deps(result, "b") == [_declared("a", ">=0.1.0")]


def test_merge_scan_matches_scoped_package_name(make_repo: MakeRepo) -> None:
    # "@x/b"는 normalize_name으로 "x-b"입니다. 소비자가 "@x/b"를 의존하면 맞습니다.
    files: Files = {
        "b/package.json": _package_json("@x/b", "1.0.0"),
        "c/package.json": _package_json("c", "1.0.0", {"@x/b": ">=1.0.0"}),
    }
    spec = _spec(_unit("x-b", path="b"), _unit("c"))
    result = _merge(make_repo, files, spec)
    assert _deps(result, "c") == [_declared("x-b", ">=1.0.0")]


def test_merge_scan_replaces_authored_declared_range_without_mismatch(make_repo: MakeRepo) -> None:
    # 인수 조건: 미리 적힌 declared 항목의 범위가 달라도 교체만 하고 불일치는 내지 않습니다.
    spec = _spec(A_UNIT, _unit("b", depends_on=[_declared("a", ">=0.0.1")]))
    result = _merge(make_repo, A_AND_B_FILES, spec)
    assert _deps(result, "b") == [_declared("a", ">=0.1.0")]
    assert result.mismatches == []


def test_merge_scan_drops_authored_declared_dependency_absent_from_manifests(
    make_repo: MakeRepo,
) -> None:
    # declared 항목은 모두 버리고 다시 계산합니다. 매니페스트에 없으면 사라집니다.
    files: Files = {
        "a/.claude-plugin/plugin.json": _plugin_json("a", "0.1.0"),
        "b/package.json": _package_json("b", "1.0.0"),
    }
    spec = _spec(A_UNIT, _unit("b", depends_on=[_declared("a", ">=1")]))
    result = _merge(make_repo, files, spec)
    assert _deps(result, "b") == []


@pytest.mark.parametrize(
    ("implicit_range", "expected_mismatches"),
    [
        (
            ">=0.2.0 <0.3",
            [
                Mismatch(
                    unit="b", field="depends_on.range", authored=">=0.2.0 <0.3", scanned=">=0.1.0"
                )
            ],
        ),
        (">=0.1.0", []),
    ],
    ids=["differs", "equal"],
)
def test_merge_scan_keeps_implicit_item_and_reports_range_mismatch_only_when_differs(
    make_repo: MakeRepo, implicit_range: str, expected_mismatches: list[Mismatch]
) -> None:
    # 인수 조건: 같은 쌍의 implicit 항목 범위가 다르면 depends_on.range 불일치. 둘 다 남습니다.
    implicit = _implicit("a", implicit_range)
    spec = _spec(A_UNIT, _unit("b", depends_on=[implicit]))
    result = _merge(make_repo, A_AND_B_FILES, spec)
    assert _deps(result, "b") == [_declared("a", ">=0.1.0"), implicit]
    assert result.mismatches == expected_mismatches


def test_merge_scan_keeps_only_first_manifest_kind_for_duplicate_pair(make_repo: MakeRepo) -> None:
    # 같은 쌍이 여럿이면 매니페스트 우선순위로 첫 번째 하나만 둡니다.
    files: Files = {
        "a/.claude-plugin/plugin.json": _plugin_json("a", "0.1.0"),
        "b/package.json": _package_json("b", "1.0.0", {"a": ">=1.0.0"}),
        "b/pyproject.toml": '[project]\nname = "b"\nversion = "1.0.0"\ndependencies = ["a>=2.0.0"]\n',
    }
    result = _merge(make_repo, files, _spec(A_UNIT, _unit("b")))
    assert _deps(result, "b") == [_declared("a", ">=1.0.0")]


def test_merge_scan_collects_dependencies_from_every_manifest_of_the_unit(
    make_repo: MakeRepo,
) -> None:
    # 단위의 4종 매니페스트 전부에서 모읍니다. 정본(plugin.json)이 아니어도 셉니다.
    files: Files = {
        "a/.claude-plugin/plugin.json": _plugin_json("a", "0.1.0"),
        "c/Cargo.toml": '[package]\nname = "c"\nversion = "1.0.0"\n',
        "ws/.claude-plugin/plugin.json": _plugin_json("ws", "1.0.0"),
        "ws/Cargo.toml": (
            '[package]\nname = "ws"\nversion = "1.0.0"\n\n[dependencies]\na = "0.1"\n'
            '\n[dev-dependencies]\nc = "1"\n'
        ),
    }
    spec = _spec(A_UNIT, _unit("c", file="Cargo.toml"), _unit("ws", file=PLUGIN_JSON))
    result = _merge(make_repo, files, spec)
    assert sorted(_deps(result, "ws"), key=lambda dep: dep.unit) == [
        _declared("a", "0.1"),
        _declared("c", "1"),
    ]


def test_merge_scan_skips_dependency_name_matching_two_units(make_repo: MakeRepo) -> None:
    # 이름이 둘 이상의 단위에 맞으면 건너뜁니다.
    files: Files = {
        "a1/package.json": _package_json("a", "1.0.0"),
        "a2/package.json": _package_json("a", "1.0.0"),
        "c/package.json": _package_json("c", "1.0.0", {"a": ">=1.0.0"}),
    }
    spec = _spec(_unit("a1", path="a1"), _unit("a2", path="a2"), _unit("c"))
    result = _merge(make_repo, files, spec)
    assert _deps(result, "c") == []


def test_merge_scan_ignores_dependency_on_a_name_that_is_no_unit(make_repo: MakeRepo) -> None:
    files: Files = {"b/package.json": _package_json("b", "1.0.0", {"left-pad": "^1.0.0"})}
    result = _merge(make_repo, files, _spec(_unit("b")))
    assert _deps(result, "b") == []


# ── 병합: planned 단위 ──


@pytest.mark.parametrize(
    ("files", "expected_status", "expected_current"),
    [
        ({"newpkg/package.json": _package_json("newpkg", "0.1.0")}, "existing", "0.1.0"),
        ({}, "planned", None),
    ],
    ids=["manifest-found", "no-manifest"],
)
def test_merge_scan_planned_unit_becomes_existing_only_when_manifest_found(
    make_repo: MakeRepo, files: Files, expected_status: str, expected_current: str | None
) -> None:
    # 인수 조건: planned 단위의 path에 매니페스트가 있으면 status=="existing", current 채움.
    # facts는 existing 단위 id → 사실입니다.
    result = _merge(make_repo, files, _spec(_unit("newpkg", status="planned")))
    assert _unit_of(result.spec, "newpkg").status == expected_status
    assert _current(result, "newpkg") == expected_current
    assert ("newpkg" in result.facts) == (expected_status == "existing")
    if expected_status == "existing":
        assert result.facts["newpkg"].current == expected_current


# ── 병합: implicit_rules ──

RULE_FILES: Files = {
    "shared/.claude-plugin/plugin.json": _plugin_json("shared", "0.2.2"),
    "ws/.claude-plugin/plugin.json": _plugin_json("ws", "0.6.0"),
}
MARKER = "shared:review-packet\n"


NO_FILES: Files = {}


def _rule_merge(
    make_repo: MakeRepo,
    ws_files: Files = NO_FILES,
    *,
    ws_depends_on: list[Dependency] | None = None,
) -> ScanResult:
    """shared·ws 저장소에 ws_files를 더해 skill-ref 규칙으로 병합합니다."""
    ws = _unit("ws", file=PLUGIN_JSON, depends_on=ws_depends_on)
    spec = _spec(_unit("shared", file=PLUGIN_JSON), ws, rules=[SKILL_REF_RULE])
    files: Files = {**RULE_FILES, **{f"ws/{rel}": text for rel, text in ws_files.items()}}
    return _merge(make_repo, files, spec)


def test_merge_scan_implicit_rule_adds_dependency_for_captured_unit(make_repo: MakeRepo) -> None:
    # 인수 조건: 소비자 docs/x.md 의 "shared:review-packet" → Dependency("shared", via="implicit").
    result = _rule_merge(make_repo, {"docs/x.md": "참조: shared:review-packet\n"})
    assert _dep_units(result, "ws") == ["shared"]
    assert _deps(result, "shared") == []


def test_merge_scan_implicit_rule_dependency_has_no_range_and_rule_note(
    make_repo: MakeRepo,
) -> None:
    # note가 "rule:skill-ref"로 시작합니다(<파일> 형식은 계약에 없어 앞부분만 봅니다).
    result = _rule_merge(make_repo, {"docs/x.md": MARKER})
    (dep,) = _deps(result, "ws")
    assert (dep.unit, dep.via, dep.range) == ("shared", "implicit", None)
    assert dep.note is not None and dep.note.startswith("rule:skill-ref")


@pytest.mark.parametrize(
    "content",
    ["ws:self\n", "nobody:foo\n", "shared review-packet\n"],
    ids=["own-id", "not-a-unit", "no-colon-pattern"],
)
def test_merge_scan_implicit_rule_ignores_own_id_and_unknown_captures(
    make_repo: MakeRepo, content: str
) -> None:
    result = _rule_merge(make_repo, {"docs/x.md": content})
    assert _deps(result, "ws") == []


@pytest.mark.parametrize(
    ("rel", "matches"),
    [
        ("docs/x.md", True),
        ("docs/deep/x.md", True),
        ("x.md", True),
        ("docs/x.txt", False),
        ("docs/SKILL.md.bak", False),
    ],
    ids=["docs", "nested", "top-level", "other-suffix", "suffix-inside-name"],
)
def test_merge_scan_implicit_rule_reads_only_files_matching_glob(
    make_repo: MakeRepo, rel: str, matches: bool
) -> None:
    result = _rule_merge(make_repo, {rel: MARKER})
    assert _dep_units(result, "ws") == (["shared"] if matches else [])


def test_merge_scan_implicit_rule_does_not_add_when_pair_already_exists(
    make_repo: MakeRepo,
) -> None:
    # 그 쌍의 항목이 이미 있으면 더하지 않습니다. 저작 implicit 항목은 그대로 남습니다.
    authored = Dependency(unit="shared", range=">=0.2.0 <0.3", via="implicit", note="저작")
    result = _rule_merge(make_repo, {"docs/x.md": MARKER}, ws_depends_on=[authored])
    assert _deps(result, "ws") == [authored]


def test_merge_scan_implicit_rule_does_not_add_when_declared_pair_exists(
    make_repo: MakeRepo,
) -> None:
    # declared로 그 쌍이 생겼어도 더하지 않습니다.
    package_json = _package_json("ws", "0.6.0", {"shared": ">=0.2.0"})
    result = _rule_merge(make_repo, {"docs/x.md": MARKER, "package.json": package_json})
    assert _deps(result, "ws") == [_declared("shared", ">=0.2.0")]


@pytest.mark.parametrize(
    "rel",
    [
        ".hidden/x.md",
        "node_modules/x.md",
        "__pycache__/x.md",
        "target/x.md",
        "dist/x.md",
        "build/x.md",
        ".claude-plugin/x.md",
    ],
    ids=["dot-dir", "node_modules", "pycache", "target", "dist", "build", "plugin-dir"],
)
def test_merge_scan_implicit_rule_skips_excluded_directories(make_repo: MakeRepo, rel: str) -> None:
    # 발견과 같은 제외 규칙입니다.
    result = _rule_merge(make_repo, {rel: MARKER})
    assert _deps(result, "ws") == []


def test_merge_scan_implicit_rule_skips_file_over_one_mib(make_repo: MakeRepo) -> None:
    # 1 MiB 넘는 파일은 건너뜁니다.
    result = _rule_merge(make_repo, {"docs/big.md": MARKER + "x" * MIB})
    assert _deps(result, "ws") == []


@pytest.mark.parametrize(
    ("size", "expected_units"),
    [(MIB, ["shared"]), (MIB + 1, [])],
    ids=["exactly-one-mib", "one-mib-plus-one-byte"],
)
def test_merge_scan_implicit_rule_reads_file_up_to_exactly_one_mib(
    make_repo: MakeRepo, size: int, expected_units: list[str]
) -> None:
    # 경계: 정확히 1 MiB는 읽고 1 MiB + 1바이트는 건너뜁니다.
    # 채움은 개행이라 규칙 패턴 [a-z-]+의 캡처가 길어지지 않고, 마커는 파일 맨 끝에 둬서
    # 마지막 바이트까지 읽었음을 확인합니다. 채움 길이는 바이트 수(마커는 ASCII)입니다.
    result = _rule_merge(make_repo, {"docs/edge.md": "\n" * (size - len(MARKER)) + MARKER})
    assert _dep_units(result, "ws") == expected_units


def test_merge_scan_implicit_rule_replaces_invalid_utf8(make_repo: MakeRepo) -> None:
    # UTF-8 errors="replace". 깨진 바이트가 있어도 예외 없이 읽습니다.
    repo = _repo_with(make_repo, RULE_FILES)
    docs = repo.path / "ws" / "docs"
    docs.mkdir(parents=True)
    (docs / "x.md").write_bytes(MARKER.encode() + b"\xff\xfe")
    spec = _spec(
        _unit("shared", file=PLUGIN_JSON), _unit("ws", file=PLUGIN_JSON), rules=[SKILL_REF_RULE]
    )
    result = merge_scan(spec, repo.path, None)
    assert _dep_units(result, "ws") == ["shared"]


def test_merge_scan_without_rules_adds_nothing(make_repo: MakeRepo) -> None:
    files: Files = {**RULE_FILES, "ws/docs/x.md": MARKER}
    spec = _spec(_unit("shared", file=PLUGIN_JSON), _unit("ws", file=PLUGIN_JSON))
    result = _merge(make_repo, files, spec)
    assert _deps(result, "ws") == []


def test_merge_scan_implicit_rule_applies_to_every_unit(make_repo: MakeRepo) -> None:
    # 각 단위 path 아래 파일을 봅니다. 제공자도 소비자가 될 수 있습니다.
    files: Files = {**RULE_FILES, "shared/README.md": "ws:dev-workflow\n", "ws/docs/x.md": MARKER}
    spec = _spec(
        _unit("shared", file=PLUGIN_JSON), _unit("ws", file=PLUGIN_JSON), rules=[SKILL_REF_RULE]
    )
    result = _merge(make_repo, files, spec)
    assert _dep_units(result, "shared") == ["ws"]
    assert _dep_units(result, "ws") == ["shared"]


# ── 병합: 버전 파일을 읽을 수 없음 ──

UNREADABLE = [("manifest-unreadable", "a")]


@pytest.mark.parametrize(
    ("content", "case"),
    [
        ('{"name": "a", "version": ', "broken-json"),
        ('{"name": "a"}', "missing-key"),
        ('{"name": "a", "version": 1}', "non-string-version"),
    ],
    ids=["broken-json", "missing-key", "non-string-version"],
)
def test_merge_scan_unreadable_version_file_is_manifest_unreadable(
    make_repo: MakeRepo, content: str, case: str
) -> None:
    # 인수 조건: 깨진 JSON이면 그 단위에 manifest-unreadable 질문, facts[id].current is None.
    result = _merge(make_repo, {"a/package.json": content}, _spec(_unit("a")))
    assert _asked(result) == UNREADABLE
    assert result.facts["a"].current is None
    assert _current(result, "a") is None


def test_merge_scan_missing_version_file_is_manifest_unreadable(make_repo: MakeRepo) -> None:
    result = _merge(make_repo, {}, _spec(_unit("a")))
    assert _asked(result) == UNREADABLE
    assert result.facts["a"].current is None


def test_merge_scan_unreadable_version_file_is_question_not_mismatch(make_repo: MakeRepo) -> None:
    # 저작 current가 있었어도 읽을 수 없으면 불일치가 아니라 질문으로만 알립니다.
    result = _merge(make_repo, {"a/package.json": "{"}, _spec(_unit("a", current="1.0.0")))
    assert _current(result, "a") is None
    assert _asked(result) == UNREADABLE
    assert result.mismatches == []


def test_merge_scan_unreadable_question_does_not_stop_other_units(make_repo: MakeRepo) -> None:
    files: Files = {"a/package.json": "{", "b/package.json": _package_json("b", "2.0.0")}
    result = _merge(make_repo, files, _spec(_unit("a"), _unit("b")))
    assert _asked(result) == UNREADABLE
    assert _current(result, "b") == "2.0.0"


# ── 읽기 전용: scan 계열 함수 뒤에 git status --porcelain이 비어 있습니다 ──


def test_infer_spec_leaves_repository_clean(make_repo: MakeRepo) -> None:
    repo = _repo_with(make_repo, INFER_FILES)
    repo.commit("c1")
    infer_spec(repo.path)
    assert repo.status_porcelain() == ""


def test_merge_scan_leaves_repository_clean(make_repo: MakeRepo) -> None:
    files: Files = {
        **MIRROR_FILES,
        **RULE_FILES,
        "ws/docs/x.md": MARKER,
        "ws/package.json": _package_json("ws", "0.6.0", {"x": ">=0.2.0"}),
        "broken/package.json": "{",
    }
    repo = _repo_with(make_repo, files)
    sha = repo.commit("c1")
    repo.tag("x-v0.2.2")
    inferred, _ = infer_spec(repo.path)
    assert inferred is not None
    spec = _spec(*[unit.model_copy(deep=True) for unit in inferred.units], rules=[SKILL_REF_RULE])
    merge_scan(spec, repo.path, open_git(repo.path))
    assert repo.status_porcelain() == ""
    assert repo.head() == sha
