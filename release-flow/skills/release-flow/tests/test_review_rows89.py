"""행 8·9 리뷰 지적 3건의 재현(회귀) 테스트 (bugfix).

계약은 설계서 「실사용 시험 반영 설계」 A29~A32와 이들이 속한 C8·C11·C14, 그리고 리뷰 지적의
기대 동작입니다. 수정 전 코드에서 아래 세 결함 때문에 실패(RED)해야 하고, 각 절의 대조는
지금 코드에서 통과해야 합니다. 기대값은 계약에서 손으로 도출한 리터럴이고, 계약이 정하지 않은
문구(질문의 message, 소비자 범위 검사의 detail, 신규 행의 할 일)는 단언하지 않습니다.

1. [보안 MEDIUM] `rf.scan`의 파일 읽기가 심볼릭 링크를 따라 저장소 밖 파일을 읽습니다.
   해석한 실제 경로(realpath)가 저장소 루트 밖이면 읽지 않고 None으로 취급해야 합니다 (A29·C8).
   (a) 저장소 밖 JSON을 가리키는 저작 중첩 미러 → `mirror_values`에 값이 담기지 않고
       `manifest-unreadable`. (b) 저장소 밖을 가리키는 정본 매니페스트 → current None과
       `manifest-unreadable`. (c) 저장소 안을 가리키는 링크는 지금처럼 읽힙니다(대조).
   같은 `_read_text`를 거치는 다른 읽기 경로(같은 path 미러·선언된 의존, 발견, implicit
   규칙이 읽는 파일)도 함께 봅니다.
2. [코드 LOW] 현재 버전을 읽지 못한 신규 단위(A30·A31)를 제공자로 쓰는 소비자의
   `consumer-range` detail이 "제공자 수준 미정"입니다. 신규 단위는 수준을 정할 일이 없어
   pending이 아니며, 제공자의 현재 버전을 읽을 수 없다는 사실을 warn 또는 unverified로
   알려야 합니다 (A32·C11).
3. [코드 LOW] `rf.render`가 baseline에 없던 기존 단위의 신규 행(kind="신규", level.why가
   `ABSENT_FROM_BASELINE`)에 planned 단위의 할 일("신규(생성은 2차)·초기 버전")을 씁니다.
   그 행의 할 일에는 "생성은 2차"가 없고 현재 버전이 들어 있어야 합니다 (A31·C14).

합성 저장소는 `tmp_path/repo`에, 저장소 밖 파일은 `tmp_path/repo-outside`에 둡니다. 밖
디렉터리 이름을 저장소 이름으로 시작하게 한 것은 경로를 문자열 접두사로 비교하는 수정이 밖
파일을 저장소 안으로 잘못 보는지까지 보기 위함입니다. 2·3의 git은 가짜(`Git` Protocol 구현)을
주입하고, 신규 단위와 읽지 못한 매니페스트가 실제 git에서도 함께 나는지 한 번은 임시
저장소(tests/gitrepo.py 도우미)로 봅니다. 이 파일이 `gitrepo`를 import하지 않는 이유는
tests/test_gitq.py 머리말과 같습니다(mypy가 `tests/`를 모듈 경로로 찾지 못함).
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Literal, Protocol

import pytest
from rf.gitq import Git, open_git
from rf.impact import ABSENT_FROM_BASELINE
from rf.plan import Plan, build_plan, dump_plan, exit_code, load_plan
from rf.render import render
from rf.report import CheckResult, OpenQuestion
from rf.scan import MirrorValue, infer_spec, merge_scan, to_toml
from rf.spec import FileKey, ImplicitRule, Project, Spec, Unit, VersionSpec

pytest_plugins = ["gitrepo"]

PLUGIN_JSON = ".claude-plugin/plugin.json"
PACKAGE_JSON = "package.json"
PYPROJECT_TOML = "pyproject.toml"
SOURCE_VERSION = "0.2.2"  # 저장소 안 정본 매니페스트의 버전
OUTSIDE_VERSION = "9.9.9"  # 저장소 밖 파일에만 있는 값. 어느 결과에도 나오면 안 됩니다.
# 저장소 "repo"의 밖입니다. 이름이 "repo"로 시작하는 형제 디렉터리입니다.
OUTSIDE_DIR = "repo-outside"
NESTED_LINK = FileKey(file="sub/link.json", key="version")
BASE = "1" * 40  # 작업 시작 커밋. baseline에 없던 단위는 이 커밋을 baseline으로 둡니다.
HEAD_SHA = "b" * 40
_WS_MANIFEST = "ws/.claude-plugin/plugin.json"
_FRESH_MANIFEST = "fresh/.claude-plugin/plugin.json"
_FRESH_RANGE = ">=0.1.0 <0.2"

OutsideStyle = Literal["file-link", "two-hop", "dir-link"]
"""저장소 안 경로가 저장소 밖 파일로 풀리는 방식."""


class Repo(Protocol):
    """gitrepo.GitRepo 중 이 파일이 쓰는 멤버만."""

    path: Path

    def write(self, rel: str, content: str) -> Path: ...

    def commit(self, message: str = "commit") -> str: ...

    def head(self) -> str: ...


MakeRepo = Callable[..., Repo]
"""`make_repo("name")` → 격리된 빈 저장소."""


@pytest.fixture(autouse=True)
def _isolated_git(git_env: Mapping[str, str]) -> None:
    """`SubprocessGit`가 gitrepo의 격리 환경(HOME, 전역 git 설정 무시)을 상속하게 합니다."""


# ── 가짜 Git과 입력 만들기 ──


def _under(file: str, path: str) -> bool:
    """저장소 기준 file이 단위 path 아래인지. 루트(".")는 모두 아래입니다."""
    return path == "." or file.startswith(path.rstrip("/") + "/")


class FakeGit:
    """계약 C7의 Git을 흉내 냅니다. 저장소 없이 메모리로 답합니다.

    tracked은 rev → 그 rev에 추적되는 저장소 기준 경로(A30의 has_path), changed는 base rev →
    그 rev 뒤에 바뀐 저장소 기준 경로, blobs는 (rev, 저장소 기준 파일 경로) → 그 rev의 파일
    내용입니다. 적지 않은 rev·파일은 없는 것입니다.
    """

    def __init__(
        self,
        *,
        tracked: Mapping[str, Sequence[str]] | None = None,
        changed: Mapping[str, Sequence[str]] | None = None,
        blobs: Mapping[tuple[str, str], str] | None = None,
    ) -> None:
        self._tracked = {rev: sorted(files) for rev, files in (tracked or {}).items()}
        self._changed = {base: sorted(files) for base, files in (changed or {}).items()}
        self._blobs = dict(blobs or {})

    def head(self) -> str:
        return HEAD_SHA

    def tags(self) -> list[str]:
        return []

    def rev_exists(self, rev: str) -> bool:
        return rev in {"HEAD", *self._tracked, *self._changed}

    def changed_files(self, base: str, path: str) -> list[str]:
        return [file for file in self._changed.get(base, []) if _under(file, path)]

    def show(self, rev: str, file: str) -> str | None:
        return self._blobs.get((rev, file))

    def has_path(self, rev: str, path: str) -> bool:
        # A30: 루트 "."는 항상 True. 그 밖은 그 rev의 추적 파일 가운데 path 아래가 있는지입니다.
        return path == "." or any(_under(file, path) for file in self._tracked.get(rev, []))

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


def _versioned_json(name: str, version: str) -> str:
    """name·version만 든 JSON(plugin.json·package.json 같은 꼴)."""
    return json.dumps({"name": name, "version": version}, indent=2) + "\n"


def _pyproject(name: str, version: str) -> str:
    return f'[project]\nname = "{name}"\nversion = "{version}"\n'


def _write(path: Path, content: str) -> Path:
    """부모 디렉터리를 만들고 UTF-8 파일을 씁니다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _link(link: Path, target: Path) -> Path:
    """link에 target을 가리키는 심볼릭 링크를 만듭니다. 상대 target은 link가 있는 디렉터리 기준입니다."""
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(target)
    return link


def _inside_repo(path: Path, repo: Path) -> bool:
    """path의 실제 경로(realpath)가 저장소 루트 안인지."""
    return path.resolve().is_relative_to(repo.resolve())


def _unit(
    unit_id: str,
    *,
    file: str = PLUGIN_JSON,
    mirrors: Sequence[FileKey] = (),
    baseline: str | None = None,
) -> Unit:
    """existing 단위. path는 id와 같고 버전 파일은 주어 것만 있습니다."""
    return Unit(
        id=unit_id,
        path=unit_id,
        version=VersionSpec(file=file, mirrors=list(mirrors), baseline=baseline),
    )


def _spec(*units: Unit, rules: Sequence[ImplicitRule] = ()) -> Spec:
    return Spec(project=Project(name="repo"), units=list(units), implicit_rules=list(rules))


def _unit_toml(
    unit_id: str,
    *,
    status: str | None = None,
    baseline: str | None = None,
    depends_on: Sequence[tuple[str, str]] = (),
) -> str:
    """`[[units]]` 표 조각. 버전 파일은 plugin.json이고 의존은 범위 있는 implicit 항목입니다."""
    lines = ["\n[[units]]", f'id = "{unit_id}"', f'path = "{unit_id}"']
    if status is not None:
        lines.append(f'status = "{status}"')
    lines += ["  [units.version]", f'  file = "{PLUGIN_JSON}"']
    if baseline is not None:
        lines.append(f'  baseline = "{baseline}"')
    for provider, range_text in depends_on:
        lines.append(
            f'  [[units.depends_on]]\n  unit = "{provider}"\n  range = "{range_text}"'
            '\n  via = "implicit"'
        )
    return "\n".join(lines)


def _spec_toml(*units: str) -> str:
    """project.name이 "repo"인 명세 TOML."""
    return 'schema = 1\n\n[project]\nname = "repo"\n' + "\n".join(units)


def _repo_with_unit_x(tmp_path: Path) -> Path:
    """단위 x 하나(plugin.json, SOURCE_VERSION)가 있는 저장소 `tmp_path/repo`."""
    repo = tmp_path / "repo"
    _write(repo / "x" / PLUGIN_JSON, _versioned_json("x", SOURCE_VERSION))
    return repo


def _repo(root: Path, manifests: Mapping[str, str]) -> Path:
    """root 아래에 매니페스트 파일만 쓴 저장소."""
    for rel, text in manifests.items():
        _write(root / rel, text)
    return root


# ── 단언 헬퍼 ──


def _asked(questions: Iterable[OpenQuestion]) -> list[tuple[str, str | None]]:
    """질문의 (code, unit). 테스트는 code와 unit으로 대조합니다(C3)."""
    return [(question.code, question.unit) for question in questions]


def _unit_of(spec: Spec, unit_id: str) -> Unit:
    return next(unit for unit in spec.units if unit.id == unit_id)


def _consumer_range_of(plan: Plan) -> CheckResult:
    """의존 항목 하나뿐인 계획의 consumer-range 결과."""
    checks = [check for check in plan.checks if check.name == "consumer-range"]
    assert len(checks) == 1, checks
    return checks[0]


# ── 1(a). 저장소 밖으로 풀리는 저작 중첩 미러 ──


def _nested_mirror_leaving_repo(repo: Path, outside: Path, style: OutsideStyle) -> Path:
    """단위 x의 중첩 미러 경로 `x/sub/link.json`이 저장소 밖 파일로 풀리게 만들고 그 경로를 돌려줍니다.

    실제 경로가 밖이 되는 지점이 style마다 다릅니다. "file-link"는 link.json 자체가 밖 파일의
    링크, "two-hop"은 link.json → 저장소 안 링크(x/inner/step.json) → 밖 파일, "dir-link"는
    link.json이 일반 파일이고 그 부모 x/sub이 밖 디렉터리의 링크입니다. 어느 경우든
    x/sub/link.json의 realpath는 repo 밖입니다.
    """
    unit = repo / "x"
    entry = unit / "sub" / "link.json"
    if style == "dir-link":
        _write(outside / "pkg" / "link.json", _versioned_json("sub", OUTSIDE_VERSION))
        _link(unit / "sub", outside / "pkg")
        return entry
    target = _write(outside / "package.json", _versioned_json("sub", OUTSIDE_VERSION))
    if style == "file-link":
        return _link(entry, target)
    hop = _link(unit / "inner" / "step.json", target)
    return _link(entry, Path(os.path.relpath(hop, entry.parent)))


@pytest.mark.parametrize("style", ["file-link", "two-hop", "dir-link"])
def test_merge_scan_does_not_read_a_nested_mirror_that_resolves_outside_the_repository(
    tmp_path: Path, style: OutsideStyle
) -> None:
    # 1(a): mirrors.file="sub/link.json"이 저장소 밖 JSON을 가리키면 그 값을 mirror_values에
    # 담지 않고 manifest-unreadable 질문을 냅니다. 정본은 그대로 읽습니다.
    repo = _repo_with_unit_x(tmp_path)
    entry = _nested_mirror_leaving_repo(repo, tmp_path / OUTSIDE_DIR, style)
    assert not _inside_repo(entry, repo)  # 장면: 이 경로의 실제 경로는 저장소 밖입니다.

    result = merge_scan(_spec(_unit("x", mirrors=[NESTED_LINK])), repo, None)

    assert result.facts["x"].mirror_values == ()
    assert _asked(result.questions) == [("manifest-unreadable", "x")]
    assert result.facts["x"].current == SOURCE_VERSION


# ── 1(b). 저장소 밖으로 풀리는 정본 매니페스트 ──

_OUTSIDE_SOURCES = [
    pytest.param(PLUGIN_JSON, _versioned_json("x", OUTSIDE_VERSION), id="plugin-json"),
    pytest.param(PACKAGE_JSON, _versioned_json("x", OUTSIDE_VERSION), id="package-json"),
    pytest.param(PYPROJECT_TOML, _pyproject("x", OUTSIDE_VERSION), id="pyproject"),
]


@pytest.mark.parametrize(("file", "content"), _OUTSIDE_SOURCES)
def test_merge_scan_does_not_read_a_primary_manifest_that_resolves_outside_the_repository(
    tmp_path: Path, file: str, content: str
) -> None:
    # 1(b): 정본 매니페스트가 저장소 밖을 가리키는 링크이면 current=None과 manifest-unreadable입니다.
    repo = tmp_path / "repo"
    target = _write(tmp_path / OUTSIDE_DIR / f"outside-{Path(file).name}", content)
    entry = _link(repo / "x" / file, target)
    assert not _inside_repo(entry, repo)  # 장면: 이 경로의 실제 경로는 저장소 밖입니다.

    result = merge_scan(_spec(_unit("x", file=file)), repo, None)

    assert result.facts["x"].current is None
    assert result.spec.units[0].version.current is None
    assert _asked(result.questions) == [("manifest-unreadable", "x")]


# ── 1(c) 대조. 저장소 안으로 풀리는 링크는 지금처럼 읽힙니다 ──


def test_merge_scan_reads_a_nested_mirror_symlink_that_resolves_inside_the_repository(
    tmp_path: Path,
) -> None:
    # 1(c): 저장소 안을 가리키는 링크는 읽힙니다. 미러 값이 담기고 질문이 없습니다.
    repo = _repo_with_unit_x(tmp_path)
    real = _write(repo / "x" / "real" / "package.json", _versioned_json("sub", SOURCE_VERSION))
    entry = _link(repo / "x" / "sub" / "link.json", Path(os.path.relpath(real, repo / "x" / "sub")))
    assert _inside_repo(entry, repo)  # 장면: 상대 링크(../real/package.json)는 저장소 안입니다.

    result = merge_scan(_spec(_unit("x", mirrors=[NESTED_LINK])), repo, None)

    assert result.questions == []
    assert result.facts["x"].mirror_values == (
        MirrorValue("sub/link.json", "version", SOURCE_VERSION),
    )


def test_merge_scan_reads_a_primary_manifest_symlink_that_resolves_inside_the_repository(
    tmp_path: Path,
) -> None:
    # 1(c): 정본 매니페스트가 저장소 안을 가리키는 링크여도 현재 버전을 읽습니다.
    repo = tmp_path / "repo"
    real = _write(repo / "x" / "real" / "plugin.json", _versioned_json("x", SOURCE_VERSION))
    entry = _link(
        repo / "x" / PLUGIN_JSON, Path(os.path.relpath(real, repo / "x" / ".claude-plugin"))
    )
    assert _inside_repo(entry, repo)

    result = merge_scan(_spec(_unit("x")), repo, None)

    assert result.questions == []
    assert result.facts["x"].current == SOURCE_VERSION


def test_merge_scan_keeps_reading_the_repository_when_it_is_reached_through_a_symlink(
    tmp_path: Path,
) -> None:
    # 1(c) 대조: 저장소 루트가 심볼릭 링크를 거쳐 주어져도(macOS의 /tmp → /private/tmp처럼) 안쪽의
    # 일반 파일과 안쪽 링크는 읽힙니다. 루트를 해석하지 않고 비교하면 안쪽 파일까지 밖으로 보입니다.
    repo = _repo_with_unit_x(tmp_path)
    real = _write(repo / "x" / "real" / "package.json", _versioned_json("sub", SOURCE_VERSION))
    _link(repo / "x" / "sub" / "link.json", Path(os.path.relpath(real, repo / "x" / "sub")))
    linked_root = _link(tmp_path / "repo-link", Path(repo.name))

    result = merge_scan(_spec(_unit("x", mirrors=[NESTED_LINK])), linked_root, None)

    assert result.questions == []
    assert result.facts["x"].current == SOURCE_VERSION
    assert result.facts["x"].mirror_values == (
        MirrorValue("sub/link.json", "version", SOURCE_VERSION),
    )


def test_plan_does_not_carry_a_version_read_outside_the_repository(tmp_path: Path) -> None:
    # 1의 증상: 밖 파일의 버전 값이 single-source 차단의 detail("…=9.9.9")에 실려 계획 출력에
    # 새어 나갑니다. 값을 읽지 않으면 미러 값이 없으니 single-source는 통과하고,
    # manifest-unreadable(unverified)만 남아 판정은 unverified·종료 3입니다(C13 규칙 11).
    repo = _repo_with_unit_x(tmp_path)
    _nested_mirror_leaving_repo(repo, tmp_path / OUTSIDE_DIR, "file-link")
    x_manifest = "x/.claude-plugin/plugin.json"
    git = FakeGit(
        tracked={BASE: [x_manifest]},
        blobs={(BASE, x_manifest): _versioned_json("x", SOURCE_VERSION)},
    )
    spec = _spec(_unit("x", mirrors=[NESTED_LINK], baseline=BASE))

    plan = build_plan(repo, to_toml(spec), "stdin", None, _git(git))

    assert [check for check in plan.checks if OUTSIDE_VERSION in check.detail] == []
    assert OUTSIDE_VERSION not in dump_plan(plan)
    assert _asked(plan.open_questions) == [("manifest-unreadable", "x")]
    assert (plan.verdict, exit_code(plan)) == ("unverified", 3)


# ── 1. 같은 `_read_text`를 거치는 다른 읽기 경로 ──


def test_merge_scan_does_not_read_an_auxiliary_manifest_that_resolves_outside_the_repository(
    tmp_path: Path,
) -> None:
    # 같은 path 미러와 선언된 의존(C8): 정본 plugin.json 옆의 보조 매니페스트가 저장소 밖을
    # 가리키면 그 파일에서 미러 값도 선언된 의존도 가져오지 않습니다. 저장소 안의 보조
    # 매니페스트(pyproject.toml)는 그대로 미러입니다(대조). 질문을 낼지는 계약이 정하지 않아
    # 보지 않습니다.
    repo = tmp_path / "repo"
    _write(repo / "x" / PLUGIN_JSON, _versioned_json("x", SOURCE_VERSION))
    _write(repo / "x" / PYPROJECT_TOML, _pyproject("x", SOURCE_VERSION))
    _write(repo / "y" / PACKAGE_JSON, _versioned_json("y", "1.0.0"))
    outside = json.dumps(
        {"name": "x", "version": OUTSIDE_VERSION, "dependencies": {"y": ">=1.0.0"}}, indent=2
    )
    entry = _link(
        repo / "x" / PACKAGE_JSON, _write(tmp_path / OUTSIDE_DIR / "package.json", outside)
    )
    assert not _inside_repo(entry, repo)

    result = merge_scan(_spec(_unit("x"), _unit("y", file=PACKAGE_JSON)), repo, None)

    assert result.facts["x"].mirror_values == (
        MirrorValue("pyproject.toml", "project.version", SOURCE_VERSION),
    )
    assert _unit_of(result.spec, "x").depends_on == []


def test_infer_spec_does_not_discover_a_unit_from_a_manifest_resolving_outside_the_repository(
    tmp_path: Path,
) -> None:
    # 발견(C8): 밖 매니페스트는 읽지 못한 파일과 같고, 읽지 못한 매니페스트로는 단위를 만들지
    # 않습니다. 저장소 안의 다른 매니페스트는 그대로 단위가 됩니다(대조).
    repo = tmp_path / "repo"
    target = _write(tmp_path / OUTSIDE_DIR / "plugin.json", _versioned_json("a", OUTSIDE_VERSION))
    entry = _link(repo / "a" / PLUGIN_JSON, target)
    assert not _inside_repo(entry, repo)
    _write(repo / "b" / PACKAGE_JSON, _versioned_json("b", "1.0.0"))

    spec, questions = infer_spec(repo)

    assert spec is not None
    assert [(unit.id, unit.path) for unit in spec.units] == [("b", "b")]
    assert all(OUTSIDE_VERSION not in question.message for question in questions)


def test_merge_scan_does_not_apply_implicit_rules_to_a_file_resolving_outside_the_repository(
    tmp_path: Path,
) -> None:
    # implicit 규칙이 읽는 파일(C8): 규칙의 files 글롭에 맞는 파일이 저장소 밖을 가리키는 링크면
    # 읽지 않으므로 그 내용으로 의존을 찾지 않습니다. 저장소 안의 일반 파일에는 그대로
    # 적용됩니다(대조: real.md가 말하는 z).
    repo = tmp_path / "repo"
    for unit_id in ("x", "y", "z"):
        _write(repo / unit_id / PLUGIN_JSON, _versioned_json(unit_id, SOURCE_VERSION))
    guide = _write(tmp_path / OUTSIDE_DIR / "guide.md", "y 제공\n")
    entry = _link(repo / "x" / "docs" / "guide.md", guide)
    assert not _inside_repo(entry, repo)
    _write(repo / "x" / "docs" / "real.md", "z 제공\n")
    rule = ImplicitRule(name="provider", files=["**/*.md"], pattern=r"(?P<unit>[a-z0-9._-]+) 제공")

    result = merge_scan(
        _spec(*(_unit(unit_id) for unit_id in ("x", "y", "z")), rules=[rule]), repo, None
    )

    found = sorted(dependency.unit for dependency in _unit_of(result.spec, "x").depends_on)
    assert found == ["z"]


# ── 2. 현재 버전을 읽지 못한 신규 단위를 제공자로 쓰는 소비자 ──

_UNREADABLE_NEW_PROVIDER = [
    pytest.param('{\n  "name": "fresh", "version": \n}\n', [_FRESH_MANIFEST], id="broken-json"),
    pytest.param('{\n  "name": "fresh"\n}\n', [_FRESH_MANIFEST], id="version-key-missing"),
    pytest.param(
        '{\n  "name": "fresh", "version": "1.2.3.4"\n}\n',
        [_FRESH_MANIFEST],
        id="version-not-pep-440",
    ),
    pytest.param(None, ["fresh/README.md"], id="file-missing"),
]


def _plan_with_new_provider(
    tmp_path: Path, fresh_manifest: str | None, fresh_changed: Sequence[str]
) -> Plan:
    """baseline(BASE) 뒤에 fresh/가 생겼고 그 매니페스트를 읽을 수 없는 저장소의 계획.

    fresh를 소비자 ws(0.6.0, 변경 없음)가 범위 _FRESH_RANGE로 의존합니다.
    """
    git = FakeGit(
        tracked={BASE: [_WS_MANIFEST]},
        changed={BASE: fresh_changed},
        blobs={(BASE, _WS_MANIFEST): _versioned_json("ws", "0.6.0")},
    )
    spec = _spec_toml(
        _unit_toml("fresh", baseline=BASE),
        _unit_toml("ws", baseline=BASE, depends_on=[("fresh", _FRESH_RANGE)]),
    )
    manifests = {_WS_MANIFEST: _versioned_json("ws", "0.6.0")}
    if fresh_manifest is not None:
        manifests[_FRESH_MANIFEST] = fresh_manifest
    return build_plan(_repo(tmp_path / "repo", manifests), spec, "stdin", None, _git(git))


def _assert_unknown_provider_version_is_reported(plan: Plan) -> None:
    """ws→fresh의 소비자 범위 검사가 "제공자 수준 미정"이 아니라 fresh의 현재 버전을 읽을 수
    없다는 사실을 알리는지 봅니다. 문구는 계약이 정하지 않아 결과·대상·들어 있어야 할 낱말만 봅니다.
    """
    # 장면: fresh는 baseline에 없던 신규 행(A31)이고 현재 버전을 읽지 못했습니다(C8).
    assert [(row.id, row.kind) for row in plan.rows] == [("fresh", "신규")]
    assert _asked(plan.open_questions) == [("manifest-unreadable", "fresh")]

    check = _consumer_range_of(plan)
    assert check.target == "ws→fresh"
    assert check.result in ("warn", "unverified"), check
    assert "수준 미정" not in check.detail, check
    assert "fresh" in check.detail, check
    assert "현재 버전" in check.detail, check


@pytest.mark.parametrize(("fresh_manifest", "fresh_changed"), _UNREADABLE_NEW_PROVIDER)
def test_consumer_range_of_a_new_provider_with_unreadable_version_says_so_instead_of_level_pending(
    tmp_path: Path, fresh_manifest: str | None, fresh_changed: Sequence[str]
) -> None:
    # 2: 신규 단위는 수준을 정하지 않으니 pending이 아닙니다. 제공자의 현재 버전을 읽을 수 없다는
    # 사실을 warn 또는 unverified detail로 알려야 합니다(A32·C11).
    plan = _plan_with_new_provider(tmp_path, fresh_manifest, fresh_changed)

    _assert_unknown_provider_version_is_reported(plan)


def test_plan_in_a_real_repository_reports_unreadable_version_of_a_new_provider(
    make_repo: MakeRepo,
) -> None:
    # 2를 실제 git 저장소에서: baseline 커밋 뒤에 깨진 매니페스트와 함께 생긴 단위도 신규 단위이고
    # (A30), 그 제공자의 현재 버전을 읽을 수 없다는 사실이 소비자 범위 검사에 알려져야 합니다.
    repo = make_repo("real")
    repo.write("ws/.claude-plugin/plugin.json", _versioned_json("ws", "0.6.0"))
    repo.commit("c1")
    base = repo.head()
    repo.write(_FRESH_MANIFEST, '{\n  "name": "fresh", "version": \n}\n')
    repo.commit("c2")
    spec = _spec_toml(
        _unit_toml("fresh", baseline=base),
        _unit_toml("ws", baseline=base, depends_on=[("fresh", _FRESH_RANGE)]),
    )

    plan = build_plan(repo.path, spec, "stdin", None, open_git(repo.path))

    _assert_unknown_provider_version_is_reported(plan)


def test_consumer_range_keeps_level_pending_for_a_provider_whose_level_is_really_undecided(
    tmp_path: Path,
) -> None:
    # 2 대조: 신규가 아니라 올림 수준이 정해지지 않은 변경 행의 제공자는 pending이고, 그 소비자의
    # 검사는 "제공자 수준 미정" 그대로입니다(C11).
    legacy_manifest = "legacy/.claude-plugin/plugin.json"
    git = FakeGit(
        tracked={BASE: [_WS_MANIFEST, legacy_manifest]},
        changed={BASE: ["legacy/README.md"]},
        blobs={
            (BASE, _WS_MANIFEST): _versioned_json("ws", "0.6.0"),
            (BASE, legacy_manifest): _versioned_json("legacy", "0.2.2"),
        },
    )
    spec = _spec_toml(
        _unit_toml("legacy", baseline=BASE),
        _unit_toml("ws", baseline=BASE, depends_on=[("legacy", ">=0.2.0 <0.3")]),
    )
    manifests = {
        _WS_MANIFEST: _versioned_json("ws", "0.6.0"),
        legacy_manifest: _versioned_json("legacy", "0.2.2"),
    }

    plan = build_plan(_repo(tmp_path / "repo", manifests), spec, "stdin", None, _git(git))

    assert [(row.id, row.kind, row.level.value) for row in plan.rows] == [("legacy", "변경", None)]
    assert _consumer_range_of(plan) == CheckResult(
        name="consumer-range", result="warn", target="ws→legacy", detail="제공자 수준 미정"
    )


# ── 3. baseline에 없던 단위의 신규 행 할 일 ──

_BREAKDOWN_HEADER = "| 행 | 디렉터리 | 할 일 | 의존 행 | 병렬 가능 |"
_PLANNED_TODO = "신규(생성은 2차)·초기 버전 0.1.0"  # C14의 신규 행 할 일
_DOCUMENT: dict[str, object] = {
    "schema": 1,
    "mode": "existing",
    "spec_source": "release-flow.toml",
    "head": HEAD_SHA,
    "verdict": "pass",
    "rows": [],
    "checks": [],
    "mismatches": [],
    "unchanged": [],
    "open_questions": [],
    "structure": None,
}
_ABSENT_ROW: dict[str, object] = {  # baseline에 없던 기존 단위의 신규 행(A31)
    "row": 1,
    "id": "fresh",
    "path": "fresh",
    "kind": "신규",
    "depends_on_rows": [],
    "layer": 1,
    "from": "0.1.0",
    "to": "0.1.0",
    "level": {"value": "initial", "basis": "fact", "why": ABSENT_FROM_BASELINE},
    "tag": "fresh-v0.1.0",
    "changelog": "fresh/CHANGELOG.md",
    "verify": None,
    "changed_files": [".claude-plugin/plugin.json", "SKILL.md"],
    "range_updates": [],
}
_PLANNED_ROW: dict[str, object] = {  # planned 단위의 신규 행(C13 규칙 7)
    **_ABSENT_ROW,
    "id": "alpha",
    "path": "alpha",
    "from": None,
    "level": {"value": "initial", "basis": "fact", "why": "planned"},
    "tag": "alpha-v0.1.0",
    "changelog": "alpha/CHANGELOG.md",
    "changed_files": [],
}
_STRUCTURE: dict[str, object] = {
    "units": [{"id": "alpha", "path": "alpha", "manifest": None, "initial": "0.1.0", "why": None}],
    "dependencies": [],
    "undecided": ["alpha: version.file"],
}


def _plan(**overrides: object) -> Plan:
    """가장 작은 existing plan.json에서 최상위 필드를 overrides로 바꿉니다."""
    return load_plan(json.dumps({**_DOCUMENT, **overrides}, ensure_ascii=False))


def _cells(line: str) -> list[str]:
    """표의 한 줄 `| a | b |`를 칸으로 나눕니다."""
    return line[2:-2].split(" | ")


def _todo_by_directory(markdown: str) -> dict[str, str]:
    """작업 분해 표의 디렉터리 칸 → 할 일 칸. 구분선 다음 줄부터 다음 절 앞 빈 줄까지입니다."""
    lines = markdown.split("\n")
    start = lines.index(_BREAKDOWN_HEADER) + 2
    return {_cells(line)[1]: _cells(line)[2] for line in lines[start : lines.index("", start)]}


def test_render_todo_of_a_unit_absent_at_baseline_does_not_say_create_in_second_phase() -> None:
    # 3: baseline에 없던 기존 단위의 신규 행(kind="신규", level.why=ABSENT_FROM_BASELINE)의 할 일에는
    # "생성은 2차"가 없고 현재 버전이 들어 있습니다. 문구는 계약이 정하지 않아 이 둘만 봅니다.
    todo = _todo_by_directory(render(_plan(rows=[_ABSENT_ROW])))["fresh"]

    assert "생성은 2차" not in todo, todo
    assert "0.1.0" in todo, todo


def test_render_todo_of_a_planned_unit_keeps_create_with_initial_version() -> None:
    # 3 대조: planned 신규 프로젝트의 행(level.why가 "planned")은 기존 문구 그대로입니다(C14).
    new_project = _plan(mode="new", spec_source="none", structure=_STRUCTURE, rows=[_PLANNED_ROW])

    assert _todo_by_directory(render(new_project))["alpha"] == _PLANNED_TODO


def test_render_tells_a_unit_absent_at_baseline_from_a_planned_unit_in_one_work_breakdown(
    tmp_path: Path,
) -> None:
    # 3: build_plan이 만든 두 신규 행을 같은 표에서 그립니다. baseline 뒤에 생긴 fresh의 할 일에는
    # "생성은 2차"가 없고 현재 버전이 있으며, 매니페스트가 아직 없는 planned alpha는 기존 문구입니다.
    git = FakeGit(tracked={BASE: ["README.md"]}, changed={BASE: [_FRESH_MANIFEST]})
    spec = _spec_toml(_unit_toml("fresh", baseline=BASE), _unit_toml("alpha", status="planned"))
    manifests = {_FRESH_MANIFEST: _versioned_json("fresh", "0.1.0")}

    plan = build_plan(_repo(tmp_path / "repo", manifests), spec, "stdin", None, _git(git))

    # 장면: 둘 다 신규 행이고 (layer, id) 순서로 alpha가 앞입니다(C13 규칙 8).
    assert [(row.id, row.kind) for row in plan.rows] == [("alpha", "신규"), ("fresh", "신규")]
    todo = _todo_by_directory(render(plan))
    assert "생성은 2차" not in todo["fresh"], todo["fresh"]
    assert "0.1.0" in todo["fresh"], todo["fresh"]
    assert todo["alpha"] == _PLANNED_TODO
