"""중첩 매니페스트 → 미러 인수 테스트 (설계서 「실사용 시험 반영 설계」 A28·A29, C8·C5·C11).

- A28 (C8 발견): 단위 후보 B의 path가 다른 후보 A의 path 아래에 있고, B의 정본이
  plugin.json이 아니며, A·B의 버전이 둘 다 읽히고 같으면 B는 단위가 아니라 A의 미러입니다.
  A의 `version.mirrors`에 `FileKey(<B.path에서 A.path를 뗀 상대>/<B.file>, B.key)`를
  둡니다. 값이 다르거나 B가 plugin.json이면 지금처럼 별도 단위이고 `one-commit-one-unit`
  경고가 납니다(I7 유지). 가장 가까운 상위 후보 하나에만 붙습니다.
- A29: file에 "/"가 든 미러(중첩 미러)는 저작 소유입니다. `to_toml(infer_spec)`이 이를
  출력하고, `merge_scan`은 저작된 중첩 미러를 버리지 않고 값을 `facts.mirror_values`에
  더합니다. 읽을 수 없으면 `manifest-unreadable` 질문입니다. 같은 path의 비정본 매니페스트
  미러는 지금처럼 scan 소유입니다.

발견은 임시 저장소의 실제 파일로 봅니다. 병합은 A28과 독립적으로 확인하도록 rf.spec
모델로 직접 지은 저작 명세를 씁니다. 기대값은 설계서에서 손으로 도출한 리터럴입니다.
계약이 정하지 않은 값(질문·검사의 message, `mirrors`와 `mirror_values`의 순서)은
단언하지 않습니다. 마지막 절은 이 저장소에서 겪은 시험을 합성 저장소로 재현합니다
(CLI만 subprocess로, `tests/test_cli.py` 방식).

이 파일이 `gitrepo`를 import하지 않는 이유는 tests/test_gitq.py 머리말과 같습니다.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Literal, Protocol

import pytest
from rf.checks import one_commit_one_unit, single_source
from rf.plan import Plan, load_plan
from rf.report import CheckResult, OpenQuestion
from rf.scan import MirrorValue, ScanResult, UnitFacts, infer_spec, merge_scan, to_toml
from rf.spec import (
    Conventions,
    FileKey,
    Project,
    Spec,
    Unit,
    VersionSpec,
    parse_spec,
    validate_spec,
)

pytest_plugins = ["gitrepo"]

PROJECT_DIR = Path(__file__).resolve().parent.parent
SCRIPT = PROJECT_DIR / "scripts" / "release_flow.py"
_TIMEOUT_SECONDS = 60
PLUGIN_JSON = ".claude-plugin/plugin.json"
NESTED_PYPROJECT = FileKey(file="sub/pyproject.toml", key="project.version")
Result = Literal["pass", "warn", "block", "unverified"]
Files = Mapping[str, str]


class Repo(Protocol):
    """gitrepo.GitRepo 중 이 파일이 쓰는 멤버만."""

    path: Path

    def write(self, rel: str, content: str) -> Path: ...

    def commit(self, message: str = "commit") -> str: ...

    def status_porcelain(self) -> str: ...


MakeRepo = Callable[..., Repo]


@pytest.fixture(autouse=True)
def _isolated_git(git_env: Mapping[str, str]) -> None:
    """CLI 자식 프로세스가 gitrepo의 격리 환경(HOME, 전역 git 설정 무시)을 상속하게 합니다."""


# ── 픽스처 문자열과 모델 헬퍼 ──


def _plugin_json(name: str, version: str | None = None) -> str:
    version_line = "" if version is None else f', "version": "{version}"'
    return f'{{\n  "name": "{name}"{version_line}\n}}\n'


def _package_json(name: str, version: str) -> str:
    return f'{{\n  "name": "{name}",\n  "version": "{version}"\n}}\n'


def _pyproject(name: str, version: str) -> str:
    return f'[project]\nname = "{name}"\nversion = "{version}"\n'


def _cargo(name: str, version: str) -> str:
    return f'[package]\nname = "{name}"\nversion = "{version}"\n'


def _unit(unit_id: str, *, file: str = PLUGIN_JSON, mirrors: list[FileKey] | None = None) -> Unit:
    """existing 단위. path는 id와 같습니다."""
    return Unit(
        id=unit_id,
        path=unit_id,
        version=VersionSpec(file=file, mirrors=mirrors or []),
    )


def _spec(*units: Unit) -> Spec:
    return Spec(project=Project(name="repo"), conventions=Conventions(), units=list(units))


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


def _merge(make_repo: MakeRepo, files: Files, mirrors: list[FileKey]) -> ScanResult:
    """단위 x(path x, plugin.json)가 저작 미러 mirrors를 가진 명세로 병합합니다."""
    return merge_scan(_spec(_unit("x", mirrors=mirrors)), _repo_with(make_repo, files).path, None)


# ── 단언 헬퍼 ──


def _mirror_keys(spec: Spec, unit_id: str) -> list[FileKey]:
    return next(unit for unit in spec.units if unit.id == unit_id).version.mirrors


def _by_file(values: tuple[MirrorValue, ...]) -> list[MirrorValue]:
    """순서를 계약이 정하지 않았으므로 file·key로 정렬해 비교합니다."""
    return sorted(values, key=lambda value: (value.file, value.key))


def _asked(result: ScanResult) -> list[tuple[str, str | None]]:
    return [(question.code, question.unit) for question in result.questions]


def _unit_check(spec: Spec, name: str) -> CheckResult:
    return next(check for check in one_commit_one_unit(spec) if check.name == name)


# ── A28 infer_spec: 중첩 매니페스트를 미러로 발견 ──

SAME_VERSION_FILES: Files = {
    "A/.claude-plugin/plugin.json": _plugin_json("a", "0.1.0"),
    "A/sub/pyproject.toml": _pyproject("sub", "0.1.0"),
}


def test_infer_spec_merges_nested_manifest_with_same_version_into_outer_unit_mirror(
    make_repo: MakeRepo,
) -> None:
    # A28 인수 조건: A/.claude-plugin/plugin.json(0.1.0)과 A/sub/pyproject.toml(0.1.0)
    # → 단위 1개, A.version.mirrors == [FileKey("sub/pyproject.toml", "project.version")].
    spec, questions = _infer(make_repo, SAME_VERSION_FILES)
    assert questions == []
    assert [(unit.id, unit.path) for unit in spec.units] == [("a", "A")]
    assert (spec.units[0].version.file, spec.units[0].version.key) == (PLUGIN_JSON, "version")
    assert _mirror_keys(spec, "a") == [NESTED_PYPROJECT]
    # 중첩 단위가 하나로 합쳐졌으므로 경로 포함 경고가 나지 않습니다.
    assert _unit_check(spec, "one-commit-one-unit").result == "pass"


def test_infer_spec_keeps_nested_manifest_with_different_version_as_separate_unit(
    make_repo: MakeRepo,
) -> None:
    # A28 인수 조건: 버전이 다르면(0.1.0, 0.2.0) 단위 2개와 one-commit-one-unit warn.
    files: Files = {**SAME_VERSION_FILES, "A/sub/pyproject.toml": _pyproject("sub", "0.2.0")}
    spec, questions = _infer(make_repo, files)
    assert questions == []
    assert [(unit.path, unit.version.mirrors) for unit in spec.units] == [
        ("A", []),
        ("A/sub", []),
    ]
    assert _unit_check(spec, "one-commit-one-unit").result == "warn"


@pytest.mark.parametrize("nested_version", ["0.1.0", "0.2.0"], ids=["same", "different"])
def test_infer_spec_keeps_nested_plugin_json_as_separate_unit_whatever_the_version(
    make_repo: MakeRepo, nested_version: str
) -> None:
    # A28 인수 조건: 중첩 매니페스트가 plugin.json이면 항상 단위 2개 (I7 유지).
    files: Files = {
        "A/.claude-plugin/plugin.json": _plugin_json("a", "0.1.0"),
        "A/sub/.claude-plugin/plugin.json": _plugin_json("sub", nested_version),
    }
    spec, _ = _infer(make_repo, files)
    assert [(unit.path, unit.version.mirrors) for unit in spec.units] == [
        ("A", []),
        ("A/sub", []),
    ]
    assert _unit_check(spec, "one-commit-one-unit").result == "warn"


def test_infer_spec_decides_by_the_nested_candidate_source_kind(make_repo: MakeRepo) -> None:
    # A28 ①: "B의 정본이 plugin.json이 아니고"입니다. 중첩 후보에 plugin.json이 있어도 버전
    # 키가 없으면 정본은 pyproject.toml이므로(C8) 미러가 됩니다.
    files: Files = {
        "A/.claude-plugin/plugin.json": _plugin_json("a", "0.1.0"),
        "A/sub/.claude-plugin/plugin.json": _plugin_json("sub"),
        "A/sub/pyproject.toml": _pyproject("sub", "0.1.0"),
    }
    spec, questions = _infer(make_repo, files)
    assert questions == []
    assert [(unit.path, unit.version.mirrors) for unit in spec.units] == [("A", [NESTED_PYPROJECT])]


def test_infer_spec_merges_nested_candidate_under_a_unit_whose_source_is_not_plugin_json(
    make_repo: MakeRepo,
) -> None:
    # A28은 겉 단위의 정본 종류를 가리지 않습니다. B의 정본만 plugin.json이 아니면 됩니다.
    files: Files = {
        "A/package.json": _package_json("a", "0.1.0"),
        "A/sub/Cargo.toml": _cargo("sub", "0.1.0"),
    }
    spec, questions = _infer(make_repo, files)
    assert questions == []
    assert [(unit.path, unit.version.mirrors) for unit in spec.units] == [
        ("A", [FileKey(file="sub/Cargo.toml", key="package.version")])
    ]


def test_infer_spec_attaches_nested_manifest_to_the_nearest_ancestor_unit(
    make_repo: MakeRepo,
) -> None:
    # A28: 가장 가까운 상위 후보 하나에만 붙습니다. A/sub이 단위로 남았으므로(plugin.json)
    # A/sub/deep은 A가 아니라 A/sub의 미러입니다. A에 붙었다면 file이 "sub/deep/..."입니다.
    files: Files = {
        "A/.claude-plugin/plugin.json": _plugin_json("a", "0.1.0"),
        "A/sub/.claude-plugin/plugin.json": _plugin_json("sub", "0.1.0"),
        "A/sub/deep/package.json": _package_json("deep", "0.1.0"),
    }
    spec, questions = _infer(make_repo, files)
    assert questions == []
    assert [(unit.path, unit.version.mirrors) for unit in spec.units] == [
        ("A", []),
        ("A/sub", [FileKey(file="deep/package.json", key="version")]),
    ]


def test_infer_spec_root_unit_takes_every_nested_candidate_as_its_mirror(
    make_repo: MakeRepo,
) -> None:
    # 루트 "." 후보가 A이면 루트 아래의 모든 후보에서 가장 가까운 상위는 루트입니다.
    files: Files = {
        ".claude-plugin/plugin.json": _plugin_json("root", "0.1.0"),
        "a/package.json": _package_json("a", "0.1.0"),
        "b/c/pyproject.toml": _pyproject("c", "0.1.0"),
    }
    spec, questions = _infer(make_repo, files)
    assert questions == []
    assert [unit.path for unit in spec.units] == ["."]
    assert [(m.file, m.key) for m in spec.units[0].version.mirrors] == [
        ("a/package.json", "version"),
        ("b/c/pyproject.toml", "project.version"),
    ]
    assert _unit_check(spec, "one-commit-one-unit").result == "pass"


def test_infer_spec_does_not_merge_when_the_outer_path_has_no_readable_version(
    make_repo: MakeRepo,
) -> None:
    # A28 ②: A도 읽을 수 없으면(버전 키 없음) 합치지 않습니다. A는 단위가 아니고(C8
    # version-key-missing) 중첩 후보는 단위로 남습니다.
    files: Files = {
        "A/.claude-plugin/plugin.json": _plugin_json("a"),
        "A/sub/pyproject.toml": _pyproject("sub", "0.1.0"),
    }
    spec, questions = _infer(make_repo, files)
    assert [(unit.path, unit.version.mirrors) for unit in spec.units] == [("A/sub", [])]
    assert [question.code for question in questions] == ["version-key-missing"]


def test_infer_spec_keeps_units_with_equal_versions_separate_when_not_nested(
    make_repo: MakeRepo,
) -> None:
    # A28은 path 포함에서만 셉니다. 버전이 같아도 서로 포함하지 않으면 합치지 않습니다.
    # "lib"과 "lib-util"은 문자열 접두사일 뿐 경로 중첩이 아닙니다.
    files: Files = {
        "lib/package.json": _package_json("lib", "1.0.0"),
        "lib-util/package.json": _package_json("lib-util", "1.0.0"),
        "other/package.json": _package_json("other", "1.0.0"),
    }
    spec, questions = _infer(make_repo, files)
    assert questions == []
    assert [(unit.path, unit.version.mirrors) for unit in spec.units] == [
        ("lib", []),
        ("lib-util", []),
        ("other", []),
    ]


def test_merge_scan_keeps_same_path_mirror_behaviour_for_a_nested_unit_that_stays(
    make_repo: MakeRepo,
) -> None:
    # A28 인수 조건: 같은 path 비정본 미러는 기존 동작 그대로. 중첩 후보가 버전이 달라
    # 단위로 남으면 그 path의 다른 매니페스트는 여전히 같은 path 미러입니다.
    files: Files = {
        "A/.claude-plugin/plugin.json": _plugin_json("a", "0.1.0"),
        "A/sub/package.json": _package_json("sub", "0.2.0"),
        "A/sub/pyproject.toml": _pyproject("sub", "0.2.0"),
    }
    repo = _repo_with(make_repo, files)
    inferred, _ = _infer_in(repo)
    result = merge_scan(inferred, repo.path, None)
    assert _mirror_keys(result.spec, "a") == []
    assert _mirror_keys(result.spec, "sub") == [
        FileKey(file="pyproject.toml", key="project.version")
    ]
    assert result.facts["sub"].mirror_values == (
        MirrorValue("pyproject.toml", "project.version", "0.2.0"),
    )


# ── A29 to_toml: 중첩 미러를 출력하고 왕복합니다 ──


def test_to_toml_of_inferred_spec_outputs_nested_mirror_and_round_trips(
    make_repo: MakeRepo,
) -> None:
    # A29 인수 조건: to_toml이 중첩 미러를 출력하고 parse_spec으로 다시 읽으면
    # validate_spec 오류가 0건입니다(중첩 미러의 file은 unsafe-path를 지나칩니다).
    spec, _ = _infer(make_repo, SAME_VERSION_FILES)
    reparsed = parse_spec(to_toml(spec))
    assert reparsed == spec
    assert _mirror_keys(reparsed, "a") == [NESTED_PYPROJECT]
    errors = [issue for issue in validate_spec(reparsed) if issue.severity == "error"]
    assert errors == []


def test_to_toml_of_inferred_spec_omits_same_path_mirror_and_keeps_nested_mirror(
    make_repo: MakeRepo,
) -> None:
    # A29: 같은 path 미러는 scan 소유라 출력하지 않고, 중첩 미러만 mirrors로 출력합니다.
    files: Files = {
        "x/.claude-plugin/plugin.json": _plugin_json("x", "0.2.2"),
        "x/package.json": _package_json("x", "0.2.2"),
        "x/sub/pyproject.toml": _pyproject("sub", "0.2.2"),
    }
    spec, _ = _infer(make_repo, files)
    assert _mirror_keys(spec, "x") == [NESTED_PYPROJECT]
    assert _mirror_keys(parse_spec(to_toml(spec)), "x") == [NESTED_PYPROJECT]


# ── A29 merge_scan: 저작된 중첩 미러는 버려지지 않습니다 ──

SOURCE_ONLY: Files = {"x/.claude-plugin/plugin.json": _plugin_json("x", "0.2.2")}


def test_merge_scan_keeps_authored_nested_mirror_and_reads_its_value(make_repo: MakeRepo) -> None:
    # A29 인수 조건: merge_scan이 저작된 중첩 미러를 버리지 않고 현재 값을 mirror_values에 담습니다.
    files: Files = {**SOURCE_ONLY, "x/sub/pyproject.toml": _pyproject("sub", "0.2.2")}
    result = _merge(make_repo, files, [NESTED_PYPROJECT])
    assert _mirror_keys(result.spec, "x") == [NESTED_PYPROJECT]
    assert result.facts["x"].mirror_values == (
        MirrorValue("sub/pyproject.toml", "project.version", "0.2.2"),
    )
    assert result.questions == []


@pytest.mark.parametrize("nested_first", [False, True], ids=["same-path-first", "nested-first"])
def test_merge_scan_drops_authored_same_path_mirror_but_keeps_nested_mirror(
    make_repo: MakeRepo, nested_first: bool
) -> None:
    # A29 인수 조건: 같은 path 미러를 저작해도 버려지고 다시 계산되는 규칙은 그대로입니다.
    # 저작 같은 path 미러(Cargo.toml, 디스크에 없음)는 사라지고 디스크의 package.json이
    # 대신 들어옵니다. 저작 중첩 미러는 그대로 남습니다.
    stale = FileKey(file="Cargo.toml", key="package.version")
    authored = [NESTED_PYPROJECT, stale] if nested_first else [stale, NESTED_PYPROJECT]
    files: Files = {
        **SOURCE_ONLY,
        "x/package.json": _package_json("x", "0.2.2"),
        "x/sub/pyproject.toml": _pyproject("sub", "0.2.2"),
    }
    result = _merge(make_repo, files, authored)
    assert sorted((m.file, m.key) for m in _mirror_keys(result.spec, "x")) == [
        ("package.json", "version"),
        ("sub/pyproject.toml", "project.version"),
    ]
    assert _by_file(result.facts["x"].mirror_values) == [
        MirrorValue("package.json", "version", "0.2.2"),
        MirrorValue("sub/pyproject.toml", "project.version", "0.2.2"),
    ]


@pytest.mark.parametrize(
    ("mirror_version", "expected"),
    [("0.2.3", "block"), ("0.2.2", "pass")],
    ids=["differs", "equal"],
)
def test_merge_scan_nested_mirror_value_feeds_single_source(
    make_repo: MakeRepo, mirror_version: str, expected: Result
) -> None:
    # A29: 값 비교와 single-source 검사는 같은 path 미러와 똑같이 합니다(C11: 다르면 block,
    # detail "<file>=<v>"). 값이 mirror_values에 실로 담겼는지도 봅니다.
    files: Files = {**SOURCE_ONLY, "x/sub/pyproject.toml": _pyproject("sub", mirror_version)}
    result = _merge(make_repo, files, [NESTED_PYPROJECT])
    assert result.facts["x"].mirror_values == (
        MirrorValue("sub/pyproject.toml", "project.version", mirror_version),
    )
    checks = single_source(result.spec, result.facts)
    if expected == "block":
        assert [(c.name, c.result, c.target) for c in checks] == [("single-source", "block", "x")]
        assert "sub/pyproject.toml=0.2.3" in checks[0].detail
        assert "0.2.2" in checks[0].detail
    else:
        assert [(c.name, c.result) for c in checks] == [("single-source", "pass")]


def test_merge_scan_unreadable_nested_mirror_does_not_hide_readable_mirrors(
    make_repo: MakeRepo,
) -> None:
    # 읽을 수 없는 중첩 미러 하나가 다른 미러의 값을 가리지 않습니다.
    broken = FileKey(file="other/Cargo.toml", key="package.version")
    files: Files = {
        **SOURCE_ONLY,
        "x/package.json": _package_json("x", "0.2.2"),
        "x/sub/pyproject.toml": _pyproject("sub", "0.2.2"),
        "x/other/Cargo.toml": "[package\n",
    }
    result = _merge(make_repo, files, [NESTED_PYPROJECT, broken])
    assert _asked(result) == [("manifest-unreadable", "x")]
    assert _by_file(result.facts["x"].mirror_values) == [
        MirrorValue("package.json", "version", "0.2.2"),
        MirrorValue("sub/pyproject.toml", "project.version", "0.2.2"),
    ]


@pytest.mark.parametrize(
    ("mirror", "content"),
    [
        pytest.param(NESTED_PYPROJECT, None, id="missing-file"),
        pytest.param(NESTED_PYPROJECT, "[project\n", id="broken-toml"),
        pytest.param(FileKey(file="sub/package.json", key="version"), "{", id="broken-json"),
    ],
)
def test_merge_scan_unreadable_nested_mirror_is_manifest_unreadable(
    make_repo: MakeRepo, mirror: FileKey, content: str | None
) -> None:
    # A29 인수 조건: 중첩 미러 파일이 없거나 파싱 실패이면 manifest-unreadable 질문(A16 방식).
    files: dict[str, str] = dict(SOURCE_ONLY)
    if content is not None:
        files[f"x/{mirror.file}"] = content
    result = _merge(make_repo, files, [mirror])
    assert _asked(result) == [("manifest-unreadable", "x")]
    assert result.facts["x"].current == "0.2.2"
    assert result.facts["x"].mirror_values == ()


def test_single_source_treats_nested_mirror_value_like_a_same_path_mirror() -> None:
    # A29: 중첩 미러도 같은 path 미러와 똑같이 봅니다. file에 "/"가 들어가도 detail은 "<file>=<v>".
    spec = _spec(_unit("x", mirrors=[NESTED_PYPROJECT]))
    facts = {
        "x": UnitFacts(
            current="0.2.2",
            mirror_values=(MirrorValue("sub/pyproject.toml", "project.version", "0.2.3"),),
            package_name=None,
        )
    }
    results = single_source(spec, facts)
    assert [(r.name, r.result, r.target) for r in results] == [("single-source", "block", "x")]
    assert "sub/pyproject.toml=0.2.3" in results[0].detail


# ── 보안: 중첩 미러의 file도 unsafe-path 검사를 받습니다 ──


@pytest.mark.parametrize(
    "mirror_file",
    ["../other/package.json", "/abs/package.json", "sub/../../package.json"],
    ids=["parent", "absolute", "parent-component"],
)
def test_validate_spec_rejects_unsafe_nested_mirror_file(mirror_file: str) -> None:
    # 설계서 A28·A29 보안: 중첩 미러의 file은 unsafe-path 검사(..·절대 경로 금지)를
    # 통과해야 합니다. C5의 unsafe-path 규칙이 mirrors에도 적용되는지 봅니다.
    unsafe = FileKey(file=mirror_file, key="version")
    issues = [
        issue
        for issue in validate_spec(_spec(_unit("x", mirrors=[unsafe])))
        if issue.code == "unsafe-path"
    ]
    assert issues != []


# ── 통합: 이 저장소에서 겪은 시험의 재현 (scan → plan --spec) ──


def _run(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    """`[sys.executable, SCRIPT, *args]`를 cwd에서 돌립니다."""
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=cwd,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=_TIMEOUT_SECONDS,
    )


def _scan(repo: Repo, tmp_path: Path) -> str:
    """CLI `scan`의 stdout(명세 TOML)."""
    result = _run("scan", "--repo", str(repo.path), cwd=tmp_path)
    assert result.returncode == 0, f"scan 종료 {result.returncode}: {result.stderr}"
    return result.stdout


def _plan_with_scan_output(repo: Repo, tmp_path: Path, scanned: str) -> Plan:
    """scan 출력을 저장소 밖 파일에 써서 `plan --spec`에 넘기고 plan.json을 돌려줍니다."""
    spec_file = tmp_path / "release-flow.toml"
    spec_file.write_text(scanned, encoding="utf-8")
    result = _run("plan", "--repo", str(repo.path), "--spec", str(spec_file), cwd=tmp_path)
    assert result.returncode != 2, f"plan 종료 2: {result.stderr}"
    assert result.stdout, f"plan.json이 없습니다. stderr: {result.stderr[-300:]!r}"
    return load_plan(result.stdout)


def _plugin_with_nested_package(make_repo: MakeRepo, package_version: str) -> Repo:
    """X 플러그인과 그 안의 X/skills/x 패키지가 있는, 커밋된 저장소."""
    repo = make_repo()
    repo.write("X/.claude-plugin/plugin.json", _plugin_json("X", "0.1.0"))
    repo.write("X/skills/x/pyproject.toml", _pyproject("x-skill", package_version))
    repo.commit("c1")
    return repo


def test_scan_emits_one_unit_with_nested_mirror_and_plan_has_no_nested_path_warning(
    make_repo: MakeRepo, tmp_path: Path
) -> None:
    # 실사용 시험 재현: X/.claude-plugin/plugin.json(0.1.0)과 X/skills/x/pyproject.toml(0.1.0)이
    # 있으면 scan이 단위 1개와 중첩 미러를 내고, 그 출력으로 돌린 plan에 one-commit-one-unit
    # 경고가 없습니다.
    repo = _plugin_with_nested_package(make_repo, package_version="0.1.0")
    scanned = _scan(repo, tmp_path)
    assert [(unit.path, unit.version.mirrors) for unit in parse_spec(scanned).units] == [
        ("X", [FileKey(file="skills/x/pyproject.toml", key="project.version")])
    ]
    plan = _plan_with_scan_output(repo, tmp_path, scanned)
    one_unit = next(check for check in plan.checks if check.name == "one-commit-one-unit")
    assert one_unit.result == "pass", one_unit
    assert repo.status_porcelain() == ""


def test_scan_emits_two_units_and_plan_warns_when_the_nested_version_differs(
    make_repo: MakeRepo, tmp_path: Path
) -> None:
    # 대조: 중첩 매니페스트의 버전이 정본과 다르면 두 단위로 두고 경고가 그대로 납니다(I7 유지).
    repo = _plugin_with_nested_package(make_repo, package_version="0.2.0")
    scanned = _scan(repo, tmp_path)
    assert [(unit.path, unit.version.mirrors) for unit in parse_spec(scanned).units] == [
        ("X", []),
        ("X/skills/x", []),
    ]
    plan = _plan_with_scan_output(repo, tmp_path, scanned)
    two_units = next(check for check in plan.checks if check.name == "one-commit-one-unit")
    assert two_units.result == "warn", two_units
