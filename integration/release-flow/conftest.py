"""release-flow 통합 테스트 픽스처 (설계서 「통합 인수 조건」).

`integration/release-flow/`는 어느 행 디렉터리 밖에 있고, 테스트는 `rf`를 import하지
않고 CLI(`release-flow/skills/release-flow/scripts/release_flow.py`)만 subprocess로
부릅니다. 임시 git 저장소는 `HOME`을 tmp로 바꾸고 `GIT_AUTHOR_*`·`GIT_COMMITTER_*`,
`commit.gpgsign=false`를 지정해 만듭니다(행 디렉터리의 `tests/gitrepo.py`와 같은
격리 규칙이지만 import하지 않고 여기에 새로 둡니다).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SKILL_DIR = REPO_ROOT / "release-flow" / "skills" / "release-flow"
SCRIPT = SKILL_DIR / "scripts" / "release_flow.py"
TEMPLATE = SKILL_DIR / "templates" / "release-flow.toml"
SPEC_NAME = "release-flow.toml"

_STAMP = "2026-12-09T00:00:00+00:00"
_TIMEOUT_SECONDS = 60
_AUTHOR = {
    "GIT_AUTHOR_NAME": "release-flow integration tester",
    "GIT_AUTHOR_EMAIL": "tester@example.com",
    "GIT_COMMITTER_NAME": "release-flow integration tester",
    "GIT_COMMITTER_EMAIL": "tester@example.com",
    "GIT_AUTHOR_DATE": _STAMP,
    "GIT_COMMITTER_DATE": _STAMP,
}
_PLUGIN_MANIFEST = '  file = ".claude-plugin/plugin.json"\n'
_SHARED_CONTRACT = '  [units.contract]\n  public = ["skills/*/SKILL.md"]\n'


# ── 격리된 git 환경과 저장소 ──


@pytest.fixture
def git_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Mapping[str, str]]:
    """HOME을 tmp로 바꾸고 git 작성자·시각을 고정한 환경. 시스템·전역 gitconfig는 읽지 않습니다.

    현재 프로세스의 환경도 바꿉니다. CLI 자식 프로세스가 그 안에서 git을 부르므로
    상속받은 환경이 격리되어 있어야 합니다.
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


class GitRepo:
    """테스트용 임시 git 저장소. 명령은 모두 리스트로 넘기고 환경은 격리되어 있습니다."""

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
        """추가·수정·삭제를 모두 stage에 올려 커밋하고 HEAD sha를 돌려줍니다. 서명하지 않습니다."""
        self._git("add", "-A")
        self._git("-c", "commit.gpgsign=false", "commit", "-q", "-m", message)
        return self.head()

    def tag(self, name: str) -> None:
        """가벼운 태그를 답니다. 서명하지 않습니다."""
        self._git("-c", "tag.gpgsign=false", "tag", name)

    def head(self) -> str:
        """HEAD 커밋 sha."""
        return self._git("rev-parse", "HEAD").strip()

    def status(self, *flags: str) -> str:
        """`git status <flags>` 출력. 비어 있으면 바뀐 것이 없습니다."""
        return self._git("status", *flags)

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


MakeRepo = Callable[..., GitRepo]
"""`make_repo("name")` → tmp_path 안에 격리된 빈 저장소."""


@pytest.fixture
def make_repo(git_env: Mapping[str, str]) -> Iterator[MakeRepo]:
    """`make_repo("name")`으로 격리된 빈 git 저장소를 만듭니다."""
    base = Path(git_env["HOME"]).parent

    def _make(name: str = "repo") -> GitRepo:
        root = base / name
        root.mkdir()
        return GitRepo(root, git_env)

    yield _make


def remove_spec(repo: GitRepo) -> None:
    """명세를 지우고 커밋합니다(명세 없는 `two-units`). 루트 파일이라 단위 변경은 아닙니다."""
    repo.delete(SPEC_NAME)
    repo.commit("remove release-flow.toml")


def copy_without_git(repo: GitRepo, workdir: Path) -> Path:
    """`.git` 없이 복사한 픽스처(I11의 종료 3 사례). 저장소 밖 workdir에 둡니다."""
    copy = workdir / "no-git"
    shutil.copytree(repo.path, copy, ignore=shutil.ignore_patterns(".git"))
    return copy


# ── 명세와 levels 입력 ──


def plugin_json(name: str, version: str) -> str:
    """버전 키가 있는 매니페스트 내용. plugin.json과 package.json이 같은 꼴입니다."""
    return json.dumps({"name": name, "version": version}, indent=2) + "\n"


def unit_block(
    unit_id: str, path: str, *, version_lines: str = _PLUGIN_MANIFEST, body: str = ""
) -> str:
    """`[[units]]` 표 조각. body는 단위 표 안(version 앞)에 이어 붙이는 줄(계약·의존)."""
    return (
        f'[[units]]\nid = "{unit_id}"\npath = "{path}"\n\n{body}  [units.version]\n{version_lines}'
    )


def shared_depends_on(unit_id: str, range_text: str) -> str:
    """shared가 다른 단위에 implicit 의존한다는 `[[units.depends_on]]` 조각."""
    return (
        f'  [[units.depends_on]]\n  unit = "{unit_id}"\n'
        f'  range = "{range_text}"\n  via = "implicit"\n'
    )


def two_units_spec(
    *,
    ws_range: str = ">=0.2.0 <0.3",
    shared_version_lines: str = _PLUGIN_MANIFEST,
    shared_body: str = _SHARED_CONTRACT,
    extra_units: str = "",
) -> str:
    """기본 픽스처 `two-units`의 명세. 인자로 I4·I5·I7·I9·I10이 쓰는 변형을 만듭니다.

    - shared(id shared, path shared): `contract.public = ["skills/*/SKILL.md"]`
    - ws(id work-standards, path developer): shared에 implicit 의존
    """
    shared = unit_block("shared", "shared", version_lines=shared_version_lines, body=shared_body)
    ws = unit_block(
        "work-standards",
        "developer",
        body=shared_depends_on("shared", ws_range),
    )
    return f'schema = 1\n\n[project]\nname = "skills-for-work"\n\n{shared}\n\n{ws}\n{extra_units}'


TWO_UNITS_SPEC = two_units_spec()
WS_RANGE_WIDE_SPEC = two_units_spec(ws_range=">=0.2.0 <0.4")
SHARED_AUTHORED_STALE_SPEC = two_units_spec(
    shared_version_lines=f'{_PLUGIN_MANIFEST}  current = "0.0.9"\n'
)
MUTUAL_SPEC = two_units_spec(
    shared_body=f"{_SHARED_CONTRACT}{shared_depends_on('work-standards', '>=0.2.0')}"
)
NESTED_UNIT_SPEC = two_units_spec(extra_units=f"\n{unit_block('sub', 'developer/sub')}\n")
PLANNED_WITH_MANIFEST_SPEC = two_units_spec(
    extra_units=(
        '\n[[units]]\nid = "newpkg"\npath = "newpkg"\nstatus = "planned"\n\n'
        '  [units.version]\n  file = "package.json"\n'
    )
)

LEVELS_SHARED_MINOR = (
    '{"schema": 1, "levels": {"shared": '
    '{"value": "minor", "basis": "estimate", "why": "SKILL.md 공개 절차 추가"}}}'
)
LEVELS_SHARED_MAJOR = (
    '{"schema": 1, "levels": {"shared": '
    '{"value": "major", "basis": "estimate", "why": "공개 절차의 호환성이 깨짐"}}}'
)
DUPLICATE_ID_SPEC = (
    'schema = 1\n\n[project]\nname = "skills-for-work"\n\n'
    f"{unit_block('shared', 'shared')}\n\n{unit_block('shared', 'developer')}"
)
# 신규 모드(I13): planned 단위 둘, 의존 범위는 `default_range("0.1.0")`의 값입니다(C4).
DEFAULT_RANGE = ">=0.1.0 <0.2"
NEW_PROJECT_SPEC = (
    'schema = 1\n\n[project]\nname = "new-project"\n\n'
    '[[units]]\nid = "alpha"\npath = "alpha"\nstatus = "planned"\nwhy = "따로 배포된다"\n\n'
    '  [units.version]\n  file = "package.json"\n\n'
    '[[units]]\nid = "beta"\npath = "beta"\nstatus = "planned"\nwhy = "따로 버전이 올라간다"\n\n'
    '  [units.version]\n  file = "package.json"\n\n'
    f'  [[units.depends_on]]\n  unit = "alpha"\n  range = "{DEFAULT_RANGE}"\n  via = "implicit"\n'
)


# ── 기본 픽스처 two-units ──


@pytest.fixture
def clean_repo(make_repo: MakeRepo) -> GitRepo:
    """태그 뒤 변경이 없는 `two-units`: shared 0.2.2, work-standards(developer) 0.6.0.

    매니페스트 둘과 `release-flow.toml`을 한 커밋에 담고 태그 `shared-v0.2.2`·
    `work-standards-v0.6.0`을 답니다. 이 상태가 I11의 종료 코드 0 사례입니다.
    """
    repo = make_repo("two-units")
    repo.write("shared/.claude-plugin/plugin.json", plugin_json("shared", "0.2.2"))
    repo.write("developer/.claude-plugin/plugin.json", plugin_json("work-standards", "0.6.0"))
    repo.write(SPEC_NAME, TWO_UNITS_SPEC)
    repo.commit("c1")
    repo.tag("shared-v0.2.2")
    repo.tag("work-standards-v0.6.0")
    return repo


@pytest.fixture
def two_units(clean_repo: GitRepo) -> GitRepo:
    """기본 픽스처 `two-units`: 태그 뒤 `shared/skills/x/SKILL.md`를 추가한 커밋 1개."""
    clean_repo.write("shared/skills/x/SKILL.md", "---\nname: x\n---\nbody\n")
    clean_repo.commit("c2")
    return clean_repo


@pytest.fixture
def no_spec_repo(two_units: GitRepo) -> GitRepo:
    """`release-flow.toml`을 지운 `two-units`(I12·I14)."""
    remove_spec(two_units)
    return two_units


@pytest.fixture
def workdir(tmp_path: Path) -> Path:
    """저장소 밖 임시 디렉터리. levels.json·plan.json 같은 중간 파일을 두는 곳입니다."""
    folder = tmp_path / "work"
    folder.mkdir()
    return folder


# ── CLI 호출과 출력 읽기 ──


def run_cli(*args: str, cwd: Path, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    """`[sys.executable, SCRIPT, *args]`를 cwd에서 subprocess로 돌립니다.

    테스트 환경(`uv run --frozen pytest`)에 의존성이 설치되어 있으므로
    `sys.executable`로 직접 부릅니다. I15(test_uv_script_smoke)만 `uv run --script`로 부릅니다.
    """
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=cwd,
        input=stdin,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=_TIMEOUT_SECONDS,
    )


@dataclass(frozen=True)
class Piped:
    """두 CLI를 파이프로 이은 결과. `first`가 producer, `second`가 consumer의 종료 코드입니다."""

    first: int
    second: int
    stdout: str
    stderr: str


def pipe_cli(producer: Sequence[str], consumer: Sequence[str], *, cwd: Path) -> Piped:
    """producer의 stdout을 consumer의 stdin으로 넘깁니다(셸의 `a | b`와 같습니다)."""
    with subprocess.Popen(
        [sys.executable, str(SCRIPT), *producer],
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        errors="replace",
    ) as head:
        assert head.stdout is not None
        assert head.stderr is not None
        with subprocess.Popen(
            [sys.executable, str(SCRIPT), *consumer],
            cwd=cwd,
            stdin=head.stdout,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            errors="replace",
        ) as tail:
            head.stdout.close()  # consumer가 EOF를 받게 producer 쪽 끝을 닫습니다.
            tail_out, tail_err = tail.communicate(timeout=_TIMEOUT_SECONDS)
            second = tail.returncode
        head_err = head.stderr.read()
        first = head.wait(timeout=_TIMEOUT_SECONDS)
    return Piped(first, second, tail_out, tail_err + head_err)


def as_json(text: str) -> dict[str, object]:
    """stdout의 JSON을 개체로 읽습니다. 읽히지 않으면 그대로 실패합니다."""
    document = json.loads(text)
    assert isinstance(document, dict)
    return document


def plan_of(repo: GitRepo, *extra: str, stdin: str | None = None) -> dict[str, object]:
    """`plan --repo <repo> [extra]`를 저장소 안에서 돌리고 stdout을 JSON 개체로 돌려줍니다."""
    result = run_cli("plan", "--repo", str(repo.path), *extra, cwd=repo.path, stdin=stdin)
    assert result.stdout != "", (
        f"plan이 stdout을 내지 않았습니다 (종료 {result.returncode}): {result.stderr}"
    )
    return as_json(result.stdout)


def rows_of(document: Mapping[str, object]) -> list[dict[str, object]]:
    value = document["rows"]
    assert isinstance(value, list)
    assert all(isinstance(item, dict) for item in value)
    return value


def checks_of(document: Mapping[str, object]) -> list[dict[str, object]]:
    value = document["checks"]
    assert isinstance(value, list)
    assert all(isinstance(item, dict) for item in value)
    return value


def questions_of(document: Mapping[str, object]) -> list[dict[str, object]]:
    value = document["open_questions"]
    assert isinstance(value, list)
    assert all(isinstance(item, dict) for item in value)
    return value


def unchanged_of(document: Mapping[str, object]) -> list[dict[str, object]]:
    value = document["unchanged"]
    assert isinstance(value, list)
    assert all(isinstance(item, dict) for item in value)
    return value


def mismatches_of(document: Mapping[str, object]) -> list[dict[str, object]]:
    value = document["mismatches"]
    assert isinstance(value, list)
    assert all(isinstance(item, dict) for item in value)
    return value


def codes_of(items: Sequence[Mapping[str, object]]) -> list[object]:
    """질문·이슈 목록의 code 값들."""
    return [item["code"] for item in items]


def check_named(document: Mapping[str, object], name: str) -> Mapping[str, object]:
    """`checks`에서 그 불변식 이름의 결과. 정확히 하나여야 합니다."""
    found = [check for check in checks_of(document) if check["name"] == name]
    assert len(found) == 1, f"불변식 {name!r}의 결과가 {len(found)}건입니다"
    return found[0]


def write_levels(workdir: Path, text: str) -> str:
    """levels.json을 저장소 밖 임시 디렉터리에 쓰고 경로를 돌려줍니다."""
    path = workdir / "levels.json"
    path.write_text(text, encoding="utf-8")
    return str(path)


# ── 읽기 전용 검사(I3) ──


@dataclass(frozen=True)
class Snapshot:
    """`git status --porcelain --ignored` 출력과 `.git` 밖 파일 내용 전부."""

    status: str
    tree: dict[str, bytes]


def snapshot(repo: GitRepo) -> Snapshot:
    """명령 앞뒤로 찍어 비교합니다. 새 파일(무시되는 파일 포함)이 생기면 달라집니다."""
    return Snapshot(repo.status("--porcelain", "--ignored"), _tree(repo.path))


def _tree(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and ".git" not in path.relative_to(root).parts
    }
