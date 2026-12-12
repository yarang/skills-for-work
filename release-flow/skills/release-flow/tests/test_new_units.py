"""신규 단위 인수 테스트 (설계서 「실사용 시험 반영 설계」 A30~A32, 인수 조건 행 8).

계약은 A30(신규 단위 판정: `Git.has_path`·`UnitChange.is_new`·`unit_changes`), A31(신규 행),
A32(신규 단위의 불변식)와 이들이 속한 C7·C10·C11·C13, 버전 비교의 A24입니다. 같은 절의
A33(수준 질문 문구)는 tests/test_level_questions.py에 있습니다. 기대값은 계약에서 손으로
도출한 리터럴이고 질문은 C3대로 code와 unit으로 대조합니다.

지금 코드에서 실패(RED)해야 하는 것과 통과해야 하는 대조는 아래와 같습니다. 아직 없는
`has_path`·`is_new`를 쓰는 곳은 지금 AttributeError·TypeError로 실패합니다.

1. `SubprocessGit.has_path`: 메서드가 없습니다 (A30).
2. `unit_changes`: `UnitChange.is_new` 필드가 없고, baseline 커밋에 단위 path 아래 파일이
   하나도 없어도 신규으로 표시하지 못합니다. 신규은 baseline에 없던 단위에만 붙고,
   매니페스트만 못 읽은 단위와 루트 단위에는 붙지 않습니다. 대조(지금 통과): 매니페스트만
   없거나 못 읽는 단위는 지금처럼 `baseline_version=None`입니다 (A30·A24).
3. `build_plan`: baseline에 없던 단위가 「변경」 행에 수준 미정 질문으로 나오고 확인 못 함
   (종료 3)입니다 → 「신규」 행, 열린 질문 없음, 종료 0. levels.json이 그 단위를 지정하면
   LevelsError입니다 (A31). 대조: 매니페스트만 없는 단위는 그대로 확인 못 함입니다.
4. `changed_same_version`: 신규 단위가 unverified입니다 → 통과 (A32).
5. 소비자 범위: 신규 단위를 제공자로 쓰는 소비자가 "제공자 수준 미정"입니다 → 현재 버전으로
   판정. 신규 단위는 전이의 시작점이 되지 않습니다 (A32).
6. CLI: baseline 뒤에 생긴 플러그인 디렉터리가 「변경」 행에 질문과 함께 나오고 종료 3입니다
   → 열린 질문 없는 「신규」 행, 종료 0.

`SubprocessGit.has_path`와 CLI 시나리오는 임시 git 저장소(tests/gitrepo.py 도우미)로, 나머지는
가짜 `Git`(Protocol 구현)을 주입합니다. 이 파일이 `gitrepo`를 import하지 않는 이유는
tests/test_gitq.py 머리말과 같습니다(mypy가 `tests/`를 모듈 경로로 찾지 못함).
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Protocol

import pytest
from rf.checks import changed_same_version
from rf.errors import GitError, GitUnavailableError, LevelsError, ReleaseFlowError
from rf.gitq import Git, SubprocessGit, open_git
from rf.impact import UnitChange, unit_changes
from rf.plan import Level, LevelEntry, LevelsFile, Plan, build_plan, exit_code, load_plan
from rf.report import CheckName, CheckResult, QuestionCode
from rf.scan import UnitFacts
from rf.spec import Contract, Project, Spec, Unit, VersionSpec

pytest_plugins = ["gitrepo"]

PROJECT_DIR = Path(__file__).resolve().parent.parent
SCRIPT = PROJECT_DIR / "scripts" / "release_flow.py"
PLUGIN_JSON = ".claude-plugin/plugin.json"
BASE = "1" * 40  # 작업 시작 커밋. baseline에 없던 단위는 이 커밋을 baseline으로 둡니다.
HEAD_SHA = "b" * 40
NEW_WHY = "baseline에 없던 단위입니다"  # A31의 신규 행 level.why
ABSENT = "baseline에 없던 단위"  # A32의 changed-same-version detail 핵심 문자열
MISSING_EXECUTABLE = "git-does-not-exist"
_TIMEOUT_SECONDS = 60


class Repo(Protocol):
    """gitrepo.GitRepo 중 이 파일이 쓰는 멤버만."""

    path: Path

    def write(self, rel: str, content: str) -> Path: ...

    def delete(self, rel: str) -> None: ...

    def commit(self, message: str = "commit") -> str: ...

    def tag(self, name: str) -> None: ...

    def head(self) -> str: ...

    def status_porcelain(self) -> str: ...


MakeRepo = Callable[..., Repo]
"""`make_repo("name")` → 격리된 빈 저장소."""


@pytest.fixture(autouse=True)
def _isolated_git(git_env: Mapping[str, str]) -> None:
    """CLI 자식 프로세스가 gitrepo의 격리 환경(HOME, 전역 git 설정 무시)을 상속하게 합니다."""


# ── 가짜 Git과 입력 만들기 ──


def _under(file: str, path: str) -> bool:
    """저장소 기준 file이 단위 path 아래인지. 루트(".")는 모두 아래입니다."""
    return path == "." or file.startswith(path.rstrip("/") + "/")


class FakeGit:
    """계약 C7의 Git을 흉내 냅니다. 저장소 없이 메모리로 답합니다."""

    def __init__(
        self,
        *,
        tags: Sequence[str] = (),
        tracked: Mapping[str, Sequence[str]] | None = None,
        changed: Mapping[str, Sequence[str]] | None = None,
        blobs: Mapping[tuple[str, str], str] | None = None,
    ) -> None:
        """tags는 태그 목록. tracked는 rev → 그 rev에 추적되는 저장소 기준 경로(A30의 has_path).

        changed는 base rev → 그 rev 뒤에 바뀐 저장소 기준 경로. blobs는 (rev, 저장소 기준 파일
        경로) → 그 rev의 파일 내용. 적지 않은 rev·파일은 없는 것입니다.
        """
        self._tags = sorted(tags)
        self._tracked = {rev: sorted(files) for rev, files in (tracked or {}).items()}
        self._changed = {base: sorted(files) for base, files in (changed or {}).items()}
        self._blobs = dict(blobs or {})

    def head(self) -> str:
        return HEAD_SHA

    def tags(self) -> list[str]:
        return list(self._tags)

    def rev_exists(self, rev: str) -> bool:
        return rev in {"HEAD", *self._tags, *self._tracked, *self._changed}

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


def _plugin_json(name: str, version: str) -> str:
    return json.dumps({"name": name, "version": version}, indent=2) + "\n"


def _unit(
    unit_id: str,
    *,
    path: str | None = None,
    baseline: str | None = None,
    public: list[str] | None = None,
) -> Unit:
    """existing 단위. 버전 파일은 plugin.json이고 계약·baseline은 주어 것만 있습니다."""
    return Unit(
        id=unit_id,
        path=path if path is not None else unit_id,
        version=VersionSpec(file=PLUGIN_JSON, baseline=baseline),
        contract=Contract(public=public) if public is not None else None,
    )


def _spec(*units: Unit) -> Spec:
    return Spec(project=Project(name="repo"), units=list(units))


def _unit_toml(
    unit_id: str,
    path: str,
    *,
    baseline: str | None = None,
    public: list[str] | None = None,
    depends_on: Sequence[tuple[str, str]] = (),
) -> str:
    """`[[units]]` 표 조각. 버전 파일은 plugin.json이고 의존은 범위 있는 implicit 항목입니다."""
    lines = ["\n[[units]]", f'id = "{unit_id}"', f'path = "{path}"']
    lines += ["  [units.version]", f'  file = "{PLUGIN_JSON}"']
    if baseline is not None:
        lines.append(f'  baseline = "{baseline}"')
    if public is not None:
        globs = ", ".join(json.dumps(glob) for glob in public)
        lines.append(f"  [units.contract]\n  public = [{globs}]")
    for provider, range_text in depends_on:
        lines.append(
            f'  [[units.depends_on]]\n  unit = "{provider}"\n  range = "{range_text}"'
            '\n  via = "implicit"'
        )
    return "\n".join(lines)


def _spec_toml(*units: str) -> str:
    """project.name이 "skills-for-work"인 명세 TOML."""
    return 'schema = 1\n\n[project]\nname = "skills-for-work"\n' + "\n".join(units)


def _repo(root: Path, manifests: Mapping[str, str]) -> Path:
    """tmp_path 아래에 매니페스트 파일만 쓴 저장소."""
    for rel, text in manifests.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return root


def _change(unit_id: str, baseline_version: str | None = None) -> UnitChange:
    """baseline 이후 README.md가 바뀐, 신규가 아닌 단위. `is_new`는 계약 기본값(False)을 씁니다."""
    return UnitChange(
        unit_id=unit_id,
        baseline=BASE,
        baseline_version=baseline_version,
        changed_files=("README.md",),
        contract_matched=(),
        summary="변경 파일 1개: README.md",
    )


def _new_change(unit_id: str) -> UnitChange:
    """baseline 이후 README.md가 바뀐 신규 단위 (A30의 `is_new=True`)."""
    return replace(_change(unit_id), is_new=True)


def _facts(current: str) -> UnitFacts:
    return UnitFacts(current=current, mirror_values=(), package_name=None)


# ── CLI 호출과 결과 읽기 ──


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


def _symptom(result: subprocess.CompletedProcess[str]) -> str:
    """실패 메시지에 싣는 실제 결과: 종료 코드, stdout 길이, stderr 끝줄."""
    lines = result.stderr.strip().splitlines()
    tail = lines[-1] if lines else ""
    return f"종료 {result.returncode}, stdout {len(result.stdout)}자, stderr 끝줄: {tail!r}"


def _plan(result: subprocess.CompletedProcess[str]) -> Plan:
    """CLI의 stdout을 plan.json으로 읽습니다. 비어 있거나 형식이 틀리면 실패합니다."""
    assert result.stdout, f"stdout에 plan.json이 없습니다. {_symptom(result)}"
    try:
        return load_plan(result.stdout)
    except ReleaseFlowError as e:
        pytest.fail(f"stdout가 plan.json이 아닙니다: {e}", pytrace=False)


def _checks(plan: Plan, name: CheckName) -> list[CheckResult]:
    return [check for check in plan.checks if check.name == name]


def _asked(plan: Plan, *codes: QuestionCode) -> list[tuple[QuestionCode, str | None]]:
    """codes에 해당하는 질문의 (code, unit). plan 순서 그대로."""
    return [(q.code, q.unit) for q in plan.open_questions if q.code in codes]


def _assert_git_error_not_unavailable(exc: BaseException) -> None:
    """GitError이되 GitUnavailableError는 아닙니다.

    GitUnavailableError는 GitError를 상속합니다. executable이 없는 이름인데
    GitUnavailableError가 아니라면 git을 부르지 않았다는 뜻입니다 (tests/test_gitq.py와 같은 방법).
    """
    assert isinstance(exc, GitError)
    assert not isinstance(exc, GitUnavailableError)


# ── 임시 저장소 ──


def _committed(make_repo: MakeRepo) -> Repo:
    """shared 단위 하나를 커밋한 저장소."""
    repo = make_repo()
    repo.write("shared/.claude-plugin/plugin.json", _plugin_json("shared", "0.2.2"))
    repo.commit("c1")
    return repo


def _paths_repo(make_repo: MakeRepo) -> tuple[Repo, str]:
    """baseline 커밋(c1) 뒤에 release-flow/를 더하고 gone/을 지운 저장소. (저장소, c1 sha)."""
    repo = make_repo("paths")
    repo.write("shared/.claude-plugin/plugin.json", _plugin_json("shared", "0.2.2"))
    repo.write("gone/old.txt", "old\n")
    repo.commit("c1")
    base = repo.head()
    repo.tag("shared-v0.2.2")
    repo.delete("gone/old.txt")
    repo.write("release-flow/.claude-plugin/plugin.json", _plugin_json("release-flow", "0.1.0"))
    repo.write("release-flow/SKILL.md", "---\nname: release-flow\n---\nbody\n")
    repo.commit("c2")
    return repo, base


# ── A30. SubprocessGit.has_path: 그 rev에 path 아래 추적 파일이 있으면 True ──


def test_has_path_is_true_for_a_path_with_tracked_files_at_the_rev(make_repo: MakeRepo) -> None:
    # A30: `git ls-tree -r --name-only <rev> -- <path>`가 비어 있지 않으면 True입니다.
    # rev는 커밋 sha·태그·HEAD 어느 것이든입니다.
    repo, base = _paths_repo(make_repo)
    git = open_git(repo.path)

    assert git.has_path(base, "shared") is True
    assert git.has_path("shared-v0.2.2", "shared") is True
    assert git.has_path("HEAD", "shared") is True


def test_has_path_is_false_for_a_path_without_tracked_files_at_the_rev(make_repo: MakeRepo) -> None:
    # 그 rev에 path 아래 추적 파일이 하나도 없으면 False입니다.
    repo, base = _paths_repo(make_repo)
    git = open_git(repo.path)

    assert git.has_path(base, "never-existed") is False
    assert git.has_path("HEAD", "never-existed") is False


@pytest.mark.parametrize(
    ("path", "at_base"),
    [
        pytest.param("gone", True, id="deleted-since"),
        pytest.param("release-flow", False, id="added-since"),
    ],
)
def test_has_path_reads_the_tree_at_the_rev_not_the_working_tree(
    make_repo: MakeRepo, path: str, at_base: bool
) -> None:
    # 판정은 작업 트리가 아니라 그 커밋의 트리입니다. 같은 path라도 rev에 따라 답이 달라집니다.
    # 읽기만 하므로 작업 트리는 그대로 깨끗합니다.
    repo, base = _paths_repo(make_repo)
    git = open_git(repo.path)

    assert git.has_path(base, path) is at_base
    assert git.has_path("HEAD", path) is not at_base
    assert repo.status_porcelain() == ""


def test_has_path_is_always_true_for_the_root(make_repo: MakeRepo) -> None:
    # A30: 루트 "."는 항상 True입니다.
    repo, base = _paths_repo(make_repo)
    git = open_git(repo.path)

    assert git.has_path(base, ".") is True
    assert git.has_path("HEAD", ".") is True


def test_has_path_takes_paths_relative_to_repo_when_repo_is_a_subdirectory(
    make_repo: MakeRepo,
) -> None:
    # C7·A15: Git의 경로는 모두 `repo` 기준입니다. repo를 저장소 루트의 하위 디렉터리로 열면
    # 그 기준으로 판정합니다. 루트 기준 경로("sub", "outside")는 repo 기준으로는 없는 경로입니다.
    repo = make_repo("nested")
    repo.write("sub/.claude-plugin/plugin.json", _plugin_json("sub", "0.1.0"))
    repo.write("sub/inner/a.txt", "a\n")
    repo.write("outside/b.txt", "b\n")
    repo.commit("c1")
    base = repo.head()
    git = open_git(repo.path / "sub")

    assert git.has_path(base, "inner") is True
    assert git.has_path(base, ".claude-plugin") is True
    assert git.has_path(base, "outside") is False
    assert git.has_path(base, "sub") is False
    assert git.has_path(base, ".") is True


def test_has_path_looks_up_a_path_that_starts_with_a_dash(make_repo: MakeRepo) -> None:
    # 행 8 보안: path는 `--` 뒤에 넘깁니다. `_check_path`가 거절하지 않는 `-`로 시작하는
    # 디렉터리도 옵션이 아니라 경로로 조회합니다.
    repo = make_repo("dash")
    repo.write("-dash/file.txt", "a\n")
    repo.commit("c1")
    base = repo.head()
    git = open_git(repo.path)

    assert git.has_path(base, "-dash") is True
    assert git.has_path(base, "-nope") is False


def test_has_path_rejects_rev_starting_with_dash_before_calling_git(make_repo: MakeRepo) -> None:
    # C7: "-"로 시작하는 rev는 git을 부르기 전에 GitError입니다. executable을 없는 이름으로 둬서,
    # git을 부르면 GitUnavailableError가 나게 합니다.
    repo = _committed(make_repo)
    git = SubprocessGit(repo.path, executable=MISSING_EXECUTABLE)

    with pytest.raises(GitError) as exc_info:
        git.has_path("--output=x", "shared")

    _assert_git_error_not_unavailable(exc_info.value)


@pytest.mark.parametrize(
    "call",
    [
        lambda git: git.has_path("rev\n", "shared"),
        lambda git: git.has_path("rev\0x", "shared"),
        lambda git: git.has_path("HEAD", "shared\nx"),
        lambda git: git.has_path("HEAD", "shared\0x"),
        lambda git: git.has_path("HEAD", ""),
    ],
    ids=["newline-in-rev", "nul-in-rev", "newline-in-path", "nul-in-path", "empty-path"],
)
def test_has_path_rejects_newline_nul_or_empty_before_calling_git(
    make_repo: MakeRepo, call: Callable[[Git], object]
) -> None:
    # A30: 나쁜 입력은 기존 `_check_path` 규칙대로 git을 부르기 전에 GitError입니다.
    repo = _committed(make_repo)
    git = SubprocessGit(repo.path, executable=MISSING_EXECUTABLE)

    with pytest.raises(GitError) as exc_info:
        call(git)

    _assert_git_error_not_unavailable(exc_info.value)


# ── A30. unit_changes: baseline 커밋에 단위 path 아래 파일이 없으면 신규 ──

_SHARED_MANIFEST = "shared/.claude-plugin/plugin.json"  # baseline부터 있던 단위의 매니페스트
_LEGACY_MANIFEST = "legacy/.claude-plugin/plugin.json"
_NEW_UNIT_MANIFEST = "release-flow/.claude-plugin/plugin.json"  # baseline 뒤에 생긴 단위
_NEW_UNIT_FILES = [_NEW_UNIT_MANIFEST, "release-flow/SKILL.md"]  # release-flow의 base..HEAD 변경
_NEW_ROW_LEVEL = Level(value="initial", basis="fact", why=NEW_WHY)  # A31의 신규 행 수준


def test_unit_change_is_new_defaults_to_false() -> None:
    # A30: `UnitChange.is_new: bool = False`. 적지 않으면 신규가 아닙니다.
    assert _change("u").is_new is False


def test_unit_changes_marks_unit_whose_path_has_no_file_at_baseline_as_new() -> None:
    # A30: baseline 커밋에 단위 path 아래 추적 파일이 하나도 없으면 신규 단위입니다.
    # 신규이면 baseline_version=None이고, changed_files·계약 일치·summary는 지금처럼
    # base..HEAD 결과입니다(C10).
    git = FakeGit(
        tracked={BASE: [_SHARED_MANIFEST]},
        changed={BASE: ["shared/README.md", *_NEW_UNIT_FILES]},
        blobs={(BASE, _SHARED_MANIFEST): _plugin_json("shared", "0.2.2")},
    )
    spec = _spec(
        _unit("shared", baseline=BASE),
        _unit("release-flow", baseline=BASE, public=["SKILL.md"]),
    )

    changes, questions = unit_changes(spec, _git(git))

    assert questions == []
    fresh = changes["release-flow"]
    assert (fresh.is_new, fresh.baseline, fresh.baseline_version) == (True, BASE, None)
    assert fresh.changed_files == (".claude-plugin/plugin.json", "SKILL.md")
    assert fresh.contract_matched == ("SKILL.md",)
    assert (
        fresh.summary
        == "변경 파일 2개: .claude-plugin/plugin.json, SKILL.md / 계약 일치 1개: SKILL.md"
    )
    # 대조: baseline 시점부터 있던 단위는 신규가 아니고 baseline_version을 읽습니다.
    assert (changes["shared"].is_new, changes["shared"].baseline_version) == (False, "0.2.2")


@pytest.mark.parametrize(
    ("tracked", "blobs"),
    [
        pytest.param(["legacy/README.md"], {}, id="manifest-missing"),
        pytest.param(
            ["legacy/README.md", _LEGACY_MANIFEST],
            {(BASE, _LEGACY_MANIFEST): "{ broken"},
            id="manifest-unreadable",
        ),
        pytest.param(
            ["legacy/README.md", _LEGACY_MANIFEST],
            {(BASE, _LEGACY_MANIFEST): _plugin_json("legacy", "not-a-version")},
            id="version-not-pep-440",
        ),
    ],
)
def test_unit_changes_keeps_baseline_version_none_when_only_the_manifest_is_unreadable(
    tracked: list[str], blobs: dict[tuple[str, str], str]
) -> None:
    # A30·A24 대조: path는 있는데 매니페스트만 없거나 못 읽는 단위는 지금처럼
    # baseline_version=None(확인 못 함)입니다. 지금 코드에서 통과합니다.
    git = FakeGit(tracked={BASE: tracked}, changed={BASE: ["legacy/README.md"]}, blobs=blobs)
    spec = _spec(_unit("legacy", baseline=BASE))

    changes, questions = unit_changes(spec, _git(git))

    assert questions == []
    assert changes["legacy"].baseline_version is None
    assert changes["legacy"].changed_files == ("README.md",)


def test_unit_changes_marks_only_the_unit_absent_at_baseline_as_new() -> None:
    # A30: 신규은 baseline 커밋에 단위 path 아래 파일이 하나도 없는 단위에만 붙습니다.
    # 매니페스트만 없거나 못 읽은 legacy와 루트(".") 단위는 신규가 아니고
    # baseline_version=None입니다(루트 "."는 항상 있는 경로입니다).
    git = FakeGit(
        tracked={BASE: [_LEGACY_MANIFEST, "README.md"]},
        changed={BASE: [_NEW_UNIT_MANIFEST, "legacy/README.md", "README.md"]},
        blobs={(BASE, _LEGACY_MANIFEST): "{ broken"},
    )
    spec = _spec(
        _unit("release-flow", baseline=BASE),
        _unit("legacy", baseline=BASE),
        _unit("root", path=".", baseline=BASE),
    )

    changes, questions = unit_changes(spec, _git(git))

    assert questions == []
    assert [unit_id for unit_id, change in changes.items() if change.is_new] == ["release-flow"]
    assert (changes["legacy"].is_new, changes["legacy"].baseline_version) == (False, None)
    assert (changes["root"].is_new, changes["root"].baseline_version) == (False, None)


# ── A31. build_plan: baseline에 없던 단위는 신규 행 ──


def _new_unit_plan(
    tmp_path: Path,
    levels: LevelsFile | None = None,
    *,
    shared_version: str = "0.2.2",
    shared_changed: Sequence[str] = (),
) -> Plan:
    """baseline 커밋(BASE, shared 0.2.2) 뒤에 release-flow/가 생긴 저장소의 계획.

    release-flow는 0.1.0입니다. shared는 baseline부터 있고 기본은 변경이 없으며,
    shared_version·shared_changed는 그 단위의 현재 버전과 baseline 뒤 변경 파일입니다.
    """
    git = FakeGit(
        tracked={BASE: [_SHARED_MANIFEST]},
        changed={BASE: [*shared_changed, *_NEW_UNIT_FILES]},
        blobs={(BASE, _SHARED_MANIFEST): _plugin_json("shared", "0.2.2")},
    )
    spec = _spec_toml(
        _unit_toml("shared", "shared", baseline=BASE),
        _unit_toml("release-flow", "release-flow", baseline=BASE),
    )
    manifests = {
        _SHARED_MANIFEST: _plugin_json("shared", shared_version),
        _NEW_UNIT_MANIFEST: _plugin_json("release-flow", "0.1.0"),
    }
    return build_plan(_repo(tmp_path / "repo", manifests), spec, "stdin", levels, _git(git))


def test_build_plan_unit_absent_at_baseline_is_a_new_row_with_initial_fact_level(
    tmp_path: Path,
) -> None:
    # A31: is_new 단위는 kind="신규", level=Level(value="initial", basis="fact",
    # why="baseline에 없던 단위입니다")입니다. 의존이 없는 단위라 1층 1행입니다(C13 규칙 8).
    plan = _new_unit_plan(tmp_path)

    assert [(row.row, row.id, row.path, row.kind, row.layer) for row in plan.rows] == [
        (1, "release-flow", "release-flow", "신규", 1)
    ]
    assert plan.rows[0].level == _NEW_ROW_LEVEL
    # 대조: baseline부터 있고 변경 없는 단위는 그대로 변경 없음입니다.
    assert [entry.id for entry in plan.unchanged] == ["shared"]


def test_build_plan_new_row_keeps_the_current_version(tmp_path: Path) -> None:
    # A31: current_version=현재 버전, proposed=현재 버전(올리지 않음). 현재 → 제안이 같습니다.
    plan = _new_unit_plan(tmp_path)
    row = plan.rows[0]

    assert (row.from_version, row.to_version) == ("0.1.0", "0.1.0")
    assert row.range_updates == []


def test_build_plan_new_row_fills_tag_and_changelog_like_a_planned_row(tmp_path: Path) -> None:
    # A31: 태그·CHANGELOG 칸은 신규 행(planned)과 같은 규칙입니다(C13 규칙 9).
    plan = _new_unit_plan(tmp_path)
    row = plan.rows[0]

    assert row.tag == "release-flow-v0.1.0"
    assert row.changelog == "release-flow/CHANGELOG.md"
    # changed_files는 지금처럼 단위 기준 상대 경로입니다(A30).
    assert row.changed_files == [".claude-plugin/plugin.json", "SKILL.md"]


def test_build_plan_new_unit_asks_no_question(tmp_path: Path) -> None:
    # A31: 신규 단위에는 수준 질문(level-needs-*)을 내지 않습니다. baseline이 있으니
    # no-baseline도 아닙니다. 이 저장소에는 다른 질문도 없습니다.
    plan = _new_unit_plan(tmp_path)

    assert plan.open_questions == []


def test_build_plan_changed_same_version_passes_for_a_new_unit(tmp_path: Path) -> None:
    # A32: changed-same-version은 신규 단위를 통과로 처리하고 detail에 "baseline에 없던 단위"를
    # 적습니다(확인 못 함이 아님).
    plan = _new_unit_plan(tmp_path)

    results = _checks(plan, "changed-same-version")
    assert all(result.result == "pass" for result in results)
    assert any(ABSENT in result.detail for result in results)


def test_build_plan_new_row_alone_does_not_make_the_verdict_unverified(tmp_path: Path) -> None:
    # 인수 조건: 종료 코드가 신규 행 때문에 3이 되지 않습니다. 실패하는 검사·불일치·질문이
    # 하나도 없으니 판정은 pass이고 종료 코드는 0입니다(C13 규칙 11).
    plan = _new_unit_plan(tmp_path)

    assert [check for check in plan.checks if check.result != "pass"] == []
    assert (plan.mismatches, plan.open_questions) == ([], [])
    assert (plan.verdict, exit_code(plan)) == ("pass", 0)


def test_build_plan_rejects_levels_that_name_a_unit_absent_at_baseline(tmp_path: Path) -> None:
    # A31: levels.json이 신규 단위를 지정하면 LevelsError입니다. 메시지에 "baseline에 없던 단위"가
    # 있습니다(종료 2).
    entry = LevelEntry(value="minor", basis="estimate", why="올림")
    with pytest.raises(LevelsError, match=ABSENT):
        _new_unit_plan(tmp_path, LevelsFile(levels={"release-flow": entry}))


def test_build_plan_new_row_is_distinct_from_an_already_bumped_row(tmp_path: Path) -> None:
    # A31: 신규 행은 이미 올림 행과 구분합니다. baseline 시점 버전(0.2.2)과 현재 버전(0.3.0)이
    # 다른 shared는 「변경」 행에 사실(fact) 수준이고(A24), baseline에 없던 release-flow는
    # 「신규」 행에 initial 수준입니다.
    plan = _new_unit_plan(
        tmp_path, shared_version="0.3.0", shared_changed=["shared/skills/x/SKILL.md"]
    )

    # 둘 다 1층이고 (layer, id)로 번호를 매기므로 release-flow가 앞입니다(C13 규칙 8).
    assert [(row.row, row.id, row.kind) for row in plan.rows] == [
        (1, "release-flow", "신규"),
        (2, "shared", "변경"),
    ]
    fresh, bumped = plan.rows
    assert (fresh.from_version, fresh.to_version, fresh.level) == ("0.1.0", "0.1.0", _NEW_ROW_LEVEL)
    assert (bumped.from_version, bumped.to_version) == ("0.2.2", "0.3.0")
    assert (bumped.level.value, bumped.level.basis) == ("minor", "fact")


@pytest.mark.parametrize(
    ("blobs", "changed"),
    [
        pytest.param({}, [_LEGACY_MANIFEST], id="manifest-missing"),
        pytest.param(
            {(BASE, _LEGACY_MANIFEST): "{ broken"},
            ["legacy/README.md"],
            id="manifest-unreadable",
        ),
    ],
)
def test_build_plan_unit_whose_manifest_is_missing_at_baseline_is_still_unverified(
    tmp_path: Path, blobs: dict[tuple[str, str], str], changed: list[str]
) -> None:
    # 인수 조건 대조: baseline에 path는 있고 매니페스트만 없는 단위는 기존처럼 확인 못 함입니다.
    # 「변경」 행(수준 미정)에 level-needs-user 질문, changed-same-version unverified, 종료 3.
    # 지금 코드에서 통과합니다.
    git = FakeGit(tracked={BASE: ["legacy/README.md"]}, changed={BASE: changed}, blobs=blobs)
    spec = _spec_toml(_unit_toml("legacy", "legacy", baseline=BASE))
    manifests = {_LEGACY_MANIFEST: _plugin_json("legacy", "1.0.0")}

    plan = build_plan(_repo(tmp_path / "repo", manifests), spec, "stdin", None, _git(git))

    assert [(row.id, row.kind, row.level.value) for row in plan.rows] == [("legacy", "변경", None)]
    assert _asked(plan, "level-needs-user") == [("level-needs-user", "legacy")]
    assert [(check.result, check.target) for check in _checks(plan, "changed-same-version")] == [
        ("unverified", "legacy")
    ]
    assert (plan.verdict, exit_code(plan)) == ("unverified", 3)


# ── A32. 신규 단위를 제공자로 쓰는 소비자 ──


def _consumer_plan(tmp_path: Path, range_text: str) -> Plan:
    """신규 단위 fresh(0.1.0)를 ws(0.6.0, 변경 없음)가 range_text로 의존하는 저장소의 계획."""
    ws_manifest = "ws/.claude-plugin/plugin.json"
    git = FakeGit(
        tracked={BASE: [ws_manifest]},
        changed={BASE: ["fresh/.claude-plugin/plugin.json"]},
        blobs={(BASE, ws_manifest): _plugin_json("ws", "0.6.0")},
    )
    spec = _spec_toml(
        _unit_toml("fresh", "fresh", baseline=BASE),
        _unit_toml("ws", "ws", baseline=BASE, depends_on=[("fresh", range_text)]),
    )
    manifests = {
        "fresh/.claude-plugin/plugin.json": _plugin_json("fresh", "0.1.0"),
        ws_manifest: _plugin_json("ws", "0.6.0"),
    }
    return build_plan(_repo(tmp_path / "repo", manifests), spec, "stdin", None, _git(git))


def test_consumer_range_of_a_new_provider_is_judged_with_its_current_version(
    tmp_path: Path,
) -> None:
    # A32: 신규 단위를 제공자로 쓰는 소비자의 consumer-range 판정에는 현재 버전을 제안 버전으로
    # 씁니다. fresh 0.1.0은 범위 안이고 수준 미정(pending)이 아니므로 pass입니다(C11은 pass의
    # detail을 정하지 않으니 result·target만 봅니다).
    plan = _consumer_plan(tmp_path, ">=0.1.0 <0.2")

    assert [(check.result, check.target) for check in _checks(plan, "consumer-range")] == [
        ("pass", "ws→fresh")
    ]


def test_new_unit_does_not_start_a_transfer(tmp_path: Path) -> None:
    # A32: 신규 단위는 propagate의 변경 시작점이 되지 못합니다. 현재 버전이 소비자 범위 밖이어도
    # consumer-range는 "현재도 범위 밖" 경고일 뿐, 소비자를 올리는 전이 행은 없습니다.
    plan = _consumer_plan(tmp_path, ">=0.2.0 <0.3")

    assert _checks(plan, "consumer-range") == [
        CheckResult(
            name="consumer-range", result="warn", target="ws→fresh", detail="현재도 범위 밖"
        )
    ]
    assert [(row.id, row.kind, row.range_updates) for row in plan.rows] == [("fresh", "신규", [])]
    assert [entry.id for entry in plan.unchanged] == ["ws"]


# ── A32. changed_same_version: 신규 단위는 통과 ──


def test_changed_same_version_passes_a_new_unit_and_says_it_was_absent_at_baseline() -> None:
    # A32: 신규 단위는 통과입니다(확인 못 함이 아님). detail에 "baseline에 없던 단위"가 있습니다.
    results = changed_same_version({"fresh": _new_change("fresh")}, {"fresh": _facts("0.1.0")})

    assert all(
        (result.name, result.result) == ("changed-same-version", "pass") for result in results
    )
    assert any(ABSENT in result.detail for result in results)


def test_changed_same_version_keeps_a_unit_that_only_lacks_its_baseline_version_unverified() -> (
    None
):
    # A32 대조: 신규가 아닌데 baseline_version을 모르는 단위는 지금처럼 unverified입니다.
    results = changed_same_version({"legacy": _change("legacy")}, {"legacy": _facts("1.0.0")})

    assert [(result.name, result.result, result.target) for result in results] == [
        ("changed-same-version", "unverified", "legacy")
    ]


def test_changed_same_version_keeps_another_units_warning_next_to_a_new_unit() -> None:
    # 신규 단위가 있어도 다른 단위의 "코드가 바뀌었는데 버전이 그대로" 경고는 그대로 남습니다.
    changes = {"fresh": _new_change("fresh"), "stale": _change("stale", "0.2.2")}
    facts = {"fresh": _facts("0.1.0"), "stale": _facts("0.2.2")}

    results = changed_same_version(changes, facts)

    assert [result for result in results if result.result != "pass"] == [
        CheckResult(
            name="changed-same-version",
            result="warn",
            target="stale",
            detail="코드가 바뀌었는데 버전이 그대로",
        )
    ]
    assert any(result.result == "pass" and ABSENT in result.detail for result in results)


# ── CLI 시나리오: baseline 뒤에 생긴 플러그인 디렉터리는 열린 질문 없는 신규 행 ──


def test_plan_reports_a_unit_added_after_the_baseline_as_a_new_row_without_open_questions(
    make_repo: MakeRepo, tmp_path: Path
) -> None:
    # 인수 조건 A30·A31·A32: 합성 git 저장소에서 baseline 뒤에 새 플러그인 디렉터리를 더하고
    # plan을 돌리면 그 단위가 신규 행이고 열린 질문이 없습니다. 실패하는 검사가 없으니 종료 0입니다.
    repo = make_repo("cli")
    repo.write("shared/.claude-plugin/plugin.json", _plugin_json("shared", "0.2.2"))
    repo.commit("c1")
    base = repo.head()
    repo.tag("shared-v0.2.2")
    repo.write("release-flow/.claude-plugin/plugin.json", _plugin_json("release-flow", "0.1.0"))
    repo.write("release-flow/SKILL.md", "---\nname: release-flow\n---\nbody\n")
    repo.commit("c2")
    # shared의 baseline은 태그에서, release-flow의 baseline은 저작값(작업 시작 커밋 sha)에서 옵니다.
    spec_text = _spec_toml(
        _unit_toml("shared", "shared"),
        _unit_toml("release-flow", "release-flow", baseline=base),
    )
    spec = tmp_path / "release-flow.toml"
    spec.write_text(spec_text, encoding="utf-8")

    result = _run("plan", "--repo", str(repo.path), "--spec", str(spec), cwd=tmp_path)

    assert result.returncode == 0, _symptom(result)
    plan = _plan(result)
    assert [(row.id, row.kind, row.from_version, row.to_version) for row in plan.rows] == [
        ("release-flow", "신규", "0.1.0", "0.1.0")
    ]
    assert plan.rows[0].level == _NEW_ROW_LEVEL
    assert plan.open_questions == []
    assert [entry.id for entry in plan.unchanged] == ["shared"]
