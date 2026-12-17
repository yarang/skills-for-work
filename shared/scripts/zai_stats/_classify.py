"""대화 기록 읽기와 분류(명세 §2·§3) — jsonl 레코드에서 호출·결과·응답을 뽑아 Session 으로 묶는다.

분류표는 이 모듈 맨 위 상수 한 곳에 둔다(바꾸기 쉽게).
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

TITLE_MAX = 60  # enqueue 없는 실행: 첫 user 메시지 첫 줄을 이 글자에서 자른다

# 분류표(명세 §3). 도구 이름 → kind. Bash 는 BUILD_TEST_KEYWORDS 를 SEARCH_KEYWORDS 보다 먼저
# 판정하고(`harness` 는 하네스 실행), mcp__sourcemap__* 는 map, 그 밖은 other 이다.
# 표라서 포맷터가 한 줄에 하나씩 펴지 않게 한다.
# fmt: off
KIND_TOOLS = {
    "read": ("Read", "NotebookRead"),
    "edit": ("Edit", "MultiEdit", "Write", "NotebookEdit"),
    "search": ("Grep", "Glob"),
    "skill": ("Skill",),
    "tool_search": ("ToolSearch",),
}
BUILD_TEST_KEYWORDS = (
    "cargo",
    "npm",
    "node",
    "pytest",
    "uv run",
    "go test",
    "make",
    "tsc",
    "harness",
)
SEARCH_KEYWORDS = ("grep", "rg", "find", "ag", "sed -n", "awk", "head", "tail", "cat")
MAP_TOOL_PREFIX = "mcp__sourcemap__"
KINDS = (
    "read",
    "edit",
    "search",
    "build_test",
    "shell_other",  # 판정 결과를 적고 차트에 쌓는 차례
    "map",
    "skill",
    "tool_search",
    "other",
)
MILESTONES = (
    ("first_skill", "skill", "Skill"),
    ("first_map", "map", "지도"),  # 키, kind, 보일 이름
    ("first_edit", "edit", "첫 편집"),
    ("first_test", "build_test", "첫 테스트"),
)
# fmt: on

TITLE_LINE = re.compile(r"^# (.+)$", re.MULTILINE)  # 지시서 원문의 첫 제목 줄
NUMBERED_LINE = re.compile(
    r"^\s*(\d+)(?:→|\t)", re.MULTILINE
)  # Read 결과의 `     1→` 또는 `     1\t`
SINCE_TEXT = re.compile(r"(\d+)([dhm])")
SINCE_UNIT_S = {"d": 86400, "h": 3600, "m": 60}  # --since 단위별 초
BASELINE_DATE = re.compile(
    r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})?)?"
)  # --baseline 이 날짜인지


def _keywords(words: Sequence[str]) -> re.Pattern[str]:
    """낱말 목록을 정규식 하나로. 단어 단위로 맞춘다(`node_modules` 의 node, `cmake` 의 make는 아니다)."""
    return re.compile(
        "|".join(rf"(?<![\w-]){re.escape(word)}(?![\w-])" for word in words)
    )


BUILD_TEST_RE, SEARCH_RE = _keywords(BUILD_TEST_KEYWORDS), _keywords(SEARCH_KEYWORDS)
TOOL_KIND = {tool: kind for kind, tools in KIND_TOOLS.items() for tool in tools}


class StatsError(Exception):
    """사용자에게 그대로 보여 주고 종료 코드 2로 끝내는 오류(사용법·입력 문제)."""


def as_obj(value: object) -> dict:
    """JSON 값이 객체면 그대로, 아니면 빈 객체. 모르는 모양의 필드는 빈 것으로 본다."""
    return value if isinstance(value, dict) else {}


def as_text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _blocks(message: dict, block_type: str) -> list[dict]:
    """message.content 블록 가운데 type 이 block_type 인 것. 모르는 모양의 블록은 뺀다."""
    content = message.get("content")
    blocks = content if isinstance(content, list) else []
    return [
        block
        for block in blocks
        if isinstance(block, dict) and block.get("type") == block_type
    ]


# --- 시각 ---------------------------------------------------------------------


def parse_utc(text: str) -> datetime:
    """ISO 8601 시각을 UTC로. 시간대가 없으면 UTC로 본다."""
    stamp = datetime.fromisoformat(text.strip())
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    return stamp.astimezone(UTC)


def parse_time(text: str) -> datetime:
    """CLI 시각 인자(--now, --baseline 의 날짜). 틀리면 사용법 오류."""
    try:
        return parse_utc(text)
    except ValueError as exc:
        raise StatsError(
            f"시각을 읽을 수 없습니다: {text!r} — ISO 8601로 적으세요"
        ) from exc


def parse_since(text: str) -> timedelta | None:
    """`7d`·`30d`·`24h`·`45m` → 기간. `all` 은 제한 없음(None)."""
    if text.strip() == "all":
        return None
    match = SINCE_TEXT.fullmatch(text.strip())
    if match is None:
        raise StatsError(
            f"--since 값을 읽을 수 없습니다: {text!r} — 7d, 24h, 45m, all 중 하나로 적으세요"
        )
    return timedelta(seconds=int(match.group(1)) * SINCE_UNIT_S[match.group(2)])


# --- 대화 기록 읽기 ------------------------------------------------------------


def classify_tool(name: str, args: dict) -> str:
    """도구 하나의 kind(분류표 참조). Bash 는 build_test 를 search 보다 먼저 판정한다."""
    if name in TOOL_KIND:
        return TOOL_KIND[name]
    if name.startswith(MAP_TOOL_PREFIX):
        return "map"
    if name != "Bash":
        return "other"
    command = as_text(args.get("command"))
    if BUILD_TEST_RE.search(command):
        return "build_test"
    return "search" if SEARCH_RE.search(command) else "shell_other"


@dataclass(frozen=True, slots=True)
class ToolCall:
    """도구 호출 하나(tool_use 블록)."""

    id: str
    name: str
    kind: str
    args: dict
    at: datetime


@dataclass(frozen=True, slots=True)
class ToolResult:
    """도구 호출의 결과(tool_result 블록). lines 는 Read 결과 줄 번호의 최댓값(없으면 0),
    at 은 결과가 든 user 레코드의 시각(결과가 없는 호출은 None)."""

    chars: int
    is_error: bool
    lines: int
    at: datetime | None


@dataclass(frozen=True, slots=True)
class Response:
    """assistant 응답 레코드 하나(API 왕복). 토큰은 같은 message.id 끼리 한 번만 센다."""

    at: datetime
    message_id: str
    model: str
    cwd: str
    cli_version: str
    usage: dict


@dataclass(frozen=True, slots=True)
class Thread:
    """한 줄의 원자료(통계를 계산하기 전): 본줄, 또는 하위 에이전트(isSidechain 레코드) 묶음."""

    responses: list[Response]  # 모델 접두사가 맞는 assistant 레코드(파일 차례)
    calls: list[ToolCall]  # 시각 오름차순
    results: dict[str, ToolResult]
    first_user: datetime | None  # 그 줄의 첫 user 레코드 시각(모델 시간의 첫 시작점)
    # 그 줄의 기록(user 레코드, 모델 접두사가 맞는 assistant 레코드) 가운데 가장 늦은 시각
    ended: datetime


@dataclass(frozen=True, slots=True)
class Session:
    """세션 파일 한 개에서 뽑은 zai 실행 원자료(통계를 계산하기 전)."""

    session_id: str
    main: Thread
    sidechain: Thread  # 하위 에이전트가 없는 실행은 빈 줄(ended 는 본줄의 시작)
    title: str | None
    warnings: int


NO_RESULT = ToolResult(0, False, 0, None)  # 결과가 없는(끊긴) 호출에 짝지은 빈 결과


def join_calls(thread: Thread) -> list[tuple[ToolCall, ToolResult]]:
    """줄의 호출을 시각 차례로 (호출, 결과)로 짝짓는다. 결과가 없는 호출은 NO_RESULT 와 짓는다."""
    return [(call, thread.results.get(call.id, NO_RESULT)) for call in thread.calls]


def unique_responses(responses: Sequence[Response]) -> list[Response]:
    """응답(API 왕복)마다 첫 레코드 하나, 시각 오름차순. 같은 message.id 로 쪼개진 레코드는 한 번만 센다.
    message.id 가 없는 레코드는 제각각 하나의 응답이다."""
    unique, seen = [], set()
    for response in sorted(responses, key=lambda item: item.at):
        if response.message_id and response.message_id in seen:
            continue
        seen.add(response.message_id)
        unique.append(response)
    return unique


@dataclass(slots=True)
class _Raw:
    """parse_session 이 한 줄의 레코드를 모으는 그릇. 본줄과 하위 에이전트 줄에 하나씩."""

    responses: list[Response] = field(default_factory=list)
    calls: list[ToolCall] = field(default_factory=list)
    results: dict[str, ToolResult] = field(default_factory=dict)
    activity: list[datetime] = field(default_factory=list)
    first_user: datetime | None = None

    def thread(self, fallback: datetime) -> Thread:
        """모은 것으로 줄 하나를 만든다. 기록이 없는 줄의 끝 시각은 fallback(본줄의 시작)."""
        self.calls.sort(key=lambda call: call.at)
        return Thread(
            self.responses,
            self.calls,
            self.results,
            self.first_user,
            max(self.activity, default=fallback),
        )


def _record_time(record: dict) -> datetime | None:
    """레코드의 timestamp. 없거나 읽을 수 없으면 None(그 레코드는 건너뛴다)."""
    try:
        return parse_utc(record["timestamp"])
    except (KeyError, TypeError, ValueError):
        return None


def _title(record: dict) -> str | None:
    """queue-operation(enqueue) 원문의 첫 `# ` 줄을 실행 제목으로. 없으면 None."""
    if record.get("operation") != "enqueue":
        return None
    match = TITLE_LINE.search(as_text(record.get("content")))
    return match.group(1).strip() if match else None


def _first_line(text: str) -> str | None:
    """첫 user 메시지의 첫 줄을 제목 꼴로: 앞뒤 공백과 `# ` 를 떼고 TITLE_MAX 자에서 자른다. 글이 없으면 None."""
    line = next((line.strip() for line in text.splitlines() if line.strip()), "")
    line = line.removeprefix("# ").strip()
    return line[:TITLE_MAX] or None


def _result_text(content: object) -> str:
    """content(문자열 또는 블록 목록)에서 글자를 모은다. tool_result 와 user 메시지 공통."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(_result_text(block) for block in content)
    return as_text(as_obj(content).get("text"))


def _last_line(text: str) -> int:
    """Read 결과 줄 번호(`     12→`)의 최댓값. 번호가 없으면 0."""
    return max(
        (int(match.group(1)) for match in NUMBERED_LINE.finditer(text)), default=0
    )


def _tool_results(message: dict, at: datetime) -> dict[str, ToolResult]:
    """user 메시지의 tool_result 블록을 tool_use_id → 결과로. at 은 그 user 레코드의 시각."""
    results = {}
    for block in _blocks(message, "tool_result"):
        text = _result_text(block.get("content"))
        result = ToolResult(
            len(text), block.get("is_error") is True, _last_line(text), at
        )
        results[as_text(block.get("tool_use_id"))] = result
    return results


def _tool_calls(message: dict, at: datetime) -> list[ToolCall]:
    """assistant 메시지의 tool_use 블록을 ToolCall 로."""
    calls = []
    for block in _blocks(message, "tool_use"):
        args = as_obj(block.get("input"))
        name = as_text(block.get("name"))
        call = ToolCall(
            as_text(block.get("id")), name, classify_tool(name, args), args, at
        )
        calls.append(call)
    return calls


def _response(record: dict, at: datetime, model_prefix: str) -> Response | None:
    """assistant 레코드 하나를 응답으로. 모델 접두사가 다르면 None."""
    message = as_obj(record.get("message"))
    model = as_text(message.get("model"))
    if not model.startswith(model_prefix):
        return None
    return Response(
        at,
        as_text(message.get("id")),
        model,
        as_text(record.get("cwd")),
        as_text(record.get("version")),
        as_obj(message.get("usage")),
    )


def read_jsonl(path: Path, *, strict: bool = False) -> tuple[list[dict], int]:
    """jsonl 을 한 줄에 JSON 객체 하나로 읽는다. 깨진 줄은 건너뛰고 수를 돌려준다(strict 면 오류)."""
    records, broken = [], 0
    with path.open(encoding="utf-8", errors="replace") as stream:
        for lineno, line in enumerate(stream, 1):
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                record = None
            if isinstance(record, dict):
                records.append(record)
                continue
            if strict:
                raise StatsError(
                    f"{path}:{lineno} 줄이 깨졌습니다 — 파일을 다시 만드세요"
                )
            broken += bool(line.strip())  # 빈 줄은 깨진 줄이 아니다
    return records, broken


def parse_session(path: Path, model_prefix: str) -> Session | None:
    """세션 파일 → Session. 모델 접두사가 맞는 assistant 응답이 없으면 None(zai 실행이 아니다).
    isSidechain 레코드는 sidechain 줄에 따로 모은다. 제목은 queue-operation(enqueue) 원문의
    첫 `# ` 줄이고, 그것이 없으면 첫 user 메시지의 첫 줄이다(-p 로 받은 실행).
    모델 접두사가 다른 assistant 레코드는 그 줄의 기록이 아니므로 응답·호출·끝 시각 어디에도
    세지 않는다. CLI 가 API 오류·중단 뒤에 스스로 쓰는 알림 레코드(model 이 `<synthetic>`)가
    그것이라, 실행이 끝난 지 한참 뒤의 시각이 끝 시각으로 새지 않는다."""
    records, warnings = read_jsonl(path)
    lines = {False: _Raw(), True: _Raw()}  # 본줄, 하위 에이전트 줄
    title, prompt = None, ""
    for record in records:
        rtype = record.get("type")
        if rtype == "queue-operation":
            if title is None:
                title = _title(record)
            continue
        if rtype not in ("assistant", "user"):
            continue
        at = _record_time(record)
        if at is None:
            continue
        side = record.get("isSidechain") is True
        raw = lines[side]
        message = as_obj(record.get("message"))
        if rtype == "user":
            raw.activity.append(at)
            if raw.first_user is None:
                raw.first_user = at
            raw.results.update(_tool_results(message, at))
            text = _result_text(message.get("content"))
            if not side and not prompt and text.strip():
                prompt = text
            continue
        response = _response(record, at, model_prefix)
        if response is not None:
            raw.activity.append(at)
            raw.responses.append(response)
            raw.calls.extend(_tool_calls(message, at))
    if not lines[False].responses:
        return None
    started = min(response.at for response in lines[False].responses)
    main, sidechain = (lines[flag].thread(started) for flag in (False, True))
    return Session(path.stem, main, sidechain, title or _first_line(prompt), warnings)
