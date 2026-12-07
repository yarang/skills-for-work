"""verify.sh의 스크립트 폴더(매니페스트 없음) 검사 테스트.

SKILL.md, scripts/*.py|*.sh, tests/test_*.py만 있고 매니페스트가 없는 폴더를
verify.sh가 어떻게 검사하는지 봅니다. ruff·pytest·mypy·uv·shellcheck는 가짜
실행 파일로 두고, bash -n과 find는 SYSTEM_PATH에 있는 실제 것을 씁니다.
표준 라이브러리와 pytest만 씁니다. 공통 도구는 같은 디렉터리의
verify_harness.py에 있습니다.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from verify_harness import FakeTools, write_file

SCRIPT = "print('a')\n"
TEST_FILE = "def test_a() -> None:\n    assert True\n"
OK_SH = "#!/usr/bin/env bash\necho ok\n"
# bash -n이 문법 오류로 거절하는 스크립트.
BAD_SH = "if then fi\n"
MYPY_INI = "[mypy]\n"

# 모드에 들어갈 때 남는 참고의 앞부분. 개수는 괄호 안에서 따로 확인합니다.
MODE_NOTE = "참고: 매니페스트 없음 — 스크립트 폴더로 검사합니다"


def make_script_folder(pkg: Path, *, with_test: bool = True) -> None:
    """매니페스트 없는 스크립트 폴더 픽스처. scripts/a.py와(with_test면) tests/test_a.py."""
    write_file(pkg / "scripts" / "a.py", SCRIPT)
    if with_test:
        write_file(pkg / "tests" / "test_a.py", TEST_FILE)


def in_summary(output: str, result: str, kind: str, name: str) -> bool:
    """요약 표에 <결과> <종류> <이름> 줄이 있는지 돌려줍니다.

    출력 전체가 아니라 표 줄만 보는 이유는 요약 제목의 경로에 테스트 이름이
    들어 있기 때문입니다.
    """
    row = rf"^{result}\s+{kind}\s+{re.escape(name)}$"
    return re.search(row, output, re.MULTILINE) is not None


def test_script_folder_passes_with_tools_on_path(tmp_path: Path) -> None:
    pkg = tmp_path / "pkg"
    make_script_folder(pkg)
    tools = FakeTools(tmp_path, ("ruff", "pytest"))
    proc = tools.run_verify(pkg)
    output = proc.stdout
    assert proc.returncode == 0, output
    assert in_summary(output, "pass", "format", "ruff format")
    assert in_summary(output, "pass", "lint", "ruff check")
    assert in_summary(output, "pass", "test", "pytest")
    # scripts/a.py와 tests/test_a.py 둘 다 .py이므로 Python 2개입니다.
    assert f"{MODE_NOTE} (Python 2개, 셸 0개)" in output
    assert "참고: 타입 검사 설정 없음" in output
    calls = tools.calls()
    assert "ruff format --check ." in calls
    assert "ruff check ." in calls
    assert "pytest -q" in calls


@pytest.mark.parametrize("ini", ["mypy.ini", ".mypy.ini"])
def test_script_folder_with_mypy_ini_runs_mypy(tmp_path: Path, ini: str) -> None:
    pkg = tmp_path / "pkg"
    make_script_folder(pkg)
    write_file(pkg / ini, MYPY_INI)
    tools = FakeTools(tmp_path, ("ruff", "pytest", "mypy"))
    proc = tools.run_verify(pkg)
    output = proc.stdout
    assert proc.returncode == 0, output
    assert in_summary(output, "pass", "type", "mypy")
    assert "mypy ." in tools.calls()
    # 설정이 있으면 타입 검사 설정 없음 참고는 남지 않습니다.
    assert "타입 검사 설정 없음" not in output


@pytest.mark.parametrize("ini", ["mypy.ini", ".mypy.ini"])
def test_script_folder_mypy_ini_without_tool_fails(tmp_path: Path, ini: str) -> None:
    pkg = tmp_path / "pkg"
    make_script_folder(pkg)
    write_file(pkg / ini, MYPY_INI)
    tools = FakeTools(tmp_path, ("ruff", "pytest"))  # mypy·uv는 PATH에 없습니다.
    proc = tools.run_verify(pkg)
    output = proc.stdout
    # 설정은 있는데 도구가 없으면 skip이 아니라 실패입니다.
    assert proc.returncode == 1, output
    assert in_summary(output, "fail", "type", "mypy")


def test_script_folder_uses_uv_when_tools_missing(tmp_path: Path) -> None:
    pkg = tmp_path / "pkg"
    make_script_folder(pkg)
    tools = FakeTools(tmp_path, ("uv",))  # ruff·pytest는 PATH에 없습니다.
    proc = tools.run_verify(pkg)
    output = proc.stdout
    assert proc.returncode == 0, output
    calls = tools.calls()
    assert "uv run --no-project --with ruff ruff format --check ." in calls
    assert "uv run --no-project --with ruff ruff check ." in calls
    assert "uv run --no-project --with pytest pytest -q" in calls


def test_script_folder_without_any_tool_skips(tmp_path: Path) -> None:
    pkg = tmp_path / "pkg"
    make_script_folder(pkg)
    tools = FakeTools(tmp_path, ())  # ruff·pytest·uv 모두 없습니다.
    proc = tools.run_verify(pkg)
    output = proc.stdout
    # skip도 차단하는 임시 기본 정책이므로 종료 코드는 1입니다.
    assert proc.returncode == 1, output
    assert in_summary(output, "skip", "lint", "ruff")
    assert in_summary(output, "skip", "test", "pytest")
    assert tools.calls() == []


def test_script_folder_without_test_file_skips_pytest(tmp_path: Path) -> None:
    pkg = tmp_path / "pkg"
    make_script_folder(pkg, with_test=False)
    tools = FakeTools(tmp_path, ("ruff", "pytest"))
    proc = tools.run_verify(pkg)
    output = proc.stdout
    assert proc.returncode == 1, output
    assert in_summary(output, "skip", "test", "pytest")
    assert "건너뜀: pytest — 테스트 파일 없음" in output
    # 테스트 파일이 없으면 pytest를 부르지 않습니다.
    assert not [c for c in tools.calls() if c.startswith("pytest")]


def test_script_folder_ruff_failure_blocks(tmp_path: Path) -> None:
    pkg = tmp_path / "pkg"
    make_script_folder(pkg)
    tools = FakeTools(tmp_path, ("ruff", "pytest"))
    proc = tools.run_verify(pkg, failing=("ruff",))
    output = proc.stdout
    assert proc.returncode == 1, output
    assert in_summary(output, "fail", "format", "ruff format")
    assert "결과: 차단" in output


def test_shell_scripts_pass_bash_n_and_shellcheck(tmp_path: Path) -> None:
    pkg = tmp_path / "pkg"
    write_file(pkg / "scripts" / "ok.sh", OK_SH)
    tools = FakeTools(tmp_path, ("shellcheck",))
    proc = tools.run_verify(pkg)
    output = proc.stdout
    assert proc.returncode == 0, output
    assert in_summary(output, "pass", "lint", "bash -n")
    assert in_summary(output, "pass", "lint", "shellcheck")
    assert f"{MODE_NOTE} (Python 0개, 셸 1개)" in output
    # info·style 지적은 막지 않도록 warning 이상만 봅니다.
    assert "shellcheck -S warning ./scripts/ok.sh" in tools.calls()


def test_shell_scripts_with_syntax_error_fail_bash_n(tmp_path: Path) -> None:
    pkg = tmp_path / "pkg"
    write_file(pkg / "scripts" / "ok.sh", OK_SH)
    write_file(pkg / "scripts" / "bad.sh", BAD_SH)
    tools = FakeTools(tmp_path, ("shellcheck",))
    proc = tools.run_verify(pkg)
    output = proc.stdout
    # 하나라도 실패하면 bash -n 한 건으로 실패입니다.
    assert proc.returncode == 1, output
    assert in_summary(output, "fail", "lint", "bash -n")


def test_shell_scripts_without_shellcheck_skip(tmp_path: Path) -> None:
    pkg = tmp_path / "pkg"
    write_file(pkg / "scripts" / "ok.sh", OK_SH)
    tools = FakeTools(tmp_path, ())  # shellcheck는 PATH에 없습니다.
    proc = tools.run_verify(pkg)
    output = proc.stdout
    assert proc.returncode == 1, output
    assert in_summary(output, "pass", "lint", "bash -n")
    assert in_summary(output, "skip", "lint", "shellcheck")


def test_only_ignored_dirs_is_usage_error(tmp_path: Path) -> None:
    pkg = tmp_path / "pkg"
    write_file(pkg / ".venv" / "x.py", SCRIPT)
    write_file(pkg / "__pycache__" / "y.py", SCRIPT)
    write_file(pkg / "node_modules" / "z.sh", OK_SH)
    tools = FakeTools(tmp_path, ())
    proc = tools.run_verify(pkg)
    # 빼는 디렉터리에만 스크립트가 있으면 스크립트 없음 판정(종료 코드 2)입니다.
    assert proc.returncode == 2, proc.stdout
    assert "스크립트(.py, .sh)도 없습니다" in proc.stdout
    assert tools.calls() == []


def test_empty_dir_is_still_usage_error(tmp_path: Path) -> None:
    pkg = tmp_path / "empty"
    pkg.mkdir()
    tools = FakeTools(tmp_path, ())
    proc = tools.run_verify(pkg)
    assert proc.returncode == 2, proc.stdout


def test_manifest_folder_does_not_enter_script_mode(tmp_path: Path) -> None:
    pkg = tmp_path / "pkg"
    write_file(pkg / "pyproject.toml", '[project]\nname = "fixture"\n')
    write_file(pkg / "a.py", SCRIPT)
    tools = FakeTools(tmp_path, ("ruff", "pytest"))
    proc = tools.run_verify(pkg)
    output = proc.stdout
    # 매니페스트가 있으면 기존 Python 경로만 갑니다. 설정 없는 타입 검사는 skip이므로 차단입니다.
    assert proc.returncode == 1, output
    assert "스크립트 폴더로 검사" not in output
    assert in_summary(output, "pass", "lint", "ruff check")
    assert in_summary(output, "skip", "type", "타입 검사")
