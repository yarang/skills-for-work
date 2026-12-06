"""verify.sh 테스트의 공통 도구.

test_verify_boundary.py와 test_verify_bun.py가 같이 쓰는 테스트 도구를 둡니다.
가짜 실행 파일(_FAKE_BIN)과 그 파일을 하나 만드는 install_fake, 픽스처를 쓰는
write_file, 그리고 가짜 실행 파일을 PATH 앞에 두고 verify.sh를 실행하고 호출
로그를 읽는 FakeTools입니다. 표준 라이브러리만 씁니다.

conftest.py로 두지 않은 이유는 skills/dev-workflow/tests/conftest.py와 이름이
겹치는 것을 피하기 위함입니다. 테스트 파일과 같은 디렉터리에 있으므로
pytest의 기본 import 방식(prepend)이 이 디렉터리를 sys.path에 넣어 바로
import됩니다. 이름이 test_로 시작하지 않아 수집 대상이 아닙니다.
"""

import os
import subprocess
from collections.abc import Iterable
from pathlib import Path

__all__ = [
    "PACKAGE_JSON",
    "SYSTEM_PATH",
    "VERIFY_SH",
    "FakeTools",
    "install_fake",
    "write_file",
]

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

# 가짜 실행 파일(python3). 호출을 $CALLS_LOG에 "<이름> <인자...>" 한 줄로 남기고,
# 이름이 $FAIL_TOOLS에 든 것만 exit 1합니다.
# -e <코드>로 불리면 verify.sh의 package.json 스크립트 존재 확인(probe)이므로, 코드에
# 든 스크립트 이름(s['<이름>'])을 뽑아 현재 디렉터리 package.json의 scripts에 있으면
# 0, 없으면 1을 돌려줍니다.
_FAKE_BIN = r"""#!/usr/bin/env python3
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


def install_fake(path: Path) -> None:
    """path에 가짜 실행 파일(_FAKE_BIN)을 만듭니다."""
    write_file(path, _FAKE_BIN)
    path.chmod(0o755)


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
