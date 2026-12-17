"""시간 분류(명세 §3 `time`) — 도구 실행·모델·API 정체·개발 대 시험·단계.

본줄과 하위 에이전트 줄을 같은 함수로 센다. 도구 실행 시간은 호출마다 따로 재어 더하므로
한 응답에 든 병렬 호출이 있으면 kind 합계가 벽시계 시간을 넘을 수 있다.
"""

from __future__ import annotations

from bisect import bisect_right
from collections import Counter
from collections.abc import Sequence
from datetime import datetime, timedelta

from zai_stats._classify import (
    KINDS,
    Response,
    Thread,
    ToolCall,
    join_calls,
    unique_responses,
)
from zai_stats._format import ratio, seconds

# 입력을 받은 뒤 다음 응답까지 이 초를 넘으면 모델 시간이 아니라 API 정체로 센다.
API_STALL_S = 600
# 개발 시간에 더하는 도구 실행 시간. 시험과 other·tool_search 는 넣지 않는다(명세 §3).
DEV_KINDS = ("edit", "read", "search", "map", "shell_other", "skill")
PHASES = ("explore", "develop", "finish")


def _tool_exec(thread: Thread) -> tuple[Counter, int]:
    """kind별 도구 실행 시간(초): 호출이 든 assistant 레코드부터 그 결과가 든 user 레코드까지.
    결과가 없는 호출은 더하지 않고 그 수를 돌려준다."""
    exec_s: Counter = Counter()
    unresolved = 0
    for call, result in join_calls(thread):
        if result.at is None:
            unresolved += 1
        else:
            exec_s[call.kind] += seconds(result.at - call.at)
    return exec_s, unresolved


def _model_time(thread: Thread, responses: Sequence[Response]) -> tuple[int, int, int]:
    """모델 시간: 입력을 받은 시각부터 다음 응답까지의 합.
    응답의 시작점은 첫 응답이면 줄의 첫 user 레코드, 그 밖에는 바로 앞 응답이 낸 호출의 결과
    가운데 가장 늦은 것이다. 결과를 낸 응답에 붙여 매기므로 호출과 같은 초에 온 결과도
    다음 응답의 시작점이 되고, 병렬 호출의 결과가 여럿이어도 두 번 재지 않으며, 결과가
    하나도 없으면(끊긴 호출 뒤 등) 재지 않는다.
    입력 뒤 API_STALL_S 를 넘게 걸린 응답은 모델 시간에 넣지 않고 API 정체로 센다.
    (모델 초, 정체 초, 정체 수)"""
    arrivals: list[list[datetime]] = [
        [] for _ in responses
    ]  # 응답마다 그 응답이 낸 호출의 결과 시각
    issued_at = [response.at for response in responses]
    for call, result in join_calls(thread):
        if result.at is not None:
            arrivals[bisect_right(issued_at, call.at) - 1].append(result.at)
    gaps, first = [], thread.first_user
    for index, response in enumerate(responses):
        if index == 0 and first is not None and first <= response.at:
            gaps.append(response.at - first)
        elif index and arrivals[index - 1]:
            gaps.append(response.at - max(arrivals[index - 1]))
    waited = [seconds(gap) for gap in gaps]
    stalled = [gap for gap in waited if gap > API_STALL_S]
    return sum(waited) - sum(stalled), sum(stalled), len(stalled)


def _phases(
    calls: Sequence[ToolCall],
    started: datetime,
    ended: datetime,
    duration_s: int | None,
) -> dict[str, int]:
    """단계(초): explore = 시작 → 첫 edit, develop = 첫 edit → 마지막 edit,
    finish = 마지막 edit → 끝. 편집이 없으면 모두 explore.
    duration_s(로그의 실행 시간)를 주면 시작 + duration_s 까지만 잰다. 단계 셋의 합이
    실행 시간을 넘지 않는다."""
    if duration_s is not None:
        ended = min(ended, started + timedelta(seconds=duration_s))
    edits = [call.at for call in calls if call.kind == "edit" and call.at <= ended]
    if not edits:
        return {"explore": seconds(ended - started), "develop": 0, "finish": 0}
    return {
        "explore": seconds(edits[0] - started),
        "develop": seconds(edits[-1] - edits[0]),
        "finish": seconds(ended - edits[-1]),
    }


def build_time(thread: Thread, duration_s: int | None = None) -> tuple[dict, int]:
    """한 줄의 time 항목(명세 §3)과 결과 없는 호출 수(경고에 더한다). 응답이 없는 줄은 모두 0.
    duration_s 는 로그에서 받은 실행 시간이다. 없으면 기록으로 재므로 단계는 기록 밖으로 나가지
    않는다."""
    exec_s, unresolved = _tool_exec(thread)
    responses = unique_responses(thread.responses)
    if responses:
        started, ended = responses[0].at, thread.ended
        model_s, stall_s, stalls = _model_time(thread, responses)
        phases = _phases(thread.calls, started, ended, duration_s)
    else:  # 응답이 없는 줄: 하위 에이전트가 없는 실행의 sidechain
        model_s = stall_s = stalls = 0
        phases = dict.fromkeys(PHASES, 0)
    tool_exec = {kind: exec_s[kind] for kind in KINDS}
    test_s = tool_exec["build_test"]
    dev_s = model_s + sum(tool_exec[kind] for kind in DEV_KINDS)
    return {
        "tool_exec_s_by_kind": tool_exec,
        "model_s": model_s,
        "api_stall_s": stall_s,
        "api_stalls": stalls,
        "dev_s": dev_s,
        "test_s": test_s,
        "test_share": ratio(test_s, dev_s + test_s),
        "phases_s": phases,
    }, unresolved
