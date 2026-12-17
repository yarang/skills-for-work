"""zai-stats — claude-zai 위임 실행의 도구 호출·컨텍스트 통계와 성능 보고서.

대화 기록(~/.claude/projects/*/<sessionId>.jsonl)에서 모델이 glm-* 인 실행을 찾아 실행마다
한 줄로 모으고(collect), 한 실행을 보여 주고(show), 여러 실행을 비교합니다(report).
Python 표준 라이브러리만 쓰며 3.11 이상에서 동작합니다. 명세: shared/docs/zai-stats.md

    zai-stats collect [--since 7d] [--project <cwd>] [--log <stream.log>]… [--db PATH]
    zai-stats show <session-id|접두사> [--json]
    zai-stats report [--since 30d] [--out report.md] [--svg chart.svg] [--baseline <날짜|session>]

종료 코드: 성공 0, 입력 없음 0(빈 보고서), 사용법 오류 2.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from zai_stats._classify import StatsError, parse_since, parse_time
from zai_stats._collect import (
    DEFAULT_DB,
    DEFAULT_MODEL_PREFIX,
    DEFAULT_PROJECTS_DIR,
    collect,
    find_run,
    load_runs,
)
from zai_stats._report import build_report, select_runs
from zai_stats._show import render_show
from zai_stats._svg import build_svg


def _path(text: str) -> Path:
    """`~` 를 펼친 경로."""
    return Path(text).expanduser()


# 하위 명령 옵션 표: argparse add_argument 에 그대로 넘긴다. 시험은 항상 --db 를 준다.
# 표라서 포맷터가 한 줄에 하나씩 펴지 않게 한다.
# fmt: off
OPTIONS = {
    "common": {
        "--db": {"type": _path, "default": DEFAULT_DB, "help": "실행 기록 파일(기본: %(default)s)"},
        "--now": {"metavar": "ISO", "help": "진행 중 판정과 기간의 기준 시각(ISO 8601). 기본: 지금"},
    },
    "collect": {
        "--since": {"default": "7d", "help": "파일 수정 시각 기준 기간: 7d, 30d, 24h, 45m, all(기본: %(default)s)"},
        "--projects-dir": {"type": _path, "default": DEFAULT_PROJECTS_DIR, "help": "대화 기록 폴더(기본: %(default)s)"},
        "--project": {"metavar": "CWD", "help": "레코드의 cwd 가 이 값과 같은 실행만"},
        "--model-prefix": {"default": DEFAULT_MODEL_PREFIX, "help": "zai 실행으로 볼 모델 접두사(기본: %(default)s)"},
        "--log": {"type": _path, "action": "append", "metavar": "STREAM_LOG",
                  "help": "--stream 로그. 끝의 EXIT 코드와 완료 초를 붙인다(collect 대상이 한 실행일 때만)"},
    },
    "show": {
        "session": {"metavar": "SESSION", "help": "session-id 또는 접두사"},
        "--json": {"action": "store_true", "help": "기록을 JSON 으로"},
    },
    "report": {
        "--since": {"default": "30d", "help": "실행 끝 시각 기준 기간(기본: %(default)s)"},
        "--out": {"type": _path, "metavar": "PATH", "help": "보고서를 이 파일에(기본: 표준 출력)"},
        "--svg": {"type": _path, "metavar": "PATH", "help": "차트 SVG 를 이 파일에"},
        "--baseline": {"metavar": "DATE|SESSION",
                       "help": "묶음 기준: 날짜(그 시각 앞/뒤) 또는 session(그 실행까지/그 다음). 기본: Skill source-map 사용 여부"},
    },
}
# fmt: on


def _now(args: argparse.Namespace) -> datetime:
    return parse_time(args.now) if args.now else datetime.now(UTC)


def _collect_command(args: argparse.Namespace) -> None:
    """대화 기록을 훑어 zai 실행을 --db 에 넣는다(같은 session_id 는 덮어쓴다)."""
    runs = collect(
        args.projects_dir,
        args.db,
        now=_now(args),
        since=parse_since(args.since),
        project=args.project,
        model_prefix=args.model_prefix,
        logs=args.log or [],
    )
    ongoing = sum(run["in_progress"] for run in runs)
    print(
        f"collect: {len(runs)}건(진행 중 {ongoing}건)을 {args.db} 에 넣었습니다"
        if runs
        else "collect: 기간 안 zai 실행이 없어 아무것도 쓰지 않았습니다"
    )


def _show_command(args: argparse.Namespace) -> None:
    """실행 하나를 사람이 읽는 목록으로(또는 --json)."""
    run = find_run(load_runs(args.db), args.session)
    print(
        json.dumps(run, ensure_ascii=False, indent=2) if args.json else render_show(run)
    )


def _report_command(args: argparse.Namespace) -> None:
    """기간 안 실행을 비교하는 Markdown 보고서와 차트 SVG."""
    runs = select_runs(load_runs(args.db), parse_since(args.since), _now(args))
    period = "전체 기간" if args.since == "all" else f"최근 {args.since}"
    report = build_report(runs, args.baseline, period)
    if args.out is None:
        print(report, end="")
    else:
        args.out.write_text(report, encoding="utf-8")
        print(f"보고서: {args.out}", file=sys.stderr)
    if args.svg is not None:
        args.svg.write_text(build_svg(runs), encoding="utf-8")
        print(f"차트: {args.svg}", file=sys.stderr)


COMMANDS = (
    ("collect", _collect_command),
    ("show", _show_command),
    ("report", _report_command),
)


def _add_options(parser: argparse.ArgumentParser, options: dict) -> None:
    for name, spec in options.items():
        parser.add_argument(name, **spec)


def build_parser() -> argparse.ArgumentParser:
    """하위 명령마다 그 명령의 옵션과 공용 옵션(OPTIONS)을 단다. 공용 옵션은 하위 명령 뒤에 온다(명세 §4)."""
    parser = argparse.ArgumentParser(
        prog="zai-stats",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for name, handler in COMMANDS:
        command = commands.add_parser(
            name, help=handler.__doc__, description=handler.__doc__
        )
        _add_options(command, {**OPTIONS[name], **OPTIONS["common"]})
        command.set_defaults(handler=handler)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """진입점. 성공 0, 사용법 오류 2."""
    args = build_parser().parse_args(argv)
    try:
        args.handler(args)
    except (StatsError, OSError) as exc:
        print(f"zai-stats: {exc}", file=sys.stderr)
        return 2
    return 0
