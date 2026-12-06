"""new_clones.py 인수 테스트의 실행 환경.

실제 jscpd는 쓰지 않습니다. PATH 앞에 가짜 jscpd(python3 셸뱅 실행 파일)를 두고,
받은 인자 로그와 환경변수로 정한 보고서·종료 코드·stderr로 스크립트를 검사합니다.
픽스처 저장소는 tmp_path에 git init과 커밋 하나로 만듭니다. 표준 라이브러리와
pytest만 씁니다.
"""

import importlib.util
import json
import os
import shutil
import subprocess
import sys

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
NEW_CLONES = os.path.join(os.path.dirname(TESTS_DIR), "scripts", "new_clones.py")

# 가짜 jscpd: 받은 인자를 JSON 배열으로 로그에 남깁니다. FAKE_JSCPD_REPORT가 있으면
# --output 디렉터리에 jscpd-report.json으로 쓰고, FAKE_JSCPD_EXIT(기본 0)로 끝납니다.
FAKE_JSCPD = r"""#!/usr/bin/env python3
import json
import os
import sys

args = sys.argv[1:]
with open(os.environ["FAKE_JSCPD_LOG"], "w", encoding="utf-8") as handle:
    handle.write(json.dumps(args))
report = os.environ.get("FAKE_JSCPD_REPORT")
if report is not None:
    output = args[args.index("--output") + 1]
    os.makedirs(output, exist_ok=True)
    with open(os.path.join(output, "jscpd-report.json"), "w", encoding="utf-8") as handle:
        handle.write(report)
sys.stderr.write(os.environ.get("FAKE_JSCPD_STDERR", ""))
sys.exit(int(os.environ.get("FAKE_JSCPD_EXIT", "0")))
"""


def write_file(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(content)


def isolated_env():
    """사용자의 git 전역·시스템 설정과 GIT_* 환경 장애를 끈 환경을 돌려줍니다."""
    env = dict(os.environ)
    env["GIT_CONFIG_GLOBAL"] = "/dev/null"
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(key, None)
    return env


def git(repo, *args):
    """픽스처 저장소에서 git을 실행합니다. 사용자 이름·메일은 이 호출에서만 정합니다."""
    flags = [
        "-c",
        "user.name=tester",
        "-c",
        "user.email=test@example.com",
        "-c",
        "commit.gpgsign=false",
    ]
    proc = subprocess.run(
        ["git", "-C", str(repo), *flags, *args],
        env=isolated_env(),
        check=True,
        capture_output=True,
        timeout=60,
    )
    return proc.stdout.decode("utf-8").strip()


class FakeJscpd:
    """가짜 jscpd 실행 파일과 호출 로그. PATH에는 git·python3 심링크만 둡니다."""

    def __init__(self, base):
        self.bin_dir = os.path.join(str(base), "fake-bin")
        os.makedirs(self.bin_dir)
        script = os.path.join(self.bin_dir, "jscpd")
        write_file(script, FAKE_JSCPD)
        os.chmod(script, 0o755)
        self.log = os.path.join(str(base), "jscpd-args.json")
        tools = os.path.join(str(base), "tools")
        os.makedirs(tools)
        for name in ("git", "python3"):
            found = shutil.which(name)
            if found is None:
                pytest.skip(f"PATH에 {name}가 없습니다")
            os.symlink(found, os.path.join(tools, name))
        self.path_with_jscpd = os.pathsep.join([self.bin_dir, tools])
        self.path_without_jscpd = tools

    def run(self, cwd, *args, report=None, exit_code=0, stderr="", jscpd=True):
        """new_clones.py를 -I로 실행합니다."""
        env = isolated_env()
        env["PATH"] = self.path_with_jscpd if jscpd else self.path_without_jscpd
        env["FAKE_JSCPD_LOG"] = self.log
        env["FAKE_JSCPD_EXIT"] = str(exit_code)
        env["FAKE_JSCPD_STDERR"] = stderr
        if report is not None:
            env["FAKE_JSCPD_REPORT"] = report
        return subprocess.run(
            [sys.executable, "-I", NEW_CLONES, *args],
            cwd=cwd,
            env=env,
            capture_output=True,
            check=False,
            timeout=60,
        )

    def args(self):
        """가짜 jscpd가 받은 인자 목록. 호출된 적이 없으면 None."""
        if not os.path.exists(self.log):
            return None
        with open(self.log, encoding="utf-8") as handle:
            return json.load(handle)

    def status(self, repo):
        """저장소의 git status --porcelain 결과입니다(작업 트리가 그대로인지 확인)."""
        return git(repo, "status", "--porcelain")


@pytest.fixture
def fake(tmp_path):
    """가짜 jscpd. PATH는 이 fixture가 만든 디렉터리로 한정됩니다."""
    return FakeJscpd(tmp_path)


@pytest.fixture
def repo(tmp_path):
    """커밋 하나가 있는 픽스처 저장소 경로와 그 커밋 해시."""
    path = os.path.join(str(tmp_path), "repo")
    write_file(
        os.path.join(path, "src", "calc.py"), "def add(a, b):\n    return a + b\n"
    )
    write_file(
        os.path.join(path, "tests", "test_calc.py"), "from src.calc import add\n"
    )
    write_file(
        os.path.join(path, "web", "app.ts"), "export const add = (a, b) => a + b;\n"
    )
    git(path, "init", "-q")
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "fixture")
    return path, git(path, "rev-parse", "HEAD")


@pytest.fixture(scope="module")
def new_clones():
    """스크립트를 모듈로 불러옵니다(진입점 가드 덕분에 main은 실행되지 않습니다)."""
    spec = importlib.util.spec_from_file_location("new_clones", NEW_CLONES)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
