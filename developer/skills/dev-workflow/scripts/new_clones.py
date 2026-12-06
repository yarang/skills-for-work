"""new_clones.py — 작업 시작 커밋에 없던 새 중복(새 클론)만 찾아 목록으로 출력합니다.

개발 파이프라인 ⑦에서 메인 대화가 실행합니다. jscpd를 임시 디렉터리에 한 번 돌리고,
보고서의 duplicates 중 isNew가 참인 항목만 골라 ⑧ 리뷰어가 판정할 목록을 출력합니다.
차단하지 않으며 작업 트리에는 아무것도 쓰지 않습니다.

사용법:
    python3 -I new_clones.py <작업 시작 커밋> [경로 ...]

현재 디렉터리는 검사할 저장소 안이어야 합니다. 경로를 주지 않으면 `.`을 봅니다.
표준 라이브러리만 쓰며, PATH에 `--baseline-from-ref`를 지원하는 jscpd가 있어야 합니다.

출력(stdout)은 「리뷰 필수」와 「테스트(보고만)」 두 절입니다. 한쪽이라도 테스트 파일인
클론(판정 규칙은 is_test_file)은 테스트 절에 둡니다. 각 목록은 (첫 파일, 시작 줄, 둘째
파일, 시작 줄) 순으로 정렬하고 건이 없으면 `- 없음`입니다.
파일 이름은 현재 디렉터리 기준 상대 경로로 출력합니다(jscpd `--absolute` 결과를 바꿈).

종료 코드:
    0   리뷰 필수 새 중복 없음 (테스트 파일 중복만 있거나 아예 없음)
    1   리뷰 필수 새 중복 1건 이상
    2   사용법 오류 (저장소 밖, 작업 시작 커밋·경로 없음). 메시지는 stderr
    3   확인 못 함 (jscpd 없음, jscpd 실행 실패, 보고서 없음·깨짐). 이유와 jscpd
        stderr 마지막 20줄은 stdout
"""

import fnmatch
import json
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

REPORT_NAME = "jscpd-report.json"
MIN_TOKENS = "50"
MIN_LINES = "10"
SHORT_SHA_LEN = 12
STDERR_TAIL_LINES = 20
MISSING = "?"
# --end-of-options: 커밋 인자가 -로 시작해도 git이 옵션으로 해석하지 않게 합니다.
GIT_VERIFY = ["git", "rev-parse", "--verify", "--quiet", "--end-of-options"]
# 테스트 파일 판정(대소문자 구분): 경로 구성요소(/ 기준)가 TEST_DIRS이거나 파일 이름이
# TEST_GLOBS 중 하나와 같으면 테스트 파일입니다.
TEST_DIRS = frozenset({"test", "tests", "__tests__", "testdata", "spec", "e2e"})
TEST_GLOBS = (
    "test_*.py",
    "*_test.py",
    "*_test.go",
    "*.test.*",
    "*.spec.*",
    "conftest.py",
)
USAGE = "사용법: python3 -I new_clones.py <작업 시작 커밋> [경로 ...]"
JSCPD_MISSING = (
    "확인 못 함: jscpd가 없음 (설치: npm i -g jscpd 또는 brew install jscpd)"
)

EXIT_OK, EXIT_FOUND, EXIT_USAGE, EXIT_UNVERIFIED = 0, 1, 2, 3  # 종료 코드 표 참고

LineKey = tuple[int, int, str]  # 시작 줄 정렬 키: (숫자가 아닌지, 숫자 값, 원문)


class NewClonesError(Exception):
    """new_clones.py의 기반 예외입니다."""


class UsageError(NewClonesError):
    """사용법 오류입니다(종료 2). 메시지는 stderr로 나갑니다."""


class UnverifiedError(NewClonesError):
    """확인 못 함입니다(종료 3). 메시지는 stdout으로, tail은 그 뒤에 따라옵니다."""

    def __init__(self, message: str, tail: list[str]) -> None:
        super().__init__(message)
        self.tail = tail


class ReportError(NewClonesError):
    """보고서가 jscpd JSON 형식과 다릅니다."""


@dataclass(frozen=True, slots=True)
class Location:
    """클론이 든 파일 한쪽의 위치입니다."""

    name: str
    start: str
    end: str

    def __str__(self) -> str:
        return f"{self.name}:{self.start}-{self.end}"

    def sort_key(self) -> tuple[str, LineKey]:
        """(이름, 시작 줄) 정렬 키입니다."""
        return self.name, _line_key(self.start)


@dataclass(frozen=True, slots=True)
class Clone:
    """새 클론 한 건입니다. 보고서에 없는 필드는 MISSING('?')입니다."""

    first: Location
    second: Location
    lines: str
    tokens: str
    format: str

    def __str__(self) -> str:
        return f"{self.first} = {self.second} ({self.lines}줄, {self.tokens}토큰, {self.format})"

    @property
    def touches_test(self) -> bool:
        """두 파일 중 하나라도 테스트 파일인지(그런 클론은 「테스트(보고만)」에 둡니다)."""
        return is_test_file(self.first.name) or is_test_file(self.second.name)

    def sort_key(self) -> tuple[str, LineKey, str, LineKey, str]:
        """(첫 파일, 시작 줄, 둘째 파일, 시작 줄) 순 키. 동률은 출력 문자열로 끊습니다."""
        return (*self.first.sort_key(), *self.second.sort_key(), str(self))


def _line_key(line: str) -> LineKey:
    """시작 줄 정렬 키: 숫자는 값으로 비교하고, 숫자가 아니면(MISSING) 뒤로 둡니다."""
    try:
        return (0, int(line), "")
    except ValueError:
        return (1, 0, line)


def _field(values: dict[str, object], key: str) -> str:
    """보고서 한 필드를 문자열로 돌려줍니다. 필드가 없거나 null이면 MISSING입니다."""
    value = values.get(key)
    return MISSING if value is None else str(value)


def _tail(text: bytes) -> list[str]:
    """jscpd stderr의 마지막 STDERR_TAIL_LINES줄을 돌려줍니다."""
    return text.decode("utf-8", "replace").splitlines()[-STDERR_TAIL_LINES:]


def resolve_commit(commit: str) -> str:
    """작업 시작 커밋이 저장소에 있는지 확인하고 전체 해시를 돌려줍니다."""
    try:
        proc = subprocess.run(
            [*GIT_VERIFY, f"{commit}^{{commit}}"], capture_output=True, check=False
        )
    except OSError as exc:
        raise UsageError(f"git을 실행하지 못했습니다: {exc}") from exc
    if proc.returncode != 0:
        raise UsageError(f"작업 시작 커밋을 찾을 수 없습니다: {commit}")
    return proc.stdout.decode("utf-8", "replace").strip()


def is_test_file(path: str) -> bool:
    """경로가 테스트 파일인지 판정합니다(규칙은 TEST_DIRS·TEST_GLOBS)."""
    *dirs, name = path.split("/")
    return any(part in TEST_DIRS for part in dirs) or any(
        fnmatch.fnmatchcase(name, pattern) for pattern in TEST_GLOBS
    )


def relative_name(name: str, base: Path) -> str:
    """보고서의 파일 이름을 base 기준 상대 경로로 바꿉니다.

    절대 경로가 아니거나(구버전 jscpd, MISSING) base 밖이면 그대로 돌려줍니다. macOS의
    /tmp → /private/tmp 같은 심볼릭 링크 차이를 맞추려고 양쪽 다 resolve합니다.
    """
    path = Path(name)
    if not path.is_absolute():
        return name
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return name


def _location(section: object, base: Path) -> Location:
    """firstFile·secondFile 객체를 Location으로 만듭니다. 객체가 없어도 실패하지 않습니다."""
    values: dict[str, object] = section if isinstance(section, dict) else {}
    return Location(
        relative_name(_field(values, "name"), base),
        _field(values, "start"),
        _field(values, "end"),
    )


def parse_clone(item: dict[str, object], base: Path) -> Clone:
    """duplicates 항목 하나를 Clone으로 만듭니다. 없는 필드는 MISSING입니다."""
    return Clone(
        first=_location(item.get("firstFile"), base),
        second=_location(item.get("secondFile"), base),
        lines=_field(item, "lines"),
        tokens=_field(item, "tokens"),
        format=_field(item, "format"),
    )


def read_report(path: Path, base: Path) -> list[Clone]:
    """jscpd JSON 보고서에서 isNew가 참인 항목만 Clone으로 만듭니다.

    파일 이름은 base 기준 상대 경로로 바꿉니다. 파일이 없으면 OSError, JSON이 깨졌으면
    ValueError, 형식이 다르면 ReportError입니다.
    """
    data = json.loads(path.read_text(encoding="utf-8"))
    duplicates = data.get("duplicates") if isinstance(data, dict) else None
    if not isinstance(duplicates, list):
        raise ReportError("duplicates 배열이 없습니다")
    new_items = [
        item
        for item in duplicates
        if isinstance(item, dict) and item.get("isNew") is True
    ]
    return [parse_clone(item, base) for item in new_items]


def jscpd_args(commit: str, output_dir: str, paths: list[str]) -> list[str]:
    """계약의 인자 목록(순서 고정)을 만듭니다. --fail-on-new-clones는 넣지 않습니다."""
    return [
        "--baseline-from-ref",
        commit,
        "--absolute",  # 경로 인자 기준이면 디렉터리가 빠지므로 절대 경로로 받습니다.
        "--min-tokens",
        MIN_TOKENS,
        "--min-lines",
        MIN_LINES,
        "--reporters",
        "json",
        "--output",
        output_dir,
        "--silent",
        "--no-tips",
        *paths,
    ]


def run_jscpd(jscpd: str, commit: str, paths: list[str], base: Path) -> list[Clone]:
    """jscpd를 임시 디렉터리에 한 번 돌리고 새 클론 목록을 돌려줍니다.

    보고서의 파일 이름은 base 기준 상대 경로로 바꿉니다. 종료 코드가 0이 아니거나 보고서가
    없거나 깨졌으면 UnverifiedError입니다.
    """
    with tempfile.TemporaryDirectory(prefix="new-clones-") as output_dir:
        try:
            proc = subprocess.run(
                [jscpd, *jscpd_args(commit, output_dir, paths)],
                capture_output=True,
                check=False,
            )
        except OSError as exc:
            raise UnverifiedError(f"확인 못 함: jscpd 실행 실패 ({exc})", []) from exc
        failed = f"확인 못 함: jscpd 실행 실패 (종료 {proc.returncode})"
        if proc.returncode != 0:
            raise UnverifiedError(failed, _tail(proc.stderr))
        try:
            return read_report(Path(output_dir) / REPORT_NAME, base)
        except (OSError, ValueError, ReportError) as exc:
            raise UnverifiedError(
                failed, [*_tail(proc.stderr), f"보고서를 읽지 못했습니다: {exc}"]
            ) from exc


def partition(clones: list[Clone]) -> tuple[list[Clone], list[Clone]]:
    """새 클론을 (리뷰 필수, 테스트 보고만)으로 나누고 각 목록을 정렬합니다."""
    ordered = sorted(clones, key=Clone.sort_key)
    review = [clone for clone in ordered if not clone.touches_test]
    return review, [clone for clone in ordered if clone.touches_test]


def _section(heading: str, clones: list[Clone]) -> list[str]:
    """절 하나를 만듭니다. 건이 없으면 '- 없음'입니다."""
    if not clones:
        return [heading, "- 없음"]
    return [heading, *(f"{number}. {clone}" for number, clone in enumerate(clones, 1))]


def render(sha: str, review: list[Clone], test: list[Clone]) -> str:
    """출력 전체를 만듭니다. 두 목록은 정렬된 상태로 받습니다."""
    lines = [
        f"## 새 중복 (기준: {sha[:SHORT_SHA_LEN]})",
        *_section(f"### 리뷰 필수 ({len(review)}건)", review),
        *_section(f"### 테스트 (보고만, {len(test)}건)", test),
    ]
    return "\n".join(lines)


def run(args: list[str]) -> int:
    """인자를 검증하고 새 클론 목록을 출력한 뒤 종료 코드를 돌려줍니다."""
    if not args:
        raise UsageError("작업 시작 커밋이 없습니다")
    commit, paths = args[0], args[1:] or ["."]
    sha = resolve_commit(commit)
    missing = [path for path in paths if not Path(path).exists()]
    if missing:
        raise UsageError("경로가 없습니다: " + ", ".join(missing))
    jscpd = shutil.which("jscpd")
    if jscpd is None:
        print(JSCPD_MISSING)
        return EXIT_UNVERIFIED
    review, test = partition(run_jscpd(jscpd, commit, paths, Path.cwd()))
    print(render(sha, review, test))
    return EXIT_FOUND if review else EXIT_OK


def main(argv: list[str] | None = None) -> int:
    """진입점입니다. 도메인 예외를 종료 코드와 출력 스트림으로 바꿉니다."""
    try:
        return run(sys.argv[1:] if argv is None else argv)
    except UsageError as exc:
        print(str(exc), file=sys.stderr)
        print(USAGE, file=sys.stderr)
        return EXIT_USAGE
    except UnverifiedError as exc:
        print(str(exc))
        for line in exc.tail:
            print(f"    {line}")
        return EXIT_UNVERIFIED


if __name__ == "__main__":
    sys.exit(main())
