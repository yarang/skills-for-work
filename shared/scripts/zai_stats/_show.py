"""show(명세 §4) — 실행 하나를 사람이 읽는 목록으로."""

from __future__ import annotations

from zai_stats._classify import KINDS, MILESTONES
from zai_stats._format import fmt_clock, fmt_duration, fmt_int
from zai_stats._report import RUN_COLUMNS, TOKEN_LABELS, _run_row

# 표 1 이 21열이라 kind별 수와 토큰 4종을 뺐다. 둘은 show 와 JSON 에만 둔다.
DETAIL_COLUMNS = (*KINDS, *(label for _, label in TOKEN_LABELS))


def _detail_row(run: dict) -> list[str]:
    """show 에만 있는 칸(DETAIL_COLUMNS 차례): kind별 수와 토큰 4종."""
    return [fmt_int(count) for count in run["tools"]["by_kind"].values()] + [
        fmt_int(run["tokens"][key]) for key, _ in TOKEN_LABELS
    ]


def render_show(run: dict) -> str:
    """실행 하나를 사람이 읽는 목록으로. 지표는 보고서 표 1(RUN_COLUMNS) 과 같고,
    거기서 뺀 kind별 수와 토큰 4종을 더한다."""
    tools, read, code = run["tools"], run["context"]["read"], run["exit_code"]
    rows = [
        ("session_id", run["session_id"]),
        ("제목", run["title"] or "(제목 없음)"),
        (
            "상태",
            "진행 중"
            if run["in_progress"]
            else f"끝남 · EXIT {code if code is not None else '없음'}",
        ),
        ("모델", f"{run['model']} · CLI {run['cli_version']}"),
        ("cwd", run["cwd"]),
        ("기간", f"{fmt_clock(run['started_at'])} ~ {fmt_clock(run['ended_at'])}"),
        ("턴", fmt_int(run["turns"])),
        ("도구 오류", fmt_int(tools["errors"])),
        (
            "결과 글자",
            " · ".join(
                f"{kind} {fmt_int(chars)}"
                for kind, chars in run["context"]["result_chars_by_kind"].items()
                if chars
            )
            or "—",
        ),
        (
            "지도 도구",
            " · ".join(
                f"{name} {count}" for name, count in tools["map_by_tool"].items()
            )
            or "—",
        ),
        ("읽기", f"범위 {read['ranged']} · 전체 {read['whole_file']}"),
        (
            "마일스톤",
            " · ".join(
                f"{label} {fmt_duration(run['milestones_s'][key])}"
                for key, _, label in MILESTONES
            ),
        ),
        ("Skills", ", ".join(tools["skills"]) or "—"),
        ("경고", fmt_int(run["warnings"])),
    ]
    columns = (*RUN_COLUMNS[1:], *DETAIL_COLUMNS)
    values = (*_run_row(run)[1:], *_detail_row(run))
    rows += list(zip(columns, values, strict=True))
    return "\n".join(f"{label}: {value}" for label, value in rows)
