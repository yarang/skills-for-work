"""실행 하나의 통계(명세 §3)와 수집 — Session → runs.jsonl 한 줄, DB 읽기·쓰기, collect."""

from __future__ import annotations

import json
import os
import re
from collections import Counter
from collections.abc import Sequence
from datetime import datetime, timedelta
from pathlib import Path

from zai_stats._classify import (
    KINDS,
    MAP_TOOL_PREFIX,
    MILESTONES,
    Response,
    Session,
    StatsError,
    ToolCall,
    ToolResult,
    as_obj,
    as_text,
    join_calls,
    parse_session,
    read_jsonl,
    unique_responses,
)
from zai_stats._format import ratio, seconds
from zai_stats._time import build_time

SCHEMA = 1
DEFAULT_DB = "~/.local/share/zai-stats/runs.jsonl"  # `~` 는 CLI 경계(_path)에서 펼친다
DEFAULT_PROJECTS_DIR = "~/.claude/projects"
DEFAULT_MODEL_PREFIX = "glm-"
IN_PROGRESS_WINDOW_S = 300  # 마지막 레코드가 기준 시각으로부터 이 초 안이면 진행 중
LOG_TAIL_BYTES = 4096  # --stream 로그에서 읽는 끝부분
LARGEST_RESULTS = 5  # context.largest_results 에 남기는 수
READ_PATH_KEYS = ("file_path", "notebook_path")
TARGET_KEYS = (
    "file_path",
    "notebook_path",
    "pattern",
    "command",
    "skill",
    "query",
    "symbol",
    "task",
    "path",
)
TOKEN_KEYS = {
    "input_tokens": "input",
    "output_tokens": "output",  # message.usage 필드 → tokens 키
    "cache_creation_input_tokens": "cache_creation",
    "cache_read_input_tokens": "cache_read",
}
EXIT_LINE = re.compile(r"^EXIT (\d+)$", re.MULTILINE)  # --stream 로그 끝
DONE_LINE = re.compile(r"── (?:완료|실패) \((\d+)초\) ──")  # --stream 로그 끝

Joined = list[tuple[ToolCall, ToolResult]]  # 호출과 그 결과를 짝지은 것


def _stamp(stamp: datetime) -> str:
    """runs.jsonl 에 적는 시각(초 단위 UTC)."""
    return stamp.isoformat(timespec="seconds").replace("+00:00", "Z")


def as_int(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


# --- 실행 하나의 통계(명세 §3) ---------------------------------------------------


def _tools(joined: Joined) -> dict:
    """tools 항목: 합계, kind별 수, 지도 도구별 수, Skill 목록, 오류 수."""
    calls = [call for call, _ in joined]
    by_kind = Counter(call.kind for call in calls)
    map_tools = Counter(
        call.name[len(MAP_TOOL_PREFIX) :] for call in calls if call.kind == "map"
    )
    return {
        "total": len(calls),
        "by_kind": {kind: by_kind[kind] for kind in KINDS},
        "map_by_tool": dict(
            sorted(map_tools.items(), key=lambda item: (-item[1], item[0]))
        ),
        "skills": list(
            dict.fromkeys(
                as_text(call.args.get("skill"))
                for call in calls
                if call.kind == "skill"
            )
        ),
        "errors": sum(result.is_error for _, result in joined),
    }


def _is_ranged(call: ToolCall) -> bool:
    """범위 읽기 = input 에 offset 또는 limit 이 있는 Read."""
    return "offset" in call.args or "limit" in call.args


def _relative(path: str, cwd: str) -> str:
    """파일 경로를 cwd 기준 상대 경로로(다른 복제에서도 한 파일로 모이게). cwd 밖이면 그대로."""
    norm, base = os.path.normpath(path), os.path.normpath(cwd)
    return norm[len(base) + 1 :] if base and norm.startswith(base + os.sep) else norm


def _target(call: ToolCall, cwd: str) -> str:
    """호출 대상의 짧은 이름(가장 큰 결과 목록용). 파일은 cwd 기준 상대 경로. 80자에서 자른다."""
    for key in TARGET_KEYS:
        value = as_text(call.args.get(key))
        if value:
            shown = (
                _relative(value, cwd)
                if key in READ_PATH_KEYS
                else " ".join(value.split())
            )
            return shown[:80]
    return call.name


def _count_read(
    files: dict[str, dict], call: ToolCall, result: ToolResult, cwd: str
) -> None:
    """읽기 하나를 파일별로 모은다(경로는 cwd 기준). 줄 수는 전체 읽기에서만 적는다(범위 읽기의 끝 줄 번호는 파일 길이가 아니다)."""
    path = _target(call, cwd)  # Read 의 대상은 파일 경로, 경로가 없으면 도구 이름
    entry = files.setdefault(path, {"calls": 0, "chars": 0, "lines": 0})
    entry["calls"] += 1
    entry["chars"] += result.chars
    if not _is_ranged(call):
        entry["lines"] = max(entry["lines"], result.lines)


def _context(joined: Joined, by_kind: Counter, cwd: str) -> dict:
    """context 항목: kind별 결과 글자 수, 읽기 상세, 가장 큰 결과."""
    chars_by_kind: Counter = Counter()
    files: dict[str, dict] = {}
    largest = []
    for call, result in joined:
        chars_by_kind[call.kind] += result.chars
        largest.append([call.name, _target(call, cwd), result.chars])
        if call.kind == "read":
            _count_read(files, call, result, cwd)
    ranked = sorted(files.items(), key=lambda item: (-item[1]["chars"], item[0]))
    ranged = sum(1 for call, _ in joined if call.kind == "read" and _is_ranged(call))
    return {
        "result_chars_by_kind": {kind: chars_by_kind[kind] for kind in KINDS},
        "read": {
            "calls": by_kind["read"],
            "ranged": ranged,
            "whole_file": by_kind["read"] - ranged,
            "chars": chars_by_kind["read"],
            "top_files": [
                [path, entry["calls"], entry["chars"]] for path, entry in ranked
            ],
            "line_counts": {
                path: entry["lines"] for path, entry in ranked if entry["lines"]
            },
        },
        "largest_results": sorted(largest, key=lambda item: -item[2])[:LARGEST_RESULTS],
    }


def _tokens(responses: Sequence[Response]) -> tuple[dict, int, int]:
    """응답마다 usage 를 더한다. 같은 message.id 로 쪼개진 레코드는 한 번만 센다. (합계, 최대 컨텍스트, 턴)"""
    totals = dict.fromkeys(TOKEN_KEYS.values(), 0)
    peak, turns = 0, 0
    for response in unique_responses(responses):
        turns += 1
        usage = {
            key: as_int(as_obj(response.usage).get(src))
            for src, key in TOKEN_KEYS.items()
        }
        for key, value in usage.items():
            totals[key] += value
        peak = max(peak, usage["input"] + usage["cache_read"] + usage["cache_creation"])
    return totals, peak, turns


def _milestones(calls: Sequence[ToolCall], started: datetime) -> dict:
    """첫 assistant 응답부터 그 kind 의 첫 호출까지 초. 없는 kind 는 None."""
    first: dict[str, datetime] = {}
    for call in calls:
        first.setdefault(call.kind, call.at)
    return {
        key: seconds(first[kind] - started) if kind in first else None
        for key, kind, _ in MILESTONES
    }


def _ratios(tools: dict, context: dict) -> dict:
    """locate = map + search. 비율은 반올림하지 않고 저장하고 보일 때만 반올림한다(임곗값 판정용)."""
    by_kind, read = tools["by_kind"], context["read"]
    return {
        "map_share_of_locate": ratio(
            by_kind["map"], by_kind["map"] + by_kind["search"]
        ),
        "ranged_read_share": ratio(read["ranged"], read["calls"]),
        "edit_share": ratio(by_kind["edit"], tools["total"]),
    }


# --- --stream 로그·실행 기록 ------------------------------------------------------


def read_stream_logs(paths: Sequence[Path]) -> dict:
    """--stream 로그는 끝부분만 읽어 `EXIT <code>` 와 `── 완료 (N초) ──` 를 찾는다. 여러 개면 뒤에 있는 값이 앞의 값을 덮어쓴다."""
    picked: dict = {"exit_code": None, "duration_s": None}
    for path in paths:
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - LOG_TAIL_BYTES))
            tail = stream.read().decode("utf-8", errors="replace")
        codes, durations = EXIT_LINE.findall(tail), DONE_LINE.findall(tail)
        picked.update(
            exit_code=int(codes[-1]) if codes else picked["exit_code"],
            duration_s=int(durations[-1]) if durations else picked["duration_s"],
        )
    return picked


def build_run(session: Session, now: datetime, log: dict | None = None) -> dict:
    """Session 에서 runs.jsonl 한 줄(명세 §3)을 만든다.
    isSidechain 레코드(하위 에이전트)는 본줄 합계에 섞지 않고 tools·time 의 sidechain 묶음에
    따로 적는다. 토큰·턴·최대 컨텍스트는 하위 에이전트 응답도 포함한다(실행의 총 소비량)."""
    main, side = session.main, session.sidechain
    head = unique_responses(main.responses)[0]
    joined = join_calls(main)
    tools = _tools(joined)
    tokens, peak, turns = _tokens([*main.responses, *side.responses])
    context = _context(joined, Counter(call.kind for call, _ in joined), head.cwd)
    context["peak_context_tokens"] = peak
    logged = (log or {}).get("duration_s")
    time, unresolved = build_time(main, logged)
    side_time, side_unresolved = build_time(side)
    return {
        "schema": SCHEMA,
        "session_id": session.session_id,
        "title": session.title,
        "cwd": head.cwd,
        "model": head.model,
        "cli_version": head.cli_version,
        "started_at": _stamp(head.at),
        "ended_at": _stamp(main.ended),
        "duration_s": logged if logged is not None else seconds(main.ended - head.at),
        "exit_code": (log or {}).get("exit_code"),
        "turns": turns,
        "tools": {**tools, "sidechain": _tools(join_calls(side))},
        "milestones_s": _milestones(main.calls, head.at),
        "context": context,
        "tokens": tokens,
        "time": {**time, "sidechain": side_time},
        "ratios": _ratios(tools, context),
        "warnings": session.warnings + unresolved + side_unresolved,
        "in_progress": seconds(now - main.ended) < IN_PROGRESS_WINDOW_S,
    }


# --- DB 와 수집 -----------------------------------------------------------------


def write_jsonl(path: Path, records: Sequence[dict]) -> None:
    """한 줄에 JSON 객체 하나. 임시 파일에 쓰고 바꿔치기해 도중에 실패해도 기존 파일이 남게 한다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    try:
        lines = (json.dumps(record, ensure_ascii=False) + "\n" for record in records)
        tmp.write_text("".join(lines), encoding="utf-8")
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def load_runs(db_path: Path) -> list[dict]:
    """runs.jsonl 의 실행 기록. 파일이 없으면 빈 목록(입력 없음)."""
    if not db_path.exists():
        return []
    runs, _ = read_jsonl(db_path, strict=True)
    for run in runs:
        if run.get("schema") != SCHEMA:
            raise StatsError(
                f"{db_path}: schema {run.get('schema')} 기록은 이 버전이 읽을 수 없습니다"
            )
    return runs


def merge_runs(old: Sequence[dict], new: Sequence[dict]) -> list[dict]:
    """같은 session_id 는 new 가 old 를 덮어쓴다. 차례는 처음 들어온 순서."""
    merged = {run["session_id"]: run for run in old}
    merged.update((run["session_id"], run) for run in new)
    return list(merged.values())


def find_run(runs: Sequence[dict], key: str) -> dict:
    """session_id 가 정확히 같거나 접두사가 유일하게 맞는 실행 하나."""
    hits = [run for run in runs if run["session_id"] == key]
    hits = hits or [run for run in runs if run["session_id"].startswith(key)]
    if len(hits) == 1:
        return hits[0]
    detail = f"접두사가 {len(hits)}건과 겹침니다" if hits else "찾을 수 없습니다"
    raise StatsError(f"session {key!r} {detail}")


def find_sessions(
    projects_dir: Path, since: timedelta | None, now: datetime
) -> list[Path]:
    """`<projects_dir>/*/<sessionId>.jsonl` 중 수정 시각이 기간 안인 것."""
    if not projects_dir.is_dir():
        raise StatsError(f"대화 기록 폴더가 없습니다: {projects_dir}")
    cutoff = (now - since).timestamp() if since else 0.0
    return [
        path
        for path in sorted(projects_dir.glob("*/*.jsonl"))
        if path.stat().st_mtime >= cutoff
    ]


def _same_cwd(cwd: str, project: str | None) -> bool:
    """--project 거르기: 경로 정규화 뒤 같은지. project 가 없으면 모두 통과."""
    return project is None or os.path.normpath(cwd) == os.path.normpath(project)


def collect(
    projects_dir: Path,
    db_path: Path,
    *,
    now: datetime,
    since: timedelta | None,
    project: str | None = None,
    model_prefix: str = DEFAULT_MODEL_PREFIX,
    logs: Sequence[Path] = (),
) -> list[dict]:
    """대화 기록을 훑어 zai 실행을 runs.jsonl 에 넣는다(같은 session_id 는 덮어쓴다). 넣은 실행을 돌려준다."""
    sessions = []
    for path in find_sessions(projects_dir, since, now):
        session = parse_session(path, model_prefix)
        if session is not None and _same_cwd(session.main.responses[0].cwd, project):
            sessions.append(session)
    if logs and len(sessions) != 1:
        raise StatsError(
            f"--log 는 collect 대상이 한 실행일 때만 붙일 수 있습니다(대상 {len(sessions)}건)"
        )
    runs = [build_run(session, now, read_stream_logs(logs)) for session in sessions]
    if runs:
        write_jsonl(db_path, merge_runs(load_runs(db_path), runs))
    return runs
