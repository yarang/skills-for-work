"""rf.gitq 인수 테스트 (설계서 C7, 인수 조건 행 2).

임시 저장소는 tests/gitrepo.py 도우미가 만듭니다. 이 파일은 `gitrepo`를 import하지
않고 `pytest_plugins`로만 등록하는데, 둘 다 이유가 있습니다.

- conftest.py는 이 행의 파일 목록 밖입니다. 테스트 모듈 수준의 `pytest_plugins`가
  그 자리를 대신합니다. fixture를 `from gitrepo import ...`로 가져오면 ruff가
  미사용 import(F401)와 이름 재정의(F811)로 잡습니다.
- `[tool.mypy]`는 `mypy_path = "scripts"`와 `explicit_package_bases = true`이므로
  mypy는 `tests/gitrepo.py`를 모듈 `gitrepo`로 찾지 못합니다. 그래서 저장소
  도우미의 타입은 이 파일 안의 작은 Protocol(쓰는 멤버만)로 적습니다.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

import pytest
from rf.errors import GitError, GitUnavailableError
from rf.gitq import Git, SubprocessGit, open_git

pytest_plugins = ["gitrepo"]

_HEAD_SHA = re.compile(r"[0-9a-f]{40}")
MISSING_EXECUTABLE = "git-does-not-exist"


class Repo(Protocol):
    """gitrepo.GitRepo 중 이 파일이 쓰는 멤버만."""

    path: Path

    def write(self, rel: str, content: str) -> Path: ...

    def delete(self, rel: str) -> None: ...

    def commit(self, message: str = "commit") -> str: ...

    def tag(self, name: str) -> None: ...

    def head(self) -> str: ...


MakeRepo = Callable[..., Repo]
"""`make_repo("name")` → 격리된 빈 저장소."""


def _assert_git_error_not_unavailable(exc: BaseException) -> None:
    """GitError이되 GitUnavailableError는 아닙니다.

    GitUnavailableError는 GitError를 상속하므로 pytest.raises(GitError)만으로는
    둘이 구별되지 않습니다. executable이 없는 이름인데 GitUnavailableError가
    아니라면 git을 부르지 않았다는 뜻입니다.
    """
    assert isinstance(exc, GitError)
    assert not isinstance(exc, GitUnavailableError)


def _committed(make_repo: MakeRepo) -> Repo:
    """파일 하나를 커밋한 저장소."""
    repo = make_repo()
    repo.write("a/one.txt", "1\n")
    repo.commit("c1")
    return repo


# ── SubprocessGit.head: 40자 16진수 ──


def test_head_is_40_hex_digits(make_repo: MakeRepo) -> None:
    repo = _committed(make_repo)
    repo.write("a/two.txt", "2\n")  # 변경 사항이 있어야 두 번째 커밋이 만들어집니다.
    expected = repo.commit("c2")
    head = open_git(repo.path).head()
    assert _HEAD_SHA.fullmatch(head) is not None
    assert head == expected


# ── SubprocessGit.tags: 정렬 ──


def test_tags_are_sorted(make_repo: MakeRepo) -> None:
    repo = _committed(make_repo)
    # 의도적으로 정렬 순서가 아닌 순서로 답니다.
    for name in ("zeta", "alpha", "mid-v2", "mid-v10"):
        repo.tag(name)
    assert open_git(repo.path).tags() == ["alpha", "mid-v10", "mid-v2", "zeta"]


def test_tags_is_empty_when_no_tags(make_repo: MakeRepo) -> None:
    repo = _committed(make_repo)
    assert open_git(repo.path).tags() == []


# ── SubprocessGit.changed_files: path 아래 바뀐 파일만, 저장소 기준 posix, 정렬 ──


def test_changed_files_returns_only_files_under_path_as_repo_relative_posix(
    make_repo: MakeRepo,
) -> None:
    repo = make_repo()
    repo.write("a/one.txt", "1\n")
    repo.write("a/sub/two.txt", "2\n")
    repo.write("b/three.txt", "3\n")
    repo.commit("c1")
    repo.tag("v1")
    repo.write("a/zeta.txt", "added\n")  # 추가
    repo.write("a/one.txt", "changed\n")  # 수정
    repo.delete("a/sub/two.txt")  # 삭제
    repo.write("b/three.txt", "changed\n")  # path 밖
    repo.commit("c2")
    git = open_git(repo.path)
    assert git.changed_files("v1", "a") == ["a/one.txt", "a/sub/two.txt", "a/zeta.txt"]


def test_changed_files_is_empty_when_nothing_under_path_changed(make_repo: MakeRepo) -> None:
    repo = make_repo()
    repo.write("a/one.txt", "1\n")
    repo.write("b/one.txt", "1\n")
    repo.commit("c1")
    repo.tag("v1")
    repo.write("b/one.txt", "2\n")
    repo.commit("c2")
    git = open_git(repo.path)
    assert git.changed_files("v1", "a") == []
    assert git.changed_files("v1", "b") == ["b/one.txt"]


def test_changed_files_reports_rename_as_delete_and_add(make_repo: MakeRepo) -> None:
    # 계약의 --no-renames: 이름 바꿈은 두 파일로 나옵니다.
    repo = make_repo()
    repo.write("a/old.txt", "1\n")
    repo.commit("c1")
    repo.tag("v1")
    (repo.path / "a" / "old.txt").rename(repo.path / "a" / "new.txt")
    repo.commit("c2")
    assert open_git(repo.path).changed_files("v1", "a") == ["a/new.txt", "a/old.txt"]


def test_changed_files_returns_unicode_path_unescaped(make_repo: MakeRepo) -> None:
    # 모든 호출에 core.quotepath=off를 붙입니다. 이스케이프된 경로가 나오면 안 됩니다.
    repo = make_repo()
    repo.write("a/한글 파일.txt", "1\n")
    repo.commit("c1")
    repo.tag("v1")
    repo.write("a/한글 파일.txt", "2\n")
    repo.commit("c2")
    assert open_git(repo.path).changed_files("v1", "a") == ["a/한글 파일.txt"]


# ── SubprocessGit.show: 없는 파일은 None ──


def test_show_returns_none_for_missing_file(make_repo: MakeRepo) -> None:
    repo = _committed(make_repo)
    git = open_git(repo.path)
    assert git.show("HEAD", "nope.txt") is None
    assert git.show("HEAD", "a/two.txt") is None


def test_show_returns_file_content_at_rev(make_repo: MakeRepo) -> None:
    repo = make_repo()
    repo.write("a/one.txt", "first\n")
    repo.commit("c1")
    repo.tag("v1")
    repo.write("a/one.txt", "second\n")
    repo.commit("c2")
    git = open_git(repo.path)
    assert git.show("v1", "a/one.txt") == "first\n"
    assert git.show("HEAD", "a/one.txt") == "second\n"
    assert git.show(git.head(), "a/one.txt") == "second\n"


# ── SubprocessGit.rev_exists (계약 C7의 Protocol 메서드) ──


def test_rev_exists_is_true_for_commit_sha_and_tag_and_false_otherwise(
    make_repo: MakeRepo,
) -> None:
    repo = _committed(make_repo)
    sha = repo.head()
    repo.tag("v1")
    git = open_git(repo.path)
    assert git.rev_exists(sha) is True
    assert git.rev_exists("v1") is True
    assert git.rev_exists("HEAD") is True
    assert git.rev_exists("0" * 40) is False
    assert git.rev_exists("no-such-rev") is False


# ── 인수 조건: "-"로 시작하는 rev는 git을 부르기 전에 GitError로 거절 ──


def test_changed_files_rejects_rev_starting_with_dash_before_calling_git(
    make_repo: MakeRepo,
) -> None:
    # git에 "--output=x"가 넘어가면 git은 오류 대신 저장소에 x 파일을 만듭니다.
    # executable을 없는 이름으로 둬서, git을 부르면 GitUnavailableError가 나게 합니다.
    repo = _committed(make_repo)
    git = SubprocessGit(repo.path, executable=MISSING_EXECUTABLE)
    with pytest.raises(GitError) as exc_info:
        git.changed_files("--output=x", "a")
    _assert_git_error_not_unavailable(exc_info.value)
    assert not (repo.path / "x").exists()


@pytest.mark.parametrize(
    "call",
    [
        lambda git: git.rev_exists("--verify"),
        lambda git: git.show("--output=x", "a/one.txt"),
    ],
    ids=["rev_exists", "show"],
)
def test_every_method_rejects_rev_starting_with_dash_before_calling_git(
    make_repo: MakeRepo, call: Callable[[Git], object]
) -> None:
    # 거절 규칙은 rev를 받는 모든 메서드에 적용됩니다.
    repo = _committed(make_repo)
    git = SubprocessGit(repo.path, executable=MISSING_EXECUTABLE)
    with pytest.raises(GitError) as exc_info:
        call(git)
    _assert_git_error_not_unavailable(exc_info.value)


@pytest.mark.parametrize(
    "call",
    [
        lambda git: git.changed_files("HEAD\n", "a"),
        lambda git: git.changed_files("HEAD", "a\nb"),
        lambda git: git.changed_files("rev\0x", "a"),
        lambda git: git.changed_files("HEAD", "a\0b"),
        lambda git: git.rev_exists("a\nb"),
        lambda git: git.rev_exists("a\0b"),
        lambda git: git.show("rev\n", "a"),
        lambda git: git.show("rev\0x", "a"),
        lambda git: git.show("HEAD", "a\nb"),
        lambda git: git.show("HEAD", "a\0b"),
    ],
    ids=[
        "changed_files-newline-in-rev",
        "changed_files-newline-in-path",
        "changed_files-nul-in-rev",
        "changed_files-nul-in-path",
        "rev_exists-newline",
        "rev_exists-nul",
        "show-newline-in-rev",
        "show-nul-in-rev",
        "show-newline-in-file",
        "show-nul-in-file",
    ],
)
def test_every_method_rejects_newline_or_nul_before_calling_git(
    make_repo: MakeRepo, call: Callable[[Git], object]
) -> None:
    repo = _committed(make_repo)
    git = SubprocessGit(repo.path, executable=MISSING_EXECUTABLE)
    with pytest.raises(GitError) as exc_info:
        call(git)
    _assert_git_error_not_unavailable(exc_info.value)


def test_missing_executable_raises_git_unavailable_when_git_is_called(
    make_repo: MakeRepo,
) -> None:
    # git 실행 파일이 없으면 GitUnavailableError입니다(C2). 대조용: 위 테스트들의
    # GitError가 "부르지 않았다"는 뜻임을 뒷받침합니다.
    repo = _committed(make_repo)
    git = SubprocessGit(repo.path, executable=MISSING_EXECUTABLE)
    with pytest.raises(GitUnavailableError):
        git.head()


# ── 인수 조건: open_git은 저장소가 아닌 디렉터리·없는 executable에서 GitUnavailableError ──


def test_open_git_rejects_directory_that_is_not_a_repository(tmp_path: Path) -> None:
    plain = tmp_path / "not-a-repo"
    plain.mkdir()
    with pytest.raises(GitUnavailableError):
        open_git(plain)


def test_open_git_rejects_missing_executable(make_repo: MakeRepo) -> None:
    repo = _committed(make_repo)
    with pytest.raises(GitUnavailableError):
        open_git(repo.path, executable=MISSING_EXECUTABLE)


def test_open_git_returns_working_git_for_repository(make_repo: MakeRepo) -> None:
    repo = _committed(make_repo)
    git: Git = open_git(repo.path)
    assert git.head() == repo.head()
    assert git.rev_exists(repo.head()) is True


def test_subprocess_git_satisfies_the_git_protocol(make_repo: MakeRepo) -> None:
    repo = _committed(make_repo)
    repo.tag("v1")
    git: Git = SubprocessGit(repo.path)
    assert _HEAD_SHA.fullmatch(git.head()) is not None
    assert git.tags() == ["v1"]
    assert git.changed_files("v1", "a") == []
    assert git.show("HEAD", "nope.txt") is None
