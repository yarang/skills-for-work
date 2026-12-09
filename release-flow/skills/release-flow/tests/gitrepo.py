"""임시 git 저장소 픽스처 도우미 (테스트 코드, 설계서 인수 조건 행 2).

네트워크를 쓰지 않고 `tmp_path` 안에 저장소를 만듭니다. `HOME`을 tmp로
바꾸고 `GIT_AUTHOR_*`·`GIT_COMMITTER_*`를 고정하며, 커밋과 태그는
`commit.gpgsign=false`·`tag.gpgsign=false`로 만듭니다. 시각도 고정합니다.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path

import pytest

_STAMP = "2026-12-09T00:00:00+00:00"
_AUTHOR = {
    "GIT_AUTHOR_NAME": "release-flow tester",
    "GIT_AUTHOR_EMAIL": "tester@example.com",
    "GIT_COMMITTER_NAME": "release-flow tester",
    "GIT_COMMITTER_EMAIL": "tester@example.com",
    "GIT_AUTHOR_DATE": _STAMP,
    "GIT_COMMITTER_DATE": _STAMP,
}
_TIMEOUT_SECONDS = 60


class GitRepo:
    """테스트용 임시 git 저장소. 모든 명령은 리스트로 넘기고 환경은 격리되어 있습니다."""

    def __init__(self, root: Path, env: Mapping[str, str]) -> None:
        self.path = root
        self._env = dict(env)
        self._git("init", "-q")

    def write(self, rel: str, content: str) -> Path:
        """저장소 기준 상대 경로에 UTF-8 파일을 씁니다. 디렉터리는 만들어 둡니다."""
        target = self.path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return target

    def delete(self, rel: str) -> None:
        """저장소 기준 상대 경로의 파일을 지웁니다."""
        (self.path / rel).unlink()

    def commit(self, message: str = "commit") -> str:
        """추가·수정·삭제를 모두 stage에 올려 커밋하고 HEAD sha를 돌려줍니다."""
        self._git("add", "-A")
        self._git("-c", "commit.gpgsign=false", "commit", "-q", "-m", message)
        return self.head()

    def tag(self, name: str) -> None:
        """가벼운 태그를 답니다."""
        self._git("-c", "tag.gpgsign=false", "tag", name)

    def head(self) -> str:
        """HEAD 커밋 sha."""
        return self._git("rev-parse", "HEAD").strip()

    def status_porcelain(self) -> str:
        """`git status --porcelain` 출력. 비어 있으면 작업 트리가 깨끗합니다."""
        return self._git("status", "--porcelain")

    def _git(self, *args: str) -> str:
        result = subprocess.run(
            ["git", *args],
            cwd=self.path,
            env=self._env,
            check=True,
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_SECONDS,
        )
        return result.stdout


@pytest.fixture
def git_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Mapping[str, str]]:
    """HOME을 tmp로 바꾸고 git 작성자·시각을 고정한 환경. 현재 프로세스에도 적용합니다.

    현재 프로세스의 HOME도 바꾸는 이유는 SubprocessGit이 상속받은 환경으로 git을
    부르기 때문입니다. 시스템·전역 gitconfig는 읽지 않습니다.
    """
    home = tmp_path / "home"
    home.mkdir()
    env = {
        **os.environ,
        "HOME": str(home),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        **_AUTHOR,
    }
    for name in ("HOME", "GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_GLOBAL"):
        monkeypatch.setenv(name, env[name])
    yield env


@pytest.fixture
def make_repo(git_env: Mapping[str, str]) -> Iterator[Callable[..., GitRepo]]:
    """`make_repo("name")`으로 tmp_path 안에 격리된 빈 저장소를 만듭니다.

    테스트 모듈은 이 fixture를 import하지 않고 `pytest_plugins = ["gitrepo"]`로
    등록합니다. 테스트가 `from gitrepo import ...`로 가져오면 mypy가
    `[tool.mypy]`의 `mypy_path`(`scripts`)에 없는 모듈이라며 실패하기 때문입니다.
    """
    base = Path(git_env["HOME"]).parent

    def _make(name: str = "repo") -> GitRepo:
        root = base / name
        root.mkdir()
        return GitRepo(root, git_env)

    yield _make
