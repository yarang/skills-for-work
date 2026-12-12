"""baseline 추정용 Git 확장과 CLI 시나리오 인수 테스트 (설계서 A42·A43·A44·A45·A47, 행 11).

- A42·A47: `Git` 프로토콜과 `SubprocessGit`의 `file_commits(path, limit)`·`is_shallow()`를
  임시 git 저장소(tests/gitrepo.py)로 검증합니다. 선행 `-` 경로는 `--` 뒤 경로로 허용하고,
  빈 값·NUL·개행만 `GitError`로 거절합니다. `scripts/rf/`에서 `gitq.py` 밖의 모듈이
  `subprocess`를 import하지 않는 경계도 확인합니다.
- CLI 시나리오(tests/test_cli.py 방식, 합성 git 저장소):
  ① 태그·명세 없이 매니페스트 이력만 있는 저장소에서 `plan --repo .`가 baseline을 추정해
     행을 내고 `baseline_inferences`를 채우며 종료 코드가 3이 아님(0도 아닌 1).
  ② 같은 저장소의 `scan` 출력에 추정한 baseline이 없음 (A44).
  + 두 번 돌린 `plan` 출력이 바이트 단위로 같음(A44 결정성), 실제 얕은 클론에서 A45
    이유가 든 `no-baseline`(종료 3).

구현 전(RED)에도 `mypy --strict`가 통과하도록 아직 `rf.gitq.Git`에 없는 두 메서드는
`@runtime_checkable` 확장 프로토콜로 좁혀 호출합니다. 구현 전에는 프로토콜 불만족
(AssertionError) 또는 기대 값 불일치로 실패(RED)하고, 구현 뒤에는 수정 없이 통과합니다.
"""

from __future__ import annotations

import ast
import json
import re
import shlex
import subprocess
import sys
import tomllib
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Protocol, runtime_checkable

import pytest
from rf.errors import GitError, GitUnavailableError
from rf.gitq import Git, SubprocessGit, open_git
from rf.spec import parse_spec

pytest_plugins = ["gitrepo"]

PROJECT_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PROJECT_DIR / "scripts"
RF_DIR = SCRIPTS_DIR / "rf"
SCRIPT = SCRIPTS_DIR / "release_flow.py"
MISSING_EXECUTABLE = "git-does-not-exist"
_TIMEOUT_SECONDS = 60
_SHA40 = re.compile(r"[0-9a-f]{40}")
_NO_BASELINE_SUFFIX = "(태그가 없고 버전을 정한 커밋도 찾지 못했습니다: "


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


@runtime_checkable
class _BaselineGit(Git, Protocol):
    """A42로 `Git`에 추가되는 두 메서드. 구현 전에는 SubprocessGit이 이를 만족하지 않아 RED입니다."""

    def file_commits(self, path: str, limit: int) -> list[str]: ...

    def is_shallow(self) -> bool: ...


@pytest.fixture(autouse=True)
def _isolated_git(git_env: Mapping[str, str]) -> None:
    """모든 CLI 자식 프로세스가 gitrepo의 격리 환경(HOME, 전역 git 설정 무시)을 상속하게 합니다."""


# ── 도우미 ──


def _as_baseline_git(git: Git) -> _BaselineGit:
    """A42 메서드가 구현되었는지 확인하고 타입을 좁힙니다."""
    assert isinstance(git, _BaselineGit), (
        f"{type(git).__name__}에 A42 메서드(file_commits, is_shallow)가 아직 구현되지 않았습니다"
    )
    return git


def _assert_git_error_not_unavailable(exc: BaseException) -> None:
    """GitError이되 GitUnavailableError는 아님(git을 부르기 전에 거절했다는 뜻)."""
    assert isinstance(exc, GitError)
    assert not isinstance(exc, GitUnavailableError)


def _run_git(cwd: Path, env: Mapping[str, str], *args: str) -> str:
    """격리된 git 환경에서 직접 git 명령을 돌려 테스트용 저장소 상태를 만듭니다."""
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=dict(env),
        check=True,
        capture_output=True,
        text=True,
        timeout=_TIMEOUT_SECONDS,
    )
    return result.stdout


def _shallow_clone(origin: Path, dest: Path, env: Mapping[str, str]) -> Path:
    """네트워크 없이 `file://` 로컬 URL로 depth 1 얕은 클론을 만듭니다."""
    _run_git(
        origin.parent,
        env,
        "clone",
        "-q",
        "--depth",
        "1",
        origin.resolve().as_uri(),
        str(dest),
    )
    return dest


def _package_json(name: str, version: str) -> str:
    return json.dumps({"name": name, "version": version}, indent=2) + "\n"


def _run_cli(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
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


def _json_object(text: str) -> dict[str, object]:
    document = json.loads(text)
    assert isinstance(document, dict)
    return document


def _tables(document: Mapping[str, object], key: str) -> list[dict[str, object]]:
    assert key in document, f"plan.json에 {key!r} 키가 없습니다: {sorted(document)}"
    value = document[key]
    assert isinstance(value, list)
    assert all(isinstance(item, dict) for item in value)
    return value


def _symptom(result: subprocess.CompletedProcess[str]) -> str:
    lines = result.stderr.strip().splitlines()
    tail = lines[-1] if lines else ""
    return f"종료 {result.returncode}, stdout {len(result.stdout)}자, stderr 끝줄: {tail!r}"


def _repo_with_manifest_history(make_repo: MakeRepo, name: str = "hist") -> tuple[Repo, str]:
    """태그·명세 없이 매니페스트 이력(0.1.0 c1 → 0.2.0 c2) 뒤 코드 변경(c3)이 있는 저장소.

    (저장소, 현재 버전 0.2.0을 정한 커밋 c2의 sha)를 돌려줍니다.
    """
    repo = make_repo(name)
    repo.write("a/package.json", _package_json("a", "0.1.0"))
    repo.write("a/index.js", "export const v = 1;\n")
    repo.commit("c1")
    repo.write("a/package.json", _package_json("a", "0.2.0"))
    c2 = repo.commit("c2")
    repo.write("a/index.js", "export const v = 2;\n")
    repo.commit("c3")
    return repo, c2


# ── A42. Git 프로토콜과 SubprocessGit.file_commits / is_shallow ──


def test_git_protocol_declares_file_commits_and_is_shallow() -> None:
    """A42: `Git` 프로토콜에 `file_commits`와 `is_shallow`가 선언되어 있습니다."""
    assert hasattr(Git, "file_commits")
    assert hasattr(Git, "is_shallow")


def test_file_commits_returns_commits_touching_path_newest_first(make_repo: MakeRepo) -> None:
    """A42: 그 파일을 건드린 커밋 sha만 새것부터 돌려줍니다. 다른 파일만 바꾼 커밋은 뺍니다."""
    repo = make_repo()
    repo.write("a/package.json", _package_json("a", "0.1.0"))
    c1 = repo.commit("c1")
    repo.write("a/README.md", "doc\n")
    repo.commit("c2-other-file")
    repo.write("a/package.json", _package_json("a", "0.2.0"))
    c3 = repo.commit("c3")
    repo.write("b/other.txt", "b\n")
    repo.commit("c4-other-dir")
    repo.write("a/package.json", _package_json("a", "0.2.0") + "\n")
    c5 = repo.commit("c5")

    git = _as_baseline_git(open_git(repo.path))
    commits = git.file_commits("a/package.json", 10)

    assert commits == [c5, c3, c1]
    assert all(_SHA40.fullmatch(sha) is not None for sha in commits)


@pytest.mark.parametrize(("limit", "expected_count"), [(1, 1), (2, 2), (10, 5)])
def test_file_commits_respects_limit(make_repo: MakeRepo, limit: int, expected_count: int) -> None:
    """A42: limit 이하의 최신 커밋만 돌려줍니다."""
    repo = make_repo()
    shas: list[str] = []
    for index in range(1, 6):
        repo.write("a/package.json", _package_json("a", f"0.{index}.0"))
        shas.append(repo.commit(f"c{index}"))

    git = _as_baseline_git(open_git(repo.path))
    expected = list(reversed(shas))[:expected_count]

    assert git.file_commits("a/package.json", limit) == expected


def test_file_commits_returns_empty_list_for_missing_or_untracked_path(make_repo: MakeRepo) -> None:
    """A42: 없는 경로나 아직 커밋되지 않은 파일은 빈 목록입니다."""
    repo = make_repo()
    repo.write("a/package.json", _package_json("a", "0.1.0"))
    repo.commit("c1")
    repo.write("untracked/package.json", _package_json("u", "0.1.0"))

    git = _as_baseline_git(open_git(repo.path))

    assert git.file_commits("no/such/file.json", 10) == []
    assert git.file_commits("untracked/package.json", 10) == []


def test_file_commits_includes_commits_merged_from_side_branch(
    make_repo: MakeRepo, git_env: Mapping[str, str]
) -> None:
    """A42: 병합을 제외하지 않고 `--first-parent`를 쓰지 않으므로, 사이드 브랜치에서
    매니페스트를 수정한 뒤 `--no-ff` 머지한 커밋도 이력에 포함됩니다."""
    repo = make_repo()
    repo.write("a/package.json", _package_json("a", "0.1.0"))
    c1 = repo.commit("c1")
    _run_git(repo.path, git_env, "checkout", "-q", "-b", "feature")
    repo.write("a/package.json", _package_json("a", "0.2.0"))
    c_side = repo.commit("c-side")
    _run_git(repo.path, git_env, "checkout", "-q", "-")
    repo.write("other.txt", "main\n")
    repo.commit("c-main")
    _run_git(
        repo.path,
        git_env,
        "-c",
        "commit.gpgsign=false",
        "merge",
        "-q",
        "--no-ff",
        "-m",
        "merge feature",
        "feature",
    )

    git = _as_baseline_git(open_git(repo.path))
    commits = git.file_commits("a/package.json", 10)

    assert c_side in commits
    assert c1 in commits
    assert commits.index(c_side) < commits.index(c1)


def test_file_commits_uses_repo_relative_path_when_repo_is_a_subdirectory(
    make_repo: MakeRepo,
) -> None:
    """A42·A15: `open_git`이 저장소 하위 디렉터리를 받으면 `repo` 기준 상대 경로로 조회합니다."""
    repo = make_repo("nested")
    repo.write("sub/a/package.json", _package_json("a", "0.1.0"))
    c1 = repo.commit("c1")
    repo.write("sub/a/package.json", _package_json("a", "0.2.0"))
    c2 = repo.commit("c2")

    git = _as_baseline_git(open_git(repo.path / "sub"))

    assert git.file_commits("a/package.json", 10) == [c2, c1]
    assert git.file_commits("sub/a/package.json", 10) == []


@pytest.mark.parametrize(
    "bad_path",
    [
        pytest.param("", id="empty"),
        pytest.param("a\nb", id="newline"),
        pytest.param("a\0b", id="nul"),
    ],
)
def test_file_commits_rejects_empty_newline_or_nul_before_calling_git(
    make_repo: MakeRepo, bad_path: str
) -> None:
    """A42·A47: 빈 문자열·개행·NUL은 기존 `_check_path` 규칙대로 git을 부르기 전에 GitError입니다.

    executable을 없는 이름으로 둬서, git을 불렀다면 GitUnavailableError가 나게 합니다.
    (선행 '-' 경로는 A47에 따라 `--` 뒤 경로로 허용합니다.)
    """
    repo = make_repo()
    repo.write("a/package.json", _package_json("a", "0.1.0"))
    repo.commit("c1")
    git = _as_baseline_git(SubprocessGit(repo.path, executable=MISSING_EXECUTABLE))

    with pytest.raises(GitError) as exc_info:
        git.file_commits(bad_path, 10)

    _assert_git_error_not_unavailable(exc_info.value)


def test_file_commits_allows_leading_dash_path_as_pathspec(make_repo: MakeRepo) -> None:
    """A47: 선행 `-` 경로를 거절하지 않고 `--` 뒤 경로로 허용해 커밋 목록 또는 빈 목록을 돌려줍니다."""
    repo = make_repo("dash-path")
    repo.write("-dash/package.json", _package_json("dash", "0.1.0"))
    c1 = repo.commit("c1")
    repo.write("-dash/package.json", _package_json("dash", "0.2.0"))
    c2 = repo.commit("c2")

    git = _as_baseline_git(open_git(repo.path))

    assert git.file_commits("-dash/package.json", 10) == [c2, c1]
    assert git.file_commits("--not-a-git-option.json", 10) == []


def test_file_commits_passes_leading_dash_path_after_double_dash(tmp_path: Path) -> None:
    """A47: 선행 `-` 경로를 넘겨도 GitError 없이 `--` 뒤 인자로 git에 전달합니다."""
    executable, log = _recording_git(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    git = _as_baseline_git(SubprocessGit(repo, executable=executable))

    assert git.file_commits("--output=x", 5) == []

    (log_call,) = _recorded_calls(log)
    assert "--" in log_call
    assert log_call[log_call.index("--") + 1] == "--output=x"


def test_is_shallow_is_false_for_normal_repository(make_repo: MakeRepo) -> None:
    """A42: 일반 저장소에서는 `is_shallow()`가 False입니다."""
    repo = make_repo()
    repo.write("a/package.json", _package_json("a", "0.1.0"))
    repo.commit("c1")

    git = _as_baseline_git(open_git(repo.path))

    assert git.is_shallow() is False


def test_is_shallow_is_true_for_shallow_clone(
    make_repo: MakeRepo, git_env: Mapping[str, str], tmp_path: Path
) -> None:
    """A42: `git clone --depth 1 file://...` 얕은 클론에서는 `is_shallow()`가 True입니다."""
    origin = make_repo("origin")
    origin.write("a/package.json", _package_json("a", "0.1.0"))
    origin.commit("c1")
    origin.write("a/package.json", _package_json("a", "0.2.0"))
    origin.commit("c2")
    shallow = _shallow_clone(origin.path, tmp_path / "shallow", git_env)

    git = _as_baseline_git(open_git(shallow))

    assert git.is_shallow() is True


def _recording_git(tmp_path: Path) -> tuple[str, Path]:
    """호출 인자를 기록하고 `rev-parse`에는 `false`를 출력하는 가짜 git."""
    log = tmp_path / "git-args.log"
    script = tmp_path / "git"
    script.write_text(
        "#!/bin/sh\n"
        '{ printf "%s\\n" "$@"; printf "\\n"; } >> ' + shlex.quote(str(log)) + "\n"
        'case " $* " in *"--is-shallow-repository"*) printf "false\\n" ;; esac\n',
        encoding="utf-8",
    )
    script.chmod(0o755)
    return str(script), log


def _recorded_calls(log: Path) -> list[list[str]]:
    return [block.split("\n") for block in log.read_text(encoding="utf-8").split("\n\n") if block]


def _has_setting(call: Sequence[str], setting: str) -> bool:
    return any(call[i : i + 2] == ["-c", setting] for i in range(len(call) - 1))


def test_file_commits_and_is_shallow_pass_common_git_options(tmp_path: Path) -> None:
    """A42·C7·A15: 새 메서드도 `-C <repo>`, `-c core.quotepath=off`, `-c core.fsmonitor=false`와
    `--` 경로 구분자를 거쳐 git을 부릅니다."""
    executable, log = _recording_git(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    git = _as_baseline_git(SubprocessGit(repo, executable=executable))

    assert git.file_commits("a/package.json", 7) == []
    assert git.is_shallow() is False

    calls = _recorded_calls(log)
    assert len(calls) == 2
    for call in calls:
        assert call[:2] == ["-C", str(repo)]
        assert _has_setting(call, "core.quotepath=off")
        assert _has_setting(call, "core.fsmonitor=false")
    log_call, shallow_call = calls
    assert "--format=%H" in log_call
    assert "--max-count=7" in log_call
    assert "--" in log_call and log_call[log_call.index("--") + 1] == "a/package.json"
    assert "--is-shallow-repository" in shallow_call


def test_no_module_outside_gitq_imports_subprocess() -> None:
    """A42 경계 대조: `scripts/rf/`에서 `subprocess`를 import하는 모듈은 `gitq.py`뿐입니다."""
    offenders: list[str] = []
    for path in sorted(RF_DIR.glob("*.py")):
        if path.name == "gitq.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            imports_sub = (
                isinstance(node, ast.Import) and any(a.name == "subprocess" for a in node.names)
            ) or (isinstance(node, ast.ImportFrom) and node.module == "subprocess")
            if imports_sub:
                offenders.append(path.name)
    assert offenders == []


# ── CLI 시나리오 (tests/test_cli.py 방식, 합성 git 저장소) ──


def test_cli_plan_infers_baseline_without_spec_or_tags_and_emits_row(
    make_repo: MakeRepo,
) -> None:
    """CLI 시나리오 ①: 태그도 명세도 없고 매니페스트 이력(0.1.0 → 0.2.0 → 코드 변경)만 있는
    저장소에서 `plan --repo .`가 baseline을 추정해 행을 내고 `baseline_inferences`가 채워지며
    종료 코드는 3이 아니고 0도 아닌 1입니다."""
    repo, c2 = _repo_with_manifest_history(make_repo, "cli-infer")

    result = _run_cli("plan", "--repo", ".", cwd=repo.path)

    assert result.returncode == 1, _symptom(result)
    document = _json_object(result.stdout)
    assert document["verdict"] == "warn"
    rows = _tables(document, "rows")
    assert [(row["id"], row["kind"], row["from"]) for row in rows] == [("a", "변경", "0.2.0")]
    assert rows[0]["changed_files"] == ["index.js"]
    inferences = _tables(document, "baseline_inferences")
    assert len(inferences) == 1
    assert (inferences[0]["unit"], inferences[0]["baseline"], inferences[0]["source"]) == (
        "a",
        c2,
        "version-commit",
    )
    assert isinstance(inferences[0]["evidence"], str) and inferences[0]["evidence"].strip() != ""
    question_codes = [q["code"] for q in _tables(document, "open_questions")]
    assert "no-baseline" not in question_codes
    assert repo.status_porcelain() == ""


def test_cli_plan_with_levels_for_inferred_baseline_produces_decided_row_and_exits_1(
    make_repo: MakeRepo, tmp_path: Path
) -> None:
    """CLI 시나리오 ①(수준이 정해지는 경우): `--levels`로 수준을 주면 `level-needs-*` 없이
    제안 버전까지 채워지고 종료 코드는 1입니다."""
    repo, c2 = _repo_with_manifest_history(make_repo, "cli-levels")
    levels = tmp_path / "levels.json"
    levels.write_text(
        json.dumps(
            {
                "schema": 1,
                "levels": {"a": {"value": "patch", "basis": "user", "why": "버그 수정"}},
            }
        ),
        encoding="utf-8",
    )

    result = _run_cli("plan", "--repo", ".", "--levels", str(levels), cwd=repo.path)

    assert result.returncode == 1, _symptom(result)
    document = _json_object(result.stdout)
    rows = _tables(document, "rows")
    assert [(row["id"], row["from"], row["to"]) for row in rows] == [("a", "0.2.0", "0.2.1")]
    inferences = _tables(document, "baseline_inferences")
    assert [(item["unit"], item["baseline"], item["source"]) for item in inferences] == [
        ("a", c2, "version-commit")
    ]
    assert repo.status_porcelain() == ""


def test_cli_plan_with_unchanged_unit_after_inferred_baseline_exits_1_for_inference_alone(
    make_repo: MakeRepo, tmp_path: Path
) -> None:
    """A43 CLI: 명세가 있고 변경도 없는 저장소에서 baseline만 추정되면 `no-spec`도 없이
    순수하게 추정만으로 verdict가 warn이고 종료 코드가 1입니다(0이 아님, 3도 아님)."""
    repo = make_repo("cli-unchanged")
    repo.write("a/package.json", _package_json("a", "0.1.0"))
    repo.commit("c1")
    repo.write("a/package.json", _package_json("a", "0.2.0"))
    c2 = repo.commit("c2")
    spec = tmp_path / "release-flow.toml"
    spec.write_text(
        'schema = 1\n\n[project]\nname = "cli-unchanged"\n\n'
        '[[units]]\nid = "a"\npath = "a"\n  [units.version]\n  file = "package.json"\n',
        encoding="utf-8",
    )

    result = _run_cli("plan", "--repo", ".", "--spec", str(spec), cwd=repo.path)

    assert result.returncode == 1, _symptom(result)
    document = _json_object(result.stdout)
    assert document["verdict"] == "warn"
    assert document["rows"] == []
    assert [item["id"] for item in _tables(document, "unchanged")] == ["a"]
    assert [
        (i["unit"], i["baseline"], i["source"]) for i in _tables(document, "baseline_inferences")
    ] == [("a", c2, "version-commit")]
    assert document["open_questions"] == []


def test_cli_plan_with_inferred_baseline_is_byte_identical_across_two_runs(
    make_repo: MakeRepo,
) -> None:
    """A44 결정성: 추정이 있는 같은 저장소에서 `plan --repo .`를 두 번 돌리면
    plan.json stdout이 바이트 단위로 같습니다."""
    repo, _ = _repo_with_manifest_history(make_repo, "cli-det")

    first = _run_cli("plan", "--repo", ".", cwd=repo.path)
    second = _run_cli("plan", "--repo", ".", cwd=repo.path)

    assert first.returncode == 1, _symptom(first)
    assert first.stdout == second.stdout
    assert _tables(_json_object(first.stdout), "baseline_inferences") != []


def test_cli_scan_output_omits_inferred_baseline(make_repo: MakeRepo) -> None:
    """CLI 시나리오 ② & A44: 같은 저장소의 `scan` 출력(`release-flow.toml`)에는
    추정한 baseline 커밋 sha도 `baseline` 키도 없습니다."""
    repo, c2 = _repo_with_manifest_history(make_repo, "cli-scan")

    result = _run_cli("scan", "--repo", ".", cwd=repo.path)

    assert result.returncode == 0, _symptom(result)
    assert "baseline" not in result.stdout
    assert c2 not in result.stdout
    assert c2[:7] not in result.stdout
    parsed = parse_spec(result.stdout)
    assert all(unit.version.baseline is None for unit in parsed.units)
    assert "baseline" not in str(tomllib.loads(result.stdout))
    assert repo.status_porcelain() == ""


def test_cli_plan_on_shallow_clone_asks_no_baseline_with_a45_reason(
    make_repo: MakeRepo, git_env: Mapping[str, str], tmp_path: Path
) -> None:
    """A41·A42·A45 CLI: 실제 얕은 클론(`--depth 1`)에서 이력 끝까지 같은 버전이면
    추정하지 않고 이유가 든 `no-baseline` 질문과 종료 3을 냅니다."""
    origin = make_repo("shallow-origin")
    origin.write("a/package.json", _package_json("a", "0.1.0"))
    origin.commit("c1")
    origin.write("a/package.json", _package_json("a", "0.2.0"))
    origin.commit("c2")
    origin.write("a/index.js", "v2\n")
    origin.commit("c3")
    shallow = _shallow_clone(origin.path, tmp_path / "shallow-work", git_env)

    result = _run_cli("plan", "--repo", ".", cwd=shallow)

    assert result.returncode == 3, _symptom(result)
    document = _json_object(result.stdout)
    assert _tables(document, "baseline_inferences") == []
    no_baseline = [
        q
        for q in _tables(document, "open_questions")
        if q["code"] == "no-baseline" and q["unit"] == "a"
    ]
    assert len(no_baseline) == 1
    message = str(no_baseline[0]["message"])
    prefix = f"a에 baseline이 없어 변경을 비교할 수 없습니다 {_NO_BASELINE_SUFFIX}"
    assert message.startswith(prefix), message
    assert message.endswith(")"), message
    assert message.removeprefix(prefix).removesuffix(")").strip() != ""
