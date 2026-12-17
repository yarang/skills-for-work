"""차트 SVG(명세 §4 --svg) — 실행별 세 그림을 세로로 쌓은 파일 하나. 이중 축 대신 그림 셋."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from xml.sax.saxutils import escape

from zai_stats._classify import KINDS
from zai_stats._format import fmt_int
from zai_stats._report import SLOW_FIRST_EDIT_S, time_of

# 차트 색. 검증된 분류 팔레트(dataviz 스킬 references/palette.md)의 슬롯을 KINDS 차례로 하나씩.
# other 는 계열이 아니라 남은 것이므로 중립 회색.
# fmt: off
KIND_COLORS = {
    "read": "#257de0",
    "edit": "#f47230",
    "search": "#00b894",
    "build_test": "#f2a600",
    "shell_other": "#ee7fac",
    "map": "#008a17",
    "skill": "#6a4ce2",
    "tool_search": "#ec4647",
    "other": "#767676",
}
# 시간 막대의 조각: (이름, time 키)와 색. 시험은 build_test 와 같은 노랑(4번 슬롯), 개발은 그 앞 슬롯인
# aqua(search 색)이다. 노랑과 주황(edit 색)은 한 그림에서 붙여 쓰면 색각 이상에서 구분이 안 된다.

TIME_PARTS = (("dev", "dev_s"), ("test", "test_s"))
TIME_COLORS = {"dev": KIND_COLORS["search"], "test": KIND_COLORS["build_test"]}
# fmt: on
INK, INK_SOFT, AXIS = "#191919", "#666666", "#c2c2c2"  # 글자, 보조 글자, 기준선
FONT = "system-ui, sans-serif"
SVG_WIDTH, SVG_LABEL, SVG_MARGIN, SVG_BAR, SVG_GAP, SVG_ROW = 960, 270, 24, 20, 2, 34

Segment = tuple[str, float, str]  # 누적 막대 조각: (이름, 값, 색)


def _svg_text(
    x: float, y: float, text: str, size: int, fill: str = INK, anchor: str = "start"
) -> str:
    return (
        f'<text x="{x:.0f}" y="{y:.0f}" font-size="{size}" fill="{fill}" '
        f'text-anchor="{anchor}">{escape(text)}</text>'
    )


def _svg_rect(
    x: float, y: float, width: float, color: str, title: str, attrs: str
) -> str:
    """막대 조각. 수치를 <title> 에 넣어 올려 보면 보이게 한다."""
    return (
        f'<rect x="{x:.1f}" y="{y}" width="{max(width, 0.5):.1f}" height="{SVG_BAR}" '
        f'fill="{color}" {attrs}><title>{escape(title)}</title></rect>'
    )


def _chart_label(run: dict) -> str:
    """차트 행 이름: 짧은 session_id 와 제목 10자."""
    title = (run["title"] or "(제목 없음)")[:10]
    return f"{run['session_id'][:8]} {title}" + (
        " 진행 중" if run["in_progress"] else ""
    )


def _fmt_minutes(minutes: float) -> str:
    """차트의 분 눈금: 소수 첫째 자리로 고정(`12.0`)."""
    return f"{minutes:.1f}"


def _stacked_bar(
    segments: Sequence[Segment],
    y: int,
    scale: float,
    chart: str,
    fmt: Callable[[float], str] = fmt_int,
) -> str:
    """누적 막대 하나. 값이 0 인 조각은 넘기고 넘긴다(호출 쪽). 조각 사이는 SVG_GAP 만큼 비우고
    끝에 합계를 적는다. chart 는 data-bar 값(그림의 종류), fmt 은 수치를 적는 꼴이다."""
    parts, x = [], SVG_LABEL
    for index, (name, value, color) in enumerate(segments):
        width, last = value * scale, index == len(segments) - 1
        shape = ' rx="4"' if last else ""  # 끝만 둥글게, 기준선 쪽은 각지게
        attrs = f'data-bar="{chart}" data-kind="{name}"{shape}'
        parts.append(
            _svg_rect(
                x,
                y,
                width - (0 if last else SVG_GAP),
                color,
                f"{name} {fmt(value)}",
                attrs,
            )
        )
        x += width
    total = fmt(sum(value for _, value, _ in segments))
    return "".join(parts) + _svg_text(x + 8, y + 15, total, 12)


def _tools_bar(run: dict, y: int, scale: float) -> str:
    """한 실행의 kind별 누적 막대(도구 호출 수)."""
    by_kind = run["tools"]["by_kind"]
    return _stacked_bar(
        [(kind, by_kind[kind], KIND_COLORS[kind]) for kind in KINDS if by_kind[kind]],
        y,
        scale,
        "tools",
    )


def _time_bar(run: dict, y: int, scale: float) -> str:
    """한 실행의 개발·시험 누적 막대(분). time 을 재지 않은 줄은 글자만."""
    time = time_of(run)
    if not time:
        return _svg_text(SVG_LABEL + 8, y + 15, "시간 없음", 12, INK_SOFT)
    return _stacked_bar(
        [
            (name, time[key] / 60, TIME_COLORS[name])
            for name, key in TIME_PARTS
            if time.get(key)
        ],
        y,
        scale,
        "time",
        _fmt_minutes,
    )


def _first_edit_bar(run: dict, y: int, scale: float) -> str:
    """한 실행의 첫 편집까지 시간(분). 편집이 없으면 글자만."""
    seconds = run["milestones_s"]["first_edit"]
    if seconds is None:
        return _svg_text(SVG_LABEL + 8, y + 15, "편집 없음", 12, INK_SOFT)
    width, minutes = seconds * scale, seconds / 60
    attrs = 'data-bar="first-edit" rx="4"'
    bar = _svg_rect(
        SVG_LABEL,
        y,
        width,
        KIND_COLORS["read"],
        f"첫 편집까지 {_fmt_minutes(minutes)}분",
        attrs,
    )
    return bar + _svg_text(SVG_LABEL + width + 8, y + 15, _fmt_minutes(minutes), 12)


def _chart(
    title: str,
    runs: Sequence[dict],
    top: int,
    scale: float,
    bar: Callable[[dict, int, float], str],
    guide: float | None = None,
    headroom: int = 30,
) -> tuple[str, int]:
    """가로 막대 그림 하나: 제목, 행 이름, 기준선, 막대(bar 가 그린다). guide 는 기준선의 x, headroom 은 제목과 첫 행 사이. (조각, 아래쪽 y)"""
    x0, first = SVG_LABEL, top + headroom
    base = first + len(runs) * SVG_ROW - 14
    parts = [_svg_text(SVG_MARGIN, top, title, 14)]
    if guide is not None and guide <= SVG_WIDTH - x0 - SVG_MARGIN:
        parts.append(
            f'<line x1="{x0 + guide:.1f}" y1="{first - 15}" x2="{x0 + guide:.1f}" y2="{base}" '
            f'stroke="{INK_SOFT}" stroke-width="1.5" stroke-dasharray="6 4"/>'
        )
        parts.append(
            _svg_text(
                x0 + guide,
                first - 18,
                f"{SLOW_FIRST_EDIT_S // 60}분 기준",
                11,
                INK_SOFT,
                "middle",
            )
        )
    for index, run in enumerate(runs):
        y = first + index * SVG_ROW
        parts.append(_svg_text(x0 - 10, y + 15, _chart_label(run), 12, INK, "end"))
        parts.append(bar(run, y, scale))
    parts.append(
        f'<line x1="{x0}" y1="{first - 12}" x2="{x0}" y2="{base}" stroke="{AXIS}"/>'
    )
    return "".join(parts), base + 16


def _svg_legend(y: int, colors: dict[str, str]) -> str:
    """범례: 차례대로 색 조각과 이름."""
    parts = []
    for index, (name, color) in enumerate(colors.items()):
        x = SVG_MARGIN + index * 102
        parts.append(
            f'<rect x="{x}" y="{y}" width="10" height="10" rx="2" fill="{color}"/>'
        )
        parts.append(_svg_text(x + 14, y + 10, name, 12, INK_SOFT))
    return "".join(parts)


def _svg_document(parts: Sequence[str], height: int) -> str:
    """SVG 한 파일. 글꼴은 system-ui. 계열 수치의 표 보기는 보고서 표 1·표 1-2 이다."""
    head = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{SVG_WIDTH}" height="{height}" '
        f'viewBox="0 0 {SVG_WIDTH} {height}" font-family="{FONT}" role="img">'
        "<title>zai-stats 차트</title>"
        "<desc>실행별 도구 호출 수(kind별 누적), 실행별 시간(개발·시험 누적, 분), 첫 편집까지 시간(분). "
        "수치는 보고서 표 1, 표 1-2 와 같습니다.</desc>"
    )
    return head + "".join(parts) + "</svg>"


def _minutes(run: dict) -> float:
    """실행의 개발·시험 시간 합(분). time 이 없는 줄은 0."""
    time = time_of(run)
    return (time.get("dev_s", 0) + time.get("test_s", 0)) / 60


def build_svg(runs: Sequence[dict]) -> str:
    """실행별 세 그림(kind별 누적 막대, 개발·시험 누적 분, 첫 편집까지 분)을 세로로 쌓은 SVG 한 파일."""
    plot = (
        SVG_WIDTH - SVG_LABEL - SVG_MARGIN - 48
    )  # 막대가 그려질 폭(끝 숫자 자리 제외)
    if not runs:
        return _svg_document(
            [_svg_text(SVG_MARGIN, 40, "기간 안 실행이 없습니다", 14)], 64
        )
    tool_scale = plot / (max(run["tools"]["total"] for run in runs) or 1)
    edit_scale = plot / max(run["milestones_s"]["first_edit"] or 1 for run in runs)
    time_scale = plot / (max(_minutes(run) for run in runs) or 1)
    tools, bottom = _chart(
        "실행별 도구 호출 수 — kind별 누적",
        runs,
        20,
        tool_scale,
        _tools_bar,
        headroom=76,
    )
    top = bottom + 30  # 시간 그림: 제목 아래에 자체 범례를 둔다
    times, bottom = _chart(
        "실행별 시간 — 분", runs, top, time_scale, _time_bar, headroom=76
    )
    edits, bottom = _chart(
        "첫 편집까지 — 분",
        runs,
        bottom + 30,
        edit_scale,
        _first_edit_bar,
        SLOW_FIRST_EDIT_S * edit_scale,
    )
    return _svg_document(
        [
            tools,
            _svg_legend(36, KIND_COLORS),
            times,
            _svg_legend(top + 16, TIME_COLORS),
            edits,
        ],
        bottom,
    )
