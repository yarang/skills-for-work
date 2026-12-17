"""zai-stats 의 구현 패키지. 진입점은 shared/scripts/zai-stats 하나이고, 바깥은 __all__ 의 이름만 쓴다."""

from zai_stats._classify import (
    KINDS,
    StatsError,
    classify_tool,
    parse_session,
    parse_since,
    parse_time,
    parse_utc,
    read_jsonl,
)
from zai_stats._cli import build_parser, main
from zai_stats._collect import (
    build_run,
    collect,
    find_run,
    find_sessions,
    load_runs,
    merge_runs,
    read_stream_logs,
    write_jsonl,
)
from zai_stats._format import fmt_clock, fmt_duration, fmt_int, fmt_pct
from zai_stats._report import (
    build_report,
    improvement_signals,
    select_runs,
    split_runs,
)
from zai_stats._show import render_show
from zai_stats._svg import build_svg

__all__ = [
    "KINDS",
    "StatsError",
    "build_parser",
    "build_report",
    "build_run",
    "build_svg",
    "classify_tool",
    "collect",
    "find_run",
    "find_sessions",
    "fmt_clock",
    "fmt_duration",
    "fmt_int",
    "fmt_pct",
    "improvement_signals",
    "load_runs",
    "main",
    "merge_runs",
    "parse_session",
    "parse_since",
    "parse_time",
    "parse_utc",
    "read_jsonl",
    "read_stream_logs",
    "render_show",
    "select_runs",
    "split_runs",
    "write_jsonl",
]
