"""보고서(명세 §4) — 표 1·1-2·2·3 과 개선 신호를 Markdown 으로."""

from __future__ import annotations

import statistics
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta

from zai_stats._classify import (
    BASELINE_DATE,
    KINDS,
    parse_time,
    parse_utc,
)
from zai_stats._collect import find_run
from zai_stats._format import fmt_clock, fmt_duration, fmt_int, fmt_pct, ratio
from zai_stats._time import API_STALL_S, PHASES

MAP_SKILL = "source-map"
# 개선 신호 판정 기준(명세 §4): 첫 편집까지 상한(초), 지도 비율 하한, 전체 읽기에서 걸리는 줄 수,
# 같은 파일 읽기 수 상한, 규칙 하나에 적는 파일 수, 시험 실행 비율 상한, 탐색 단계 비율 상한.
SLOW_FIRST_EDIT_S, LOW_MAP_SHARE, BIG_FILE_LINES, REPEATED_READS, SIGNAL_EXAMPLES = (
    1200,
    0.3,
    2000,
    5,
    5,
)
HIGH_TEST_SHARE, LONG_EXPLORE_SHARE = 0.4, 0.3

# 표라서 포맷터가 한 줄에 하나씩 펴지 않게 한다.
# fmt: off
RUN_COLUMNS = (
    "제목",
    "시작",
    "실행 시간",
    "첫 편집까지",
    "도구 합계",
    "지도 비율",
    "범위 읽기 비율",
    "최대 컨텍스트",
    "개발/시험",
)
TOKEN_LABELS = (
    ("input", "입력 토큰"),
    ("output", "출력 토큰"),
    ("cache_creation", "캐시 생성"),
    ("cache_read", "캐시 읽기"),
)
FILE_COLUMNS = ("파일", "읽은 횟수", "결과 글자", "점유율", "읽은 실행 수")
TIME_TITLE = "표 1-2 시간"
TIME_COLUMNS = ("제목", "개발", "시험", "시험 비율", "API 정체", "탐색", "개발 단계", "마무리")
TIME_NOTES = (
    "개발 = 모델 시간 + 읽기·편집·탐색·지도·Skill 실행, 시험 = 빌드·시험 실행. 시험 비율 = 시험 / (개발 + 시험).",
    f"API 정체 = 입력을 받은 뒤 {API_STALL_S // 60}분을 넘게 걸린 응답. 개발 시간에 넣지 않는다.",
    "도구 실행 시간은 호출마다 따로 재어 더한다. 한 응답에 도구가 여럿이면(병렬 호출) 합계가 벽시계 시간을 넘을 수 있다.",
)
# 표 2 의 지표: (이름, 실행에서 값 꺼내기, 보여 주는 법). None 값은 중앙값에서 뺀다.
METRICS = (
    ("실행 시간", lambda run: run["duration_s"], fmt_duration),
    ("첫 편집까지", lambda run: run["milestones_s"]["first_edit"], fmt_duration),
    ("도구 합계", lambda run: run["tools"]["total"], fmt_int),
    *(
        (kind, (lambda run, kind=kind: run["tools"]["by_kind"][kind]), fmt_int)
        for kind in KINDS
    ),
    ("지도 비율", lambda run: run["ratios"]["map_share_of_locate"], fmt_pct),
    ("범위 읽기 비율", lambda run: run["ratios"]["ranged_read_share"], fmt_pct),
    ("최대 컨텍스트", lambda run: run["context"]["peak_context_tokens"], fmt_int),
    *(
        (label, (lambda run, key=key: run["tokens"][key]), fmt_int)
        for key, label in TOKEN_LABELS
    ),
)
# fmt: on


def select_runs(
    runs: Sequence[dict], since: timedelta | None, now: datetime
) -> list[dict]:
    """기간 안 실행(끝 시각 기준)을 시작 시각순으로."""
    cutoff = now - since if since else None
    picked = [
        run for run in runs if cutoff is None or parse_utc(run["ended_at"]) >= cutoff
    ]
    return sorted(picked, key=lambda run: run["started_at"])


def _uses_map(run: dict) -> bool:
    return MAP_SKILL in run["tools"]["skills"]


def split_runs(
    runs: Sequence[dict], baseline: str | None
) -> tuple[str, list[dict], str, list[dict]]:
    """비교 묶음 (이름, 실행들) 둘. baseline 이 없으면 Skill source-map 사용 여부, 날짜면 그 시각 앞/뒤,
    session 이면 그 실행까지/그 다음. runs 는 시작 시각순이라 앞 묶음은 앞쪽부터 연속한다."""
    if baseline is None:
        used, unused = [], []
        for run in runs:
            (used if _uses_map(run) else unused).append(run)
        return "source-map 사용", used, "source-map 미사용", unused
    if BASELINE_DATE.fullmatch(baseline):
        at = parse_time(baseline)
        cut = sum(parse_utc(run["started_at"]) < at for run in runs)
        names = f"{baseline} 앞", f"{baseline} 뒤"
    else:
        cut = [run["session_id"] for run in runs].index(
            find_run(runs, baseline)["session_id"]
        ) + 1
        names = f"{baseline}까지", f"{baseline} 다음"
    return names[0], list(runs[:cut]), names[1], list(runs[cut:])


def _cell(text: object) -> str:
    """Markdown 표 칸과 줄: `|` 와 줄바꿈을 무력화한다."""
    return str(text).replace("|", "\\|").replace("\n", " ")


def _table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    """Markdown 표 줄. 첫 열은 왼쪽, 나머지 열은 오른쪽 정렬. 행이 없으면 빈 행 하나."""
    rule = "|:---|" + "---:|" * (len(headers) - 1)
    body = list(rows) or [["—"] * len(headers)]
    return ["| " + " | ".join(headers) + " |", rule] + [
        "| " + " | ".join(_cell(cell) for cell in row) + " |" for row in body
    ]


def _run_label(run: dict) -> str:
    """보고서에서 실행을 가리키는 이름: 제목 40자 와 짧은 session_id."""
    title = (run["title"] or "(제목 없음)")[:40]
    mark = " · 진행 중" if run["in_progress"] else ""
    return f"{title} ({run['session_id'][:8]}{mark})"


def time_of(run: dict) -> dict:
    """실행의 time 항목. time 을 재기 전에 모은 줄은 빈 항목(칸은 `—`, 시간 신호 없음)."""
    return run.get("time") or {}


def _run_row(run: dict) -> list[str]:
    """표 1 한 행(RUN_COLUMNS 차례). kind별 수와 토큰은 표 1 에 두지 않고 show 와 JSON 에만 있다."""
    ratios, time = run["ratios"], time_of(run)
    return [
        _run_label(run),
        fmt_clock(run["started_at"], "%m-%d %H:%M"),
        fmt_duration(run["duration_s"]),
        fmt_duration(run["milestones_s"]["first_edit"]),
        fmt_int(run["tools"]["total"]),
        fmt_pct(ratios["map_share_of_locate"]),
        fmt_pct(ratios["ranged_read_share"]),
        fmt_int(run["context"]["peak_context_tokens"]),
        f"{fmt_duration(time.get('dev_s'))}/{fmt_duration(time.get('test_s'))}",
    ]


def _stalls(time: dict) -> str:
    """API 정체를 `2회·24분` 꼴로. 없으면 빈 문자열."""
    count, total = time.get("api_stalls"), time.get("api_stall_s")
    return f"{count}회·{round(total / 60)}분" if count else ""


def _time_row(run: dict) -> list[str]:
    """표 1-2 한 행(TIME_COLUMNS 차례)."""
    time = time_of(run)
    phases = time.get("phases_s", {})
    return [
        _run_label(run),
        fmt_duration(time.get("dev_s")),
        fmt_duration(time.get("test_s")),
        fmt_pct(time.get("test_share")),
        _stalls(time) or "—",
        *(fmt_duration(phases.get(key)) for key in PHASES),
    ]


def _median(
    runs: Sequence[dict], get: Callable[[dict], object], fmt: Callable[[object], str]
) -> str:
    """값이 None 인 실행은 빼고 중앙값. 값이 없으면 `—`."""
    values = [value for value in (get(run) for run in runs) if value is not None]
    return fmt(statistics.median(values)) if values else "—"


def _file_rows(runs: Sequence[dict], limit: int = 10) -> list[list[str]]:
    """표 3: 실행들의 읽기 기록을 파일별로 모아 결과 글자가 많은 순으로."""
    totals: dict[str, dict] = {}
    for run in runs:
        for path, calls, chars in run["context"]["read"]["top_files"]:
            entry = totals.setdefault(path, {"calls": 0, "chars": 0, "runs": 0})
            entry["calls"] += calls
            entry["chars"] += chars
            entry["runs"] += 1
    whole = sum(entry["chars"] for entry in totals.values())
    ranked = sorted(totals.items(), key=lambda item: (-item[1]["chars"], item[0]))[
        :limit
    ]
    return [
        [
            path,
            fmt_int(e["calls"]),
            fmt_int(e["chars"]),
            fmt_pct(ratio(e["chars"], whole)),
            fmt_int(e["runs"]),
        ]
        for path, e in ranked
    ]


def _examples(rule: str, found: Sequence[tuple[str, int]], unit: str) -> list[str]:
    """규칙 하나에 걸린 (파일, 수) 를 많은 것부터 SIGNAL_EXAMPLES 개만 `파일 9번` 꼴로 적는다."""
    if not found:
        return []
    ranked = sorted(found, key=lambda item: (-item[1], item[0]))
    shown = ", ".join(
        f"{path} {fmt_int(amount)}{unit}" for path, amount in ranked[:SIGNAL_EXAMPLES]
    )
    more = (
        f" 외 {len(found) - SIGNAL_EXAMPLES}개" if len(found) > SIGNAL_EXAMPLES else ""
    )
    return [f"{rule}: {shown}{more}"]


def _file_signals(read: dict) -> list[str]:
    """전체 읽기에서 줄 수를 알 수 있고 그 파일이 큰 경우, 같은 파일을 5번 넘게 읽은 경우."""
    big = [
        (path, lines)
        for path, lines in read["line_counts"].items()
        if lines >= BIG_FILE_LINES
    ]
    repeated = [
        (path, calls) for path, calls, _ in read["top_files"] if calls > REPEATED_READS
    ]
    return _examples("큰 파일 전체 읽기", big, "줄") + _examples(
        "같은 파일 반복 읽음", repeated, "번"
    )


def explore_share(time: dict) -> float | None:
    """탐색 단계가 전체(단계 셋의 합)에서 차지하는 비율."""
    phases = time.get("phases_s", {})
    return ratio(phases.get("explore", 0), sum(phases.values()))


def _time_signals(time: dict) -> list[str]:
    """시간 규칙: 시험 실행 비율, 탐색 단계 비율, API 정체."""
    share, explore = time.get("test_share"), explore_share(time)
    signals = []
    if share is not None and share > HIGH_TEST_SHARE:
        signals.append(f"시험 실행 {HIGH_TEST_SHARE:.0%} 초과: {fmt_pct(share)}")
    if explore is not None and explore > LONG_EXPLORE_SHARE:
        signals.append(f"탐색 {LONG_EXPLORE_SHARE:.0%} 초과: {fmt_pct(explore)}")
    if _stalls(time):
        signals.append(f"API 정체 {_stalls(time)}")
    return signals


def improvement_signals(run: dict) -> list[str]:
    """'개선 신호' 규칙(명세 §4)에 걸린 이유. 걸린 것만 적고 추측은 쓰지 않는다."""
    first_edit, share = (
        run["milestones_s"]["first_edit"],
        run["ratios"]["map_share_of_locate"],
    )
    reasons = []
    if first_edit is not None and first_edit > SLOW_FIRST_EDIT_S:
        reasons.append(
            f"첫 편집까지 {SLOW_FIRST_EDIT_S // 60}분 초과: {fmt_duration(first_edit)}"
        )
    if share is not None and share < LOW_MAP_SHARE:
        reasons.append(f"지도 비율 낮음: {fmt_pct(share)}")
    reasons += _file_signals(run["context"]["read"])
    if not _uses_map(run):
        reasons.append("source-map 없음")
    return reasons + _time_signals(time_of(run))


def _signal_lines(runs: Sequence[dict]) -> list[str]:
    """개선 신호 절: 걸린 실행마다 이름과 이유를 적는다."""
    lines = []
    for run in runs:
        reasons = improvement_signals(run)
        if reasons:
            lines.append(f"- {_cell(_run_label(run))}")
            lines += [f"  - {reason}" for reason in reasons]
    return lines or ["- 걸린 실행이 없습니다."]


def build_report(runs: Sequence[dict], baseline: str | None, period: str) -> str:
    """기간 안 실행을 비교하는 Markdown 보고서. runs 는 시작 시각순(select_runs)."""
    finished = [run for run in runs if not run["in_progress"]]
    name_a, group_a, name_b, group_b = split_runs(finished, baseline)
    basis = f"{name_a} / {name_b}" if baseline else "Skill source-map 사용 여부"
    lines = [
        "# zai-stats 보고서",
        "",
        f"- 기간: {period} · 실행 {len(runs)}건 · 묶음 기준: {basis}",
        f"- {name_a} {len(group_a)}건 · {name_b} {len(group_b)}건",
    ]
    if len(runs) > len(finished):
        lines.append(
            f"- 진행 중 {len(runs) - len(finished)}건은 표 1, 표 1-2 와 차트에만 나타나고 묶음 비교와 개선 신호에서는 뺍니다."
        )
    if not runs:
        lines.append("- 기간 안 실행이 없습니다.")
    medians = [["실행 수", fmt_int(len(group_a)), fmt_int(len(group_b))]]
    medians += [
        [name, _median(group_a, get, fmt), _median(group_b, get, fmt)]
        for name, get, fmt in METRICS
    ]
    sections = [
        ("표 1 실행별", RUN_COLUMNS, [_run_row(run) for run in runs], ()),
        (TIME_TITLE, TIME_COLUMNS, [_time_row(run) for run in runs], TIME_NOTES),
        (
            "표 2 묶음 비교(중앙값)",
            ["지표", f"{name_a} ({len(group_a)}건)", f"{name_b} ({len(group_b)}건)"],
            medians,
            (),
        ),
        (
            "표 3 컨텍스트를 가장 많이 채운 파일 상위 10",
            FILE_COLUMNS,
            _file_rows(runs),
            (),
        ),
    ]
    for title, headers, rows, notes in sections:
        lines += ["", f"## {title}", ""] + _table(headers, rows)
        lines += [f"- {note}" for note in notes]
    lines += ["", "## 개선 신호", ""] + _signal_lines(group_a + group_b)
    return "\n".join(lines) + "\n"
