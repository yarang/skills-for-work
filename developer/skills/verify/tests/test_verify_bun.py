"""verify.sh·boundary-check.sh의 bun 잠금 파일 지원 테스트.

가짜 패키지 매니저 실행 파일을 PATH 앞에 두고 verify.sh를 실행해, 어떤 명령이
불렸는지 로그로 확인합니다. boundary-check.sh는 스크립트 사용법(snapshot →
check)대로 직접 호출해 bun.lock 보호를 확인합니다. 표준 라이브러리와 pytest만
씁니다. 공통 테스트 도구(가짜 실행 파일, 호출 로그)는 같은 디렉터리의
verify_harness.py에 있습니다.
"""

import os
import subprocess
from pathlib import Path

import pytest
from verify_harness import PACKAGE_JSON, FakeTools, write_file

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
VERIFY_DIR = os.path.dirname(TESTS_DIR)  # skills/verify
SKILLS_DIR = os.path.dirname(VERIFY_DIR)  # skills
BOUNDARY_CHECK = os.path.join(
    SKILLS_DIR, "dev-workflow", "scripts", "boundary-check.sh"
)

# scripts에 test가 없는 package.json: 스크립트 존재 확인(건너뜀) 분기 검증용.
PACKAGE_JSON_NO_TEST = (
    '{"name": "fixture", "scripts": {"typecheck": "tsc --noEmit", '
    '"lint": "eslint ."}}\n'
)


def test_bun_lock_runs_bun_run_test(tmp_path):
    pkg = tmp_path / "pkg"
    write_file(pkg / "package.json", PACKAGE_JSON)
    write_file(pkg / "bun.lock", "# bun lock\n")
    tools = FakeTools(tmp_path, ("bun", "node", "npm", "pnpm"))
    proc = tools.run_verify(pkg)
    output = proc.stdout
    assert proc.returncode == 0, output
    calls = tools.calls()
    assert "bun run test" in calls
    # bun이면 node가 없어도 되므로 node를 부르지 않습니다(있는 것은 bun만 확인).
    assert not [c for c in calls if c.startswith("node")]
    # package.json 스크립트 존재 확인도 bun -e로 합니다.
    assert any(c.startswith("bun -e ") for c in calls)
    assert "건너뜀" not in output


def test_bun_lockb_runs_bun_run_test(tmp_path):
    pkg = tmp_path / "pkg"
    write_file(pkg / "package.json", PACKAGE_JSON)
    write_file(pkg / "bun.lockb", "# bun lock (binary 자리)\n")
    tools = FakeTools(tmp_path, ("bun", "node", "npm", "pnpm"))
    proc = tools.run_verify(pkg)
    output = proc.stdout
    assert proc.returncode == 0, output
    calls = tools.calls()
    assert "bun run test" in calls
    assert not [c for c in calls if c.startswith("node")]


def test_bun_lock_without_bun_skips_as_bun(tmp_path):
    pkg = tmp_path / "pkg"
    write_file(pkg / "package.json", PACKAGE_JSON)
    write_file(pkg / "bun.lock", "# bun lock\n")
    tools = FakeTools(tmp_path, ("node", "npm", "pnpm"))  # PATH에 bun이 없습니다.
    proc = tools.run_verify(pkg)
    output = proc.stdout
    # skip도 차단하는 임시 기본 정책이므로 종료 코드는 1입니다.
    assert proc.returncode == 1, output
    # 검사 이름이 node가 아니라 bun으로 기록되어야 합니다.
    assert "건너뜀: bun — bun이 없음" in output
    assert "건너뜀: node" not in output
    # bun이 없으면 어떤 패키지 매니저도 부르지 않습니다.
    assert tools.calls() == []


def test_bun_lock_with_node_on_path_still_runs_bun(tmp_path):
    pkg = tmp_path / "pkg"
    write_file(pkg / "package.json", PACKAGE_JSON)
    write_file(pkg / "bun.lock", "# bun lock\n")
    # 시스템 node가 PATH에 있어도 전제가 깨지지 않게, 호출되면 로그를 남기고
    # exit 1 하는 가짜 node를 PATH 앞에 둡니다. bun 분기가 node를 불렀다면
    # 로그에 흔적이 남고 검사도 실패합니다.
    tools = FakeTools(tmp_path, ("bun", "node"))
    proc = tools.run_verify(pkg, failing=("node",))
    output = proc.stdout
    assert proc.returncode == 0, output
    calls = tools.calls()
    assert "bun run test" in calls
    # node 호출 로그가 비어 있어야 합니다(bun 분기는 node를 부르지 않음).
    assert not [c for c in calls if c.startswith("node")]
    assert "건너뜀" not in output


def test_bun_lock_without_test_script_skips_bun_run_test(tmp_path):
    pkg = tmp_path / "pkg"
    write_file(pkg / "package.json", PACKAGE_JSON_NO_TEST)
    write_file(pkg / "bun.lock", "# bun lock\n")
    tools = FakeTools(tmp_path, ("bun", "node", "npm", "pnpm"))
    proc = tools.run_verify(pkg)
    output = proc.stdout
    # 있는 스크립트(typecheck, lint)는 실행하고, test는 건너뜁니다.
    # skip도 차단하는 임시 기본 정책이므로 종료 코드는 1입니다.
    assert proc.returncode == 1, output
    calls = tools.calls()
    assert "bun run typecheck" in calls
    assert "bun run test" not in calls
    assert "건너뜀" in output
    assert "test 스크립트가 없음" in output


def test_child_package_lock_wins_over_parent_bun_lock(tmp_path):
    parent = tmp_path / "repo"
    child = parent / "pkg"
    write_file(parent / "bun.lock", "# bun lock\n")
    write_file(child / "package.json", PACKAGE_JSON)
    write_file(child / "package-lock.json", "# npm lock\n")
    tools = FakeTools(tmp_path, ("bun", "node", "npm", "pnpm"))
    proc = tools.run_verify(child)
    output = proc.stdout
    assert proc.returncode == 0, output
    calls = tools.calls()
    # 가장 가까운 잠금 파일(하위의 package-lock.json)이 이깁니다.
    assert "npm run test" in calls
    assert not [c for c in calls if c.startswith("bun ")]


def test_no_lock_file_uses_npm_as_before(tmp_path):
    pkg = tmp_path / "pkg"
    write_file(pkg / "package.json", PACKAGE_JSON)
    tools = FakeTools(tmp_path, ("bun", "node", "npm", "pnpm"))
    proc = tools.run_verify(pkg)
    output = proc.stdout
    assert proc.returncode == 0, output
    calls = tools.calls()
    assert "npm run test" in calls
    assert not [c for c in calls if c.startswith(("pnpm ", "yarn ", "bun "))]


def test_bun_lock_wins_over_npm_pnpm_locks_in_same_dir(tmp_path):
    pkg = tmp_path / "pkg"
    write_file(pkg / "package.json", PACKAGE_JSON)
    write_file(pkg / "bun.lock", "# bun lock\n")
    write_file(pkg / "package-lock.json", "# npm lock\n")
    write_file(pkg / "pnpm-lock.yaml", "# pnpm lock\n")
    tools = FakeTools(tmp_path, ("bun", "node", "npm", "pnpm"))
    proc = tools.run_verify(pkg)
    output = proc.stdout
    assert proc.returncode == 0, output
    calls = tools.calls()
    # 같은 디렉터리에 잠금 파일이 여럿이면 bun → pnpm → yarn → npm 순서로 bun이 이깁니다.
    assert "bun run test" in calls
    assert not [c for c in calls if c.startswith(("npm ", "pnpm "))]


@pytest.mark.parametrize("lock_name", ["bun.lock", "bun.lockb"])
def test_boundary_check_blocks_bun_lock_change(tmp_path, lock_name):
    repo = os.path.join(str(tmp_path), "repo")
    write_file(Path(repo, "pkg", "package.json"), PACKAGE_JSON)
    write_file(Path(repo, "pkg", lock_name), "# lock v1\n")
    write_file(
        Path(repo, "pkg", "src", "main.js"),
        "export function main() {\n  return 1;\n}\n",
    )

    def git(*args):
        subprocess.run(
            ["git", "-C", repo] + list(args),
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=60,
        )

    def run_bc(*args):
        return subprocess.run(
            ["/bin/bash", BOUNDARY_CHECK] + list(args),
            cwd=repo,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=False,
            timeout=60,
        )

    git("init", "-q")
    git("config", "user.email", "test@example.com")
    git("config", "user.name", "tester")
    git("config", "commit.gpgsign", "false")
    git("add", "-A")
    git("commit", "-q", "-m", "fixture")

    # 스냅숏 파일은 저장소 밖에 둡니다(스크립트 사용법).
    snap = os.path.join(str(tmp_path), "outside.snap")
    assert run_bc("snapshot", snap).returncode == 0

    write_file(Path(repo, "pkg", lock_name), "# lock v2\n")

    # 행 디렉터리 안의 변경이므로 --allow만으로는 통과합니다.
    allowed = run_bc("check", snap, "--allow=pkg")
    assert allowed.returncode == 0, allowed.stdout.decode("utf-8", "replace")

    # 잠금 파일을 --protect에 넣으면 보호 경로 위반(block)으로 판정합니다.
    blocked = run_bc("check", snap, "--allow=pkg", "--protect=pkg/" + lock_name)
    output = blocked.stdout.decode("utf-8", "replace")
    assert blocked.returncode == 1, output
    assert "보호 경로" in output
    assert "pkg/" + lock_name in output
