"""값 계산과 보이는 꼴 — 초·비율, 천 단위 쉼표, `1h 21m`, 퍼센트, 시각."""

from __future__ import annotations

from datetime import timedelta

from zai_stats._classify import parse_utc


def ratio(part: int, whole: int) -> float | None:
    """비율. 나눌 수가 0이면 None(판정할 수 없음)."""
    return part / whole if whole else None


def seconds(delta: timedelta) -> int:
    return int(delta.total_seconds())


def fmt_int(value: float | None) -> str:
    """천 단위 쉼표. 중앙값이 정수로 떨어지지 않을 때만 소수 첫째 자리."""
    if value is None:
        return "—"
    return f"{int(value):,}" if float(value).is_integer() else f"{value:,.1f}"


def fmt_duration(seconds: float | None) -> str:
    """초를 `1h 21m` 꼴로. 1시간 미만은 `21m`, 1분 미만은 `40s`."""
    if seconds is None:
        return "—"
    minutes = int(seconds) // 60
    if minutes < 60:
        return f"{minutes}m" if minutes else f"{int(seconds)}s"
    return f"{minutes // 60}h {minutes % 60}m"


def fmt_pct(ratio: float | None) -> str:
    """비율을 퍼센트(정수)로."""
    return "—" if ratio is None else f"{ratio:.0%}"


def fmt_clock(stamp: str, pattern: str = "%Y-%m-%d %H:%M:%SZ") -> str:
    """runs.jsonl 의 ISO 시각을 사람이 읽는 꼴로."""
    return parse_utc(stamp).strftime(pattern)
