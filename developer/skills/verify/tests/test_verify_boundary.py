"""verify.sh의 모듈 경계·순환 검사(import-linter, dependency-cruiser) 테스트.

가짜 실행 파일을 PATH 앞에 두고 verify.sh를 실행한 뒤, 요약·참고 줄과 호출
로그를 확인합니다. 실제 import-linter·dependency-cruiser는 설치되어 있지
않으므로 가짜 실행 파일로 검증합니다. 표준 라이브러리와 pytest만 씁니다.

Python 픽스처는 uv.lock을 두지 않습니다. uv가 실제로 가상환경을 만들지
않게 하고, py_has가 PATH에서 도구를 찾게 하기 위함입니다.
"""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Iterable
from pathlib import Path

import pytest

VERIFY_SH = Path(__file__).resolve().parent.parent / "scripts" / "verify.sh"

# 가짜 실행 파일 뒤에 두는 시스템 PATH. 홈 디렉터리의 도구(ruff, uv 등)가 보이지
# 않게 해서 픽스처가 뭘 가졌는지로만 결과가 정해지게 합니다.
SYSTEM_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"

# 세 스크립트가 다 있는 package.json: 스크립트 검사가 모두 pass여야 경계 검사
# 결과만으로 종료 코드를 판단할 수 있습니다.
PACKAGE_JSON = (
    '{"name": "fixture", "scripts": {"typecheck": "tsc --noEmit", '
    '"lint": "eslint .", "test": "vitest run"}}\n'
)

# Python 픽스처의 가짜 도구. mypy.ini를 두므로 타입 검사도 pass입니다.
PYTHON_TOOLS = ("ruff", "mypy", "pytest")

# import-linter 계약 파일의 내용(가짜 도구는 읽지 않습니다).
IMPORTLINTER_CONFIG = "[importlinter]\n"
# dependency-cruiser 설정 파일의 내용(가짜 도구는 읽지 않습니다).
DEPCRUISE_CONFIG = "module.exports = {};\n"
# 대상 디렉터리에 있을 때 verify.sh가 depcruise를 찾는 위치.
LOCAL_DEPCRUISE = Path("node_modules") / ".bin" / "depcruise"

# 가짜 실행 파일(python3). 호출을 $CALLS_LOG에 "<이름> <인자...>" 한 줄로 남기고,
# 이름이 $FAIL_TOOLS에 든 것만 exit 1합니다.
# -e <코드>로 불리면 verify.sh의 package.json 스크립트 존재 확인(probe)이므로, 코드에
# 든 스크립트 이름(s['<이름>'])을 뽑아 현재 디렉터리 package.json의 scripts에 있으면
# 0, 없으면 1을 돌려줍니다.
FAKE_BIN = r"""#!/usr/bin/env python3
import json
import os
import re
import sys

name = os.path.basename(sys.argv[0])
args = sys.argv[1:]
# 인자가 없으면 이름만 남겨, "인자 없이 불렀는지"를 정확히 확인할 수 있게 합니다.
call = (name + " " + " ".join(args)) if args else name
with open(os.environ["CALLS_LOG"], "a", encoding="utf-8") as handle:
    handle.write(call + "\n")

if len(args) >= 2 and args[0] == "-e":
    match = re.search(r"s\['([^']+)'\]", args[1])
    if match:
        try:
            with open("package.json", encoding="utf-8") as handle:
                scripts = json.load(handle).get("scripts") or {}
        except (OSError, ValueError):
            sys.exit(1)
        sys.exit(0 if match.group(1) in scripts else 1)

sys.exit(1 if name in os.environ.get("FAIL_TOOLS", "").split() else 0)
"""


def write_file(path: Path, content: str) -> None:
    """path에 content를 씁니다. 상위 디렉터리가 없으면 만듭니다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def append_line(path: Path, line: str) -> None:
    """path 끝에 한 줄을 더합니다. 파일이 없으면 만듭니다."""
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line)


def install_fake(path: Path) -> None:
    """path에 가짜 실행 파일(FAKE_BIN)을 만듭니다."""
    write_file(path, FAKE_BIN)
    path.chmod(0o755)


def in_summary(output: str, result: str, kind: str, name: str) -> bool:
    """요약 표에 <결과> <종류> <이름> 한 줄이 있는지 돌려줍니다.

    결과·종류 자리에 정규식을 넣을 수 있어, 이름의 줄이 어떤 결과로도 없는지도
    봅니다. 출력 전체가 아니라 표 줄만 보는 이유는 요약 제목의 경로에 테스트
    이름이 들어 있기 때문입니다.
    """
    row = rf"^{result}\s+{kind}\s+{re.escape(name)}$"
    return re.search(row, output, re.MULTILINE) is not None


def summary_lacks(output: str, name: str) -> bool:
    """요약 표에 그 이름의 줄이 pass·fail·skip 어느 것으로도 없는지 돌려줍니다."""
    return not in_summary(output, r"\w+", r"\w+", name)


def make_python_project(pkg: Path) -> None:
    """uv.lock 없는 Python 픽스처. ruff·mypy 설정은 있고 import-linter 설정은 없습니다."""
    write_file(pkg / "pyproject.toml", '[project]\nname = "fixture"\n')
    write_file(pkg / "mypy.ini", "[mypy]\n")


def make_node_project(pkg: Path) -> None:
    """잠금 파일 없는 Node 픽스처. 패키지 매니저는 npm입니다."""
    write_file(pkg / "package.json", PACKAGE_JSON)


class FakeTools:
    """PATH 앞에 둘 가짜 실행 파일과 호출 로그."""

    def __init__(self, base: Path, names: Iterable[str]) -> None:
        self.bin_dir = base / "fake-bin"
        self.log = base / "calls.log"
        self.bin_dir.mkdir()
        for name in names:
            install_fake(self.bin_dir / name)

    def run_verify(
        self, target: Path, failing: Iterable[str] = ()
    ) -> subprocess.CompletedProcess[str]:
        """verify.sh를 target에서 실행합니다. failing은 호출되면 exit 1하는 가짜 이름입니다."""
        env = dict(os.environ)
        env["PATH"] = os.pathsep.join([str(self.bin_dir), SYSTEM_PATH])
        env["CALLS_LOG"] = str(self.log)
        env["FAIL_TOOLS"] = " ".join(failing)
        return subprocess.run(
            ["/bin/bash", str(VERIFY_SH), str(target)],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            check=False,
            timeout=120,
        )

    def calls(self) -> list[str]:
        """가짜 실행 파일의 호출 로그. 한 번도 불리지 않았으면 비어 있습니다."""
        if not self.log.exists():
            return []
        return self.log.read_text(encoding="utf-8").splitlines()


@pytest.mark.parametrize(
    ("file_name", "content"),
    [
        (".importlinter", IMPORTLINTER_CONFIG),
        ("setup.cfg", IMPORTLINTER_CONFIG),
        ("pyproject.toml", "[tool.importlinter]\n"),
    ],
    ids=["dot-importlinter", "setup.cfg", "pyproject.toml"],
)
def test_python_import_linter_config_runs_lint_imports(
    tmp_path: Path, file_name: str, content: str
) -> None:
    pkg = tmp_path / "pkg"
    make_python_project(pkg)
    append_line(pkg / file_name, content)
    tools = FakeTools(tmp_path, (*PYTHON_TOOLS, "lint-imports"))
    proc = tools.run_verify(pkg)
    output = proc.stdout
    assert proc.returncode == 0, output
    assert in_summary(output, "pass", "lint", "lint-imports")
    # 인자 없이 부르면 import-linter가 현재 디렉터리의 설정을 찾습니다.
    assert "lint-imports" in tools.calls()
    assert "참고:" not in output


def test_python_import_linter_failure_blocks(tmp_path: Path) -> None:
    pkg = tmp_path / "pkg"
    make_python_project(pkg)
    append_line(pkg / ".importlinter", IMPORTLINTER_CONFIG)
    tools = FakeTools(tmp_path, (*PYTHON_TOOLS, "lint-imports"))
    proc = tools.run_verify(pkg, failing=("lint-imports",))
    output = proc.stdout
    assert proc.returncode == 1, output
    assert in_summary(output, "fail", "lint", "lint-imports")
    assert "결과: 차단" in output


def test_python_import_linter_config_without_tool_fails(tmp_path: Path) -> None:
    pkg = tmp_path / "pkg"
    make_python_project(pkg)
    append_line(pkg / ".importlinter", IMPORTLINTER_CONFIG)
    tools = FakeTools(tmp_path, PYTHON_TOOLS)  # lint-imports는 PATH에 없습니다.
    proc = tools.run_verify(pkg)
    output = proc.stdout
    assert proc.returncode == 1, output
    assert in_summary(output, "fail", "lint", "lint-imports")
    assert "── 실패: lint-imports — 설정은 있으나 lint-imports가 없음" in output


def test_python_without_import_linter_config_notes_only(tmp_path: Path) -> None:
    pkg = tmp_path / "pkg"
    make_python_project(pkg)
    # 도구가 있어도 설정이 없으면 부르지 않고 참고만 남깁니다.
    tools = FakeTools(tmp_path, (*PYTHON_TOOLS, "lint-imports"))
    proc = tools.run_verify(pkg)
    output = proc.stdout
    assert proc.returncode == 0, output
    # 설정이 없으면 결과에 적지 않고 참고만 남깁니다.
    assert summary_lacks(output, "lint-imports")
    assert "참고: 경계·순환 검사 설정 없음 (import-linter)" in output
    assert "lint-imports" not in tools.calls()


def test_python_env_failure_leaves_no_import_linter_note(tmp_path: Path) -> None:
    pkg = tmp_path / "pkg"
    make_python_project(pkg)
    write_file(pkg / "uv.lock", "# uv lock\n")
    append_line(pkg / ".importlinter", IMPORTLINTER_CONFIG)
    # uv는 어떤 호출이든 실패하므로 uv run 환경 준비가 실패합니다.
    tools = FakeTools(tmp_path, (*PYTHON_TOOLS, "uv"))
    proc = tools.run_verify(pkg, failing=("uv",))
    output = proc.stdout
    assert proc.returncode == 1, output
    assert "── 실패: uv run --frozen (환경 준비)" in output
    # Python 검사를 멈췄으므로 경계 검사도 하지 않고 참고도 남기지 않습니다.
    assert "참고:" not in output
    assert summary_lacks(output, "lint-imports")
    assert "── 실패: lint-imports" not in output


@pytest.mark.parametrize("target", ["src", "."])
def test_depcruise_runs_with_config_and_target(tmp_path: Path, target: str) -> None:
    pkg = tmp_path / "pkg"
    make_node_project(pkg)
    write_file(pkg / ".dependency-cruiser.cjs", DEPCRUISE_CONFIG)
    if target == "src":
        (pkg / "src").mkdir()
    install_fake(pkg / LOCAL_DEPCRUISE)
    tools = FakeTools(tmp_path, ("node", "npm"))
    proc = tools.run_verify(pkg)
    output = proc.stdout
    assert proc.returncode == 0, output
    call = "depcruise --config .dependency-cruiser.cjs --output-type err -- " + target
    assert call in tools.calls()
    assert in_summary(output, "pass", "lint", "depcruise")
    assert "참고:" not in output


def test_depcruise_picks_first_config_in_order(tmp_path: Path) -> None:
    pkg = tmp_path / "pkg"
    make_node_project(pkg)
    # 나중 순서의 파일부터 두어도 정해진 순서의 첫 번째(.dependency-cruiser.js)를 씁니다.
    for ext in (".json", ".mts", ".cts", ".ts", ".mjs", ".cjs", ".js"):
        write_file(pkg / f".dependency-cruiser{ext}", DEPCRUISE_CONFIG)
    install_fake(pkg / LOCAL_DEPCRUISE)
    tools = FakeTools(tmp_path, ("node", "npm"))
    proc = tools.run_verify(pkg)
    output = proc.stdout
    assert proc.returncode == 0, output
    call = "depcruise --config .dependency-cruiser.js --output-type err -- ."
    assert call in tools.calls()


def test_depcruise_falls_back_to_lock_dir_binary(tmp_path: Path) -> None:
    parent = tmp_path / "repo"
    child = parent / "pkg"
    write_file(parent / "package-lock.json", "{}\n")
    make_node_project(child)
    write_file(child / ".dependency-cruiser.cjs", DEPCRUISE_CONFIG)
    # 대상 디렉터리에는 없고 잠금 파일 디렉터리에만 있습니다.
    install_fake(parent / LOCAL_DEPCRUISE)
    tools = FakeTools(tmp_path, ("node", "npm"))
    proc = tools.run_verify(child)
    output = proc.stdout
    assert proc.returncode == 0, output
    call = "depcruise --config .dependency-cruiser.cjs --output-type err -- ."
    assert call in tools.calls()


def test_depcruise_config_without_binary_fails(tmp_path: Path) -> None:
    pkg = tmp_path / "pkg"
    make_node_project(pkg)
    write_file(pkg / ".dependency-cruiser.js", DEPCRUISE_CONFIG)
    tools = FakeTools(tmp_path, ("node", "npm"))
    proc = tools.run_verify(pkg)
    output = proc.stdout
    assert proc.returncode == 1, output
    assert in_summary(output, "fail", "lint", "depcruise")
    assert (
        "── 실패: depcruise — 설정은 있으나 dependency-cruiser가 설치되지 않음"
        in output
    )


def test_depcruise_without_config_notes_only(tmp_path: Path) -> None:
    pkg = tmp_path / "pkg"
    make_node_project(pkg)
    # 도구가 있어도 설정이 없으면 부르지 않고 참고만 남깁니다.
    install_fake(pkg / LOCAL_DEPCRUISE)
    tools = FakeTools(tmp_path, ("node", "npm"))
    proc = tools.run_verify(pkg)
    output = proc.stdout
    assert proc.returncode == 0, output
    # 설정이 없으면 결과에 적지 않고 참고만 남깁니다.
    assert summary_lacks(output, "depcruise")
    assert "참고: 경계·순환 검사 설정 없음 (dependency-cruiser)" in output
    assert not [c for c in tools.calls() if c.startswith("depcruise")]


def test_bun_lock_runs_depcruise_with_bun(tmp_path: Path) -> None:
    pkg = tmp_path / "pkg"
    make_node_project(pkg)
    write_file(pkg / "bun.lock", "# bun lock\n")
    write_file(pkg / ".dependency-cruiser.cjs", DEPCRUISE_CONFIG)
    install_fake(pkg / LOCAL_DEPCRUISE)
    tools = FakeTools(tmp_path, ("bun",))
    proc = tools.run_verify(pkg)
    output = proc.stdout
    assert proc.returncode == 0, output
    # 잠금 파일이 bun이면 런타임도 bun이므로 실행 파일을 bun으로 돌립니다.
    call = "bun ./node_modules/.bin/depcruise --config .dependency-cruiser.cjs --output-type err -- ."
    assert call in tools.calls()


def test_node_without_runtime_leaves_no_depcruise_note(tmp_path: Path) -> None:
    pkg = tmp_path / "pkg"
    make_node_project(pkg)
    write_file(pkg / "bun.lock", "# bun lock\n")
    write_file(pkg / ".dependency-cruiser.cjs", DEPCRUISE_CONFIG)
    tools = FakeTools(tmp_path, ("node", "npm"))  # bun이 PATH에 없습니다.
    proc = tools.run_verify(pkg)
    output = proc.stdout
    # skip도 차단하는 임시 기본 정책이므로 종료 코드는 1입니다.
    assert proc.returncode == 1, output
    assert "건너뜀: bun — bun이 없음" in output
    # 일찍 돌아가는 경로에서는 경계 검사도, 참고도 없습니다.
    assert summary_lacks(output, "depcruise")
    assert "참고:" not in output


def test_notes_list_each_missing_boundary_config(tmp_path: Path) -> None:
    pkg = tmp_path / "pkg"
    make_python_project(pkg)
    make_node_project(pkg)
    tools = FakeTools(tmp_path, (*PYTHON_TOOLS, "node", "npm"))
    proc = tools.run_verify(pkg)
    output = proc.stdout
    # 참고는 종료 코드에 영향을 주지 않습니다(decide_exit은 NOTES를 보지 않습니다).
    assert proc.returncode == 0, output
    assert "참고: 경계·순환 검사 설정 없음 (dependency-cruiser)" in output
    assert "참고: 경계·순환 검사 설정 없음 (import-linter)" in output


def test_empty_dir_is_still_usage_error(tmp_path: Path) -> None:
    pkg = tmp_path / "empty"
    pkg.mkdir()
    tools = FakeTools(tmp_path, ())
    proc = tools.run_verify(pkg)
    # 참고가 비어 있어도 매니페스트 없음 판정(종료 코드 2)은 그대로입니다.
    assert proc.returncode == 2, proc.stdout
