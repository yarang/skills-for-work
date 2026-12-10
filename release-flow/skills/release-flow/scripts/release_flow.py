#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["packaging>=26.4,<27", "pydantic>=2.14.4,<3", "regex>=2026.12.8,<2027", "tomli-w>=1.2.0,<2"]
# ///
"""release-flow CLI 진입점 (설계서 C1, C15).

얇은 조립 계층입니다. 계산은 `rf.plan`·`rf.render`·`rf.scan`·`rf.gitq`에 맡기고 여기서는
인자를 파싱해 입력을 읽고, 결과를 stdout에 쓰고, 예외를 종료 코드로 바꿉니다.

- 자기 디렉터리를 다른 import보다 먼저 `sys.path[0]`에 넣고 `from rf import ...` (C1)
- 서드파티 import가 `ImportError`이면 stderr에 안내를 쓰고 종료 3 (C1)
- `[-v]` 로깅: 기본 WARNING, `-v`면 INFO. 핸들러는 여기서만 설정 (C15)
- 종료 코드: scan 0/1/3, validate 0/1/2/4, plan 0/1/2/3/4, render 0/2.
  없는 파일·디렉터리, UTF-8로 읽을 수 없는 입력 파일, argparse 오류는 2, 잡지 못한 예외는 3 (C15)
- 어떤 명령도 파일을 쓰지 않습니다 (C15)
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TypeAlias

_PROG = "release_flow.py"
# 종료 코드 (C15). 3은 확인 못 함(unverified)이고 잡지 못한 예외와 값이 같습니다.
_OK = 0
_WARNING = 1
_USAGE = 2
_UNVERIFIED = 3
_STDIN = "-"
_STDIN_SOURCE = "stdin"
_SPEC_FILENAME = "release-flow.toml"
_WORKING_DIRECTORY = "."
_NO_SOURCE = ""  # 명세가 없을 때의 출처. build_plan이 "inferred"·"none"으로 정합니다.
_FILE_OR_STDIN = "FILE|-"
_MISSING_DEPENDENCIES = "의존성이 없습니다. uv run --script로 실행하세요"

sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    from rf import plan, render, scan
    from rf.errors import GitUnavailableError, LevelsError, ReleaseFlowError, SpecError
    from rf.gitq import Git, open_git
    from rf.report import SEVERITY, OpenQuestion, ValidationIssue
except ImportError as e:
    sys.stderr.write(f"{_MISSING_DEPENDENCIES} ({e})\n")
    raise SystemExit(_UNVERIFIED)

logger = logging.getLogger(__name__)

_Outcome: TypeAlias = "tuple[str | None, int]"
"""명령 하나의 결과: stdout에 쓸 텍스트(쓰지 않으면 None)와 종료 코드."""


class _UnreadableInput(Exception):
    """입력 파일·stdin을 UTF-8 텍스트로 읽지 못했습니다. 다른 못 쓴 입력과 같이 종료 2입니다 (C15)."""


# ── 진입점 ──


def main(argv: Sequence[str] | None = None) -> int:
    """`[-v] scan|validate|plan|render ...`를 실행하고 종료 코드를 돌려줍니다.

    읽을 수 없는 입력은 다른 못 쓴 입력과 같이 2입니다 (C15). 잡지 못한 예외는 트레이스백을
    stderr의 로그로 남기고 3입니다 (C15). 핸들러를 두기 전에 난 예외도 logging의 기본
    핸들러가 stderr에 씁니다.
    """
    try:
        args = _build_parser().parse_args(argv)
        _configure_logging(args.verbose)
        logger.info("%s 명령을 시작합니다", args.command)
        text, code = _dispatch(args)
        _emit(text)
        return code
    except _UnreadableInput as e:
        return _rejected(e)[1]
    except Exception:
        logger.exception("잡지 못한 예외로 종료합니다")
        return _UNVERIFIED


def _configure_logging(verbose: bool) -> None:
    """로그는 stderr로만 남깁니다. 기본 WARNING, `-v`면 INFO (C15). 핸들러는 여기서만 둡니다."""
    logging.basicConfig(
        level=logging.INFO if verbose else logging.WARNING,
        format="%(levelname)s %(message)s",
        stream=sys.stderr,
    )


# ── 인자 (C15) ──


def _build_parser() -> argparse.ArgumentParser:
    """C15 사용법 줄 그대로의 인자 골격. 없는 파일·디렉터리는 argparse 오류(2)로 거절합니다."""
    parser = argparse.ArgumentParser(
        prog=_PROG,
        description="저장소를 읽기만 하고 릴리스 계획을 stdout으로 내보냅니다. 파일을 쓰지 않습니다.",
    )
    parser.add_argument(
        "-v", "--verbose", action="store_true", help="INFO 로그를 stderr에 남깁니다"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    _add_repo(commands.add_parser("scan", help="매니페스트에서 추정한 명세를 TOML로 출력합니다"))
    validate_parser = commands.add_parser("validate", help="명세 검사 결과를 JSON으로 출력합니다")
    validate_parser.add_argument(
        "--spec",
        type=_file_or_stdin,
        required=True,
        metavar=_FILE_OR_STDIN,
        help="명세 파일. -는 stdin",
    )
    plan_parser = commands.add_parser("plan", help="릴리스 계획을 plan.json으로 출력합니다")
    _add_repo(plan_parser)
    plan_parser.add_argument(
        "--spec",
        type=_file_or_stdin,
        metavar=_FILE_OR_STDIN,
        help="명세 파일. 생략하면 <repo>/release-flow.toml이 있을 때만 씁니다",
    )
    plan_parser.add_argument(
        "--levels", type=_existing_file, metavar="FILE", help="모델이 작성한 levels.json"
    )
    render_parser = commands.add_parser("render", help="plan.json을 마크다운 계획표로 출력합니다")
    render_parser.add_argument(
        "--plan",
        type=_file_or_stdin,
        required=True,
        metavar=_FILE_OR_STDIN,
        help="plan.json. -는 stdin",
    )
    return parser


def _add_repo(parser: argparse.ArgumentParser) -> None:
    """`--repo DIR`. 기본값은 현재 디렉터리입니다 (C15)."""
    parser.add_argument(
        "--repo",
        type=_existing_dir,
        default=_WORKING_DIRECTORY,
        metavar="DIR",
        help="저장소 경로 (기본값: 현재 디렉터리)",
    )


def _existing_dir(text: str) -> Path:
    """`--repo`의 값: 있어야 하는 디렉터리."""
    return _existing(Path(text), "디렉터리", Path.is_dir)


def _existing_file(text: str) -> Path:
    """`--levels`의 값: 있어야 하는 파일."""
    return _existing(Path(text), "파일", Path.is_file)


def _existing(path: Path, kind: str, is_there: Callable[[Path], bool]) -> Path:
    """있어야 하는 경로입니다. 없으면 argparse 오류(2)로 거절합니다 (C15)."""
    if not is_there(path):
        raise argparse.ArgumentTypeError(f"경로가 없습니다 ({kind}): {path}")
    return path


def _file_or_stdin(text: str) -> str:
    """`--spec`·`--plan`의 값: `-`는 stdin이고 그 밖은 있어야 하는 파일.

    `-`를 그대로 구분해 넘겨야 해서 `Path`가 아니라 문자열을 돌려줍니다.
    """
    if text != _STDIN:
        _existing_file(text)
    return text


def _dispatch(args: argparse.Namespace) -> _Outcome:
    """서브커맨드를 실행합니다. 값의 변환과 존재 확인은 argparse의 `type`이 이미 했습니다."""
    if args.command == "scan":
        return _scan(args.repo)
    if args.command == "validate":
        return _validate(args.spec)
    if args.command == "plan":
        return _plan(args.repo, args.spec, args.levels)
    return _render(args.plan)


# ── 입출력 ──


def _emit(text: str | None) -> None:
    """stdout에 쓰는 유일한 곳입니다. None이나 빈 텍스트는 쓰지 않습니다."""
    if text:
        sys.stdout.write(text)


def _read(source: str | Path) -> str:
    """파일이나 stdin(`-`)의 UTF-8 텍스트. `-`는 같은 내용이 파일로 온 것과 똑같이 읽습니다.

    파일을 읽지 못하거나(OSError) UTF-8이 아니면(UnicodeDecodeError) `_UnreadableInput`입니다.
    """
    try:
        if isinstance(source, str) and source == _STDIN:
            return sys.stdin.buffer.read().decode("utf-8")
        return Path(source).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise _UnreadableInput(f"입력을 UTF-8 텍스트로 읽을 수 없습니다 ({source}): {e}") from e


def _rejected(error: Exception) -> _Outcome:
    """입력이 거절된 명령: stdout에 쓸 것이 없고 종료 2입니다. 이유는 로그로 남깁니다."""
    logger.warning("%s", error)
    return None, _USAGE


# ── 서브커맨드 ──


def _scan(repo: Path) -> _Outcome:
    """추정한 명세를 TOML로 씁니다. 단위가 없으면 쓰지 않고 3입니다.

    질문은 stdout에 실리지 않으므로 종료 코드의 이유를 로그로 남깁니다.
    """
    inferred, questions = scan.infer_spec(repo)
    if inferred is None:
        logger.warning("단위를 찾지 못했습니다: %s", repo)
        return None, _UNVERIFIED
    for question in questions:
        logger.warning("%s", question.message)
    return scan.to_toml(inferred), _question_exit(questions)


def _question_exit(questions: Sequence[OpenQuestion]) -> int:
    """질문이 없으면 0, warn만 있으면 1, unverified가 있으면 3 (C15 scan)."""
    severities = {SEVERITY[question.code] for question in questions}
    if "unverified" in severities:
        return _UNVERIFIED
    return _WARNING if "warn" in severities else _OK


def _validate(spec: str) -> _Outcome:
    """`validate --spec FILE|-`: `{"errors": [...], "warnings": [...]}` (indent 2)."""
    issues, code = plan.run_validate(_read(spec))
    return json.dumps(_issue_lists(issues), indent=2) + "\n", code


def _issue_lists(issues: Sequence[ValidationIssue]) -> dict[str, list[dict[str, object]]]:
    """심각도별 이슈 목록. 키 순서는 "errors", "warnings"입니다."""
    return {
        key: [issue.model_dump() for issue in issues if issue.severity == severity]
        for key, severity in (("errors", "error"), ("warnings", "warning"))
    }


def _plan(repo: Path, spec: str | None, levels: Path | None) -> _Outcome:
    """`plan --repo DIR [--spec FILE|-] [--levels FILE]`: plan.json.

    명세나 levels.json이 거절되면 쓰지 않고 2입니다.
    """
    try:
        levels_file = None if levels is None else plan.parse_levels(_read(levels))
        spec_text, spec_source = _spec_input(repo, spec)
        built = plan.build_plan(repo, spec_text, spec_source, levels_file, _git_or_none(repo))
    except (SpecError, LevelsError) as e:
        return _rejected(e)
    return plan.dump_plan(built), plan.exit_code(built)


def _spec_input(repo: Path, spec: str | None) -> tuple[str | None, str]:
    """`build_plan`에 넘길 (명세 텍스트, 출처).

    `--spec FILE`이면 그 파일과 경로, `--spec -`이면 stdin과 "stdin"입니다. `--spec`이 없으면
    `<repo>/release-flow.toml`이 있을 때만 그 파일을 씁니다.
    """
    if spec is not None:
        return _read(spec), _STDIN_SOURCE if spec == _STDIN else spec
    default_spec = repo / _SPEC_FILENAME
    if default_spec.is_file():
        return _read(default_spec), _SPEC_FILENAME
    return None, _NO_SOURCE


def _git_or_none(repo: Path) -> Git | None:
    """`open_git`이 실패하면 `git=None`을 넘깁니다 (C15). 질문은 build_plan이 남깁니다."""
    try:
        return open_git(repo)
    except GitUnavailableError as e:
        logger.info("git을 사용할 수 없어 영향 분석을 건너뜁니다: %s", e)
        return None


def _render(source: str) -> _Outcome:
    """`render --plan FILE|-`: 계획 마크다운. plan.json이 잘못되면 쓰지 않고 2입니다."""
    try:
        loaded = plan.load_plan(_read(source))
    except ReleaseFlowError as e:
        return _rejected(e)
    return render.render(loaded), _OK


if __name__ == "__main__":
    raise SystemExit(main())
