"""git 호출 (설계서 C7). git 호출은 이 모듈에만 둡니다.

명령은 리스트로 넘기고 `shell=True`를 쓰지 않습니다. 모든 호출에
`-C <repo>`, `-c core.quotepath=off`, `-c core.fsmonitor=false`를 붙이고 `timeout=60`을 겁니다.
`core.fsmonitor=false`는 사용자 저장소의 fsmonitor 설정(훅 경로)이 실행되는 일을 막습니다.
`-`로 시작하거나 NUL·개행이 든 rev·path는 git을 부르기 전에 `GitError`로 거절합니다.

git은 경로를 저장소 루트 기준으로 돌려주고 `show <rev>:<경로>`도 루트 기준으로 읽습니다.
`repo`가 루트의 하위 디렉터리이면 그 차이를 이 모듈에서만 맞추고, 나머지 모듈은 언제나
`repo` 기준 경로를 씁니다.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Protocol

from rf.errors import GitError, GitUnavailableError

_TIMEOUT_SECONDS = 60
_COMMON_OPTIONS = ("-c", "core.quotepath=off", "-c", "core.fsmonitor=false")
_FORBIDDEN_CHARS = ("\0", "\n")
_REV_NOT_FOUND = 1
_ROOT = "."
_COMMIT_SUFFIX = "^{commit}"
_COMMIT_SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


class Git(Protocol):
    """scan·impact가 쓰는 메서드만 담은 계약. 경로는 모두 `repo` 기준입니다."""

    def head(self) -> str:
        """HEAD 커밋 sha. HEAD가 가리키는 커밋이 없으면(커밋이 없는 저장소) GitError입니다."""
        ...

    def tags(self) -> list[str]:
        """정렬된 태그 목록."""
        ...

    def rev_exists(self, rev: str) -> bool: ...

    def changed_files(self, base: str, path: str) -> list[str]:
        """repo 기준 posix, 정렬, base..HEAD."""
        ...

    def show(self, rev: str, file: str) -> str | None:
        """그 rev에 파일이 없으면 None."""
        ...

    def has_path(self, rev: str, path: str) -> bool:
        """그 rev의 트리에 path 아래 추적 파일이 하나라도 있으면 True. 루트 "."는 언제나 True."""
        ...

    def file_commits(self, path: str, limit: int) -> list[str]:
        """그 파일을 건드린 커밋 sha 목록(새것부터, 최대 limit개)."""
        ...

    def is_shallow(self) -> bool:
        """얕은 저장소이면 True."""
        ...


class SubprocessGit:
    """Git 구현. 명령은 리스트로 넘기고 shell=True를 쓰지 않습니다.

    생성자는 git을 부르지 않습니다. `repo`가 저장소 루트의 하위 디렉터리일 때만 쓰는
    접두사는 처음 필요할 때 한 번만 묻습니다.
    """

    def __init__(self, repo: Path, executable: str = "git") -> None:
        self._repo = repo
        self._executable = executable
        self._prefix: str | None = None  # None은 아직 묻지 않았다는 뜻입니다.

    def head(self) -> str:
        return self._run("rev-parse", "HEAD").strip()

    def tags(self) -> list[str]:
        return sorted(_lines(self._run("tag", "--list")))

    def rev_exists(self, rev: str) -> bool:
        _check_rev(rev)
        result = self._execute("rev-parse", "--verify", "--quiet", rev + _COMMIT_SUFFIX)
        if result.returncode == 0:
            return True
        if result.returncode == _REV_NOT_FOUND:
            return False
        raise _failed(self._executable, result, "rev-parse", "--verify", rev)

    def changed_files(self, base: str, path: str) -> list[str]:
        _check_rev(base)
        _check_path(path)
        output = self._run(
            "diff",
            "--name-only",
            "--no-renames",
            "--no-ext-diff",
            base,
            "HEAD",
            "--",
            path,
        )
        prefix = self._prefix_below_root()
        return sorted(file.removeprefix(prefix) for file in _lines(output))

    def show(self, rev: str, file: str) -> str | None:
        _check_rev(rev)
        _check_path(file)
        blob = f"{rev}:{self._prefix_below_root()}{file}"
        result = self._execute("show", blob)
        if result.returncode == 0:
            return result.stdout
        if not self.rev_exists(rev):
            raise _failed(self._executable, result, "show", blob)
        return None

    def has_path(self, rev: str, path: str) -> bool:
        """그 rev의 트리에 path 아래 추적 파일이 있으면 True (A30). 작업 트리는 보지 않습니다.

        pathspec은 `changed_files`와 같이 `-C <repo>` 디렉터리 기준으로 해석되므로 접두사를
        붙이지 않습니다. 루트 "."는 언제나 True이므로 git을 부르지 않습니다.
        """
        _check_rev(rev)
        _check_path(path)
        if path == _ROOT:
            return True
        output = self._run("ls-tree", "-r", "--name-only", rev, "--", path)
        return bool(_lines(output))

    def file_commits(self, path: str, limit: int) -> list[str]:
        """그 파일을 건드린 커밋 sha를 새것부터 최대 limit개 돌려줍니다 (A42·A47·A54)."""
        _check_path(path)
        if limit <= 0:
            return []
        args = (
            "log",
            "--no-show-signature",
            "--no-color",
            "--format=%H",
            f"--max-count={limit}",
            "--",
            path,
        )
        result = self._execute(*args)
        if result.returncode == 0:
            return _commit_shas(result.stdout)
        if not self.rev_exists("HEAD"):
            return []
        raise _failed(self._executable, result, *args)

    def is_shallow(self) -> bool:
        """얕은 저장소이면 True입니다 (A42)."""
        return self._run("rev-parse", "--is-shallow-repository").strip() == "true"

    def _prefix_below_root(self) -> str:
        """repo가 저장소 루트 아래일 때 git 경로에 붙는 접두사(예: "sub/"). 루트면 빈 문자열.

        인자 검증 뒤에만 불립니다. git을 못 찾으면 GitUnavailableError입니다.
        """
        if self._prefix is None:
            self._prefix = self._run("rev-parse", "--show-prefix").removesuffix("\n")
        return self._prefix

    def _execute(self, *args: str) -> subprocess.CompletedProcess[str]:
        return _git(self._executable, self._repo, *args)

    def _run(self, *args: str) -> str:
        result = self._execute(*args)
        if result.returncode != 0:
            raise _failed(self._executable, result, *args)
        return result.stdout


def open_git(repo: Path, executable: str = "git") -> Git:
    """저장소가 아니거나 git이 없으면 GitUnavailableError."""
    git = SubprocessGit(repo, executable)
    result = _git(executable, repo, "rev-parse", "--git-dir")
    if result.returncode != 0:
        raise GitUnavailableError(f"git 저장소가 아닙니다: {repo} ({_stderr(result)})")
    return git


# ── subprocess 호출 ──


def _git(executable: str, repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """git을 한 번 부릅니다. 못 찾으면 GitUnavailableError, 시간 초과면 GitError."""
    command = [executable, "-C", str(repo), *_COMMON_OPTIONS, *args]
    try:
        return subprocess.run(
            command,
            capture_output=True,
            timeout=_TIMEOUT_SECONDS,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except subprocess.TimeoutExpired as e:
        raise GitError(f"git {args[0]}이(가) {_TIMEOUT_SECONDS}초 안에 끝나지 않았습니다") from e
    except OSError as e:
        raise GitUnavailableError(f"git을 실행할 수 없습니다: {executable!r} ({e})") from e


def _failed(executable: str, result: subprocess.CompletedProcess[str], *args: str) -> GitError:
    detail = _stderr(result) or f"종료 코드 {result.returncode}"
    return GitError(f"git {' '.join(args)} 실패({executable}): {detail}")


def _stderr(result: subprocess.CompletedProcess[str]) -> str:
    return result.stderr.strip()


# ── 인자 검증 ──


def _check_rev(rev: str) -> None:
    """빈 값, '-'로 시작하는 값, NUL·개행이 든 값은 옵션 주입·인자 분할로 이어지므로 거절합니다."""
    _check_path(rev)
    if rev.startswith("-"):
        raise GitError(f"rev는 '-'로 시작할 수 없습니다: {rev!r}")


def _check_path(path: str) -> None:
    """빈 값이나 NUL·개행이 든 값을 거절합니다. 개행은 한 줄짜리 출력을 쪼갭니다."""
    if not path:
        raise GitError("git 인자가 비어 있습니다")
    for char in _FORBIDDEN_CHARS:
        if char in path:
            raise GitError(f"git 인자에 NUL이나 개행을 쓸 수 없습니다: {path!r}")


def _lines(text: str) -> list[str]:
    """git의 한 줄짜리 출력을 줄로 나눕니다. 유니코드 줄 구분자(U+2028 등)는 경로의 일부입니다."""
    return [line for line in text.split("\n") if line]


def _commit_shas(output: str) -> list[str]:
    """git log --format=%H 출력이 40·64자리 소문자 16진 sha 줄뿐인지 검증합니다 (A54)."""
    if not output:
        return []
    shas = output.removesuffix("\n").split("\n")
    for line in shas:
        if _COMMIT_SHA.fullmatch(line) is None:
            raise GitError(f"git log 출력에 커밋 sha가 아닌 줄이 섞여 있습니다: {line!r}")
    return shas
