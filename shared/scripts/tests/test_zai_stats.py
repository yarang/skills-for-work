"""zai-stats 테스트 — 가짜 대화 기록(tests/fixtures/zai-stats)만으로 검증한다. 실제 기록은 열지 않는다.

정답은 모두 손으로 계산한 값이다. 결과 글자 수는 두 규칙으로 세었다.

- `0123456789`(10글자) 뭉치 n개 = 10n 글자
- Read 결과의 번호 붙은 줄 하나(`     1→0123456789\\n`) = 6 + 1 + 10 + 1 = 18글자

자료 다섯(파일 이름 = session-id 의 앞 8글자): (a) aaaaaaaa 지도 사용·범위 읽기,
(b) bbbbbbbb grep·전체 읽기, (c) cccccccc 깨진 줄·모르는 레코드·진행 중,
(d) dddddddd 지도 사용, (e) eeeeeeee 지도 미사용(cwd 가 다름).
이 다섯이 기본 묶음이다(cli·runs 픽스처). 묶음 비교의 손 계산은 이 다섯 기준이라,
2b 자료는 섞지 않고 time_cli 픽스처가 따로 모은다.

2b 자료 셋: (f) ffffffff enqueue 없는 -p 실행 — 한 응답에 병렬 호출 둘, 결과 없는 호출,
시험이 절반, (g) gggggggg 하위 에이전트(isSidechain) 레코드, (h) hhhhhhhh 편집 없는 -p 실행.
시간도 손으로 셌다: 도구 실행 = 호출 레코드 → 결과 레코드, 모델 = 입력(첫 user 레코드·
도구 결과) → 다음 응답, 그 틈이 600초를 넘으면 API 정체.
API 오류로 끝난 편집 없는 실행(FAILED)은 시험 안에서 자료 H 뒤에 CLI 가 쓴 알림 레코드를
덧붙여 만든다. 단계는 시작(첫 assistant 레코드) → 마지막 기록까지고, 셋의 합이 실행 시간을
넘지 않는다.
"""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "zai-stats"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "zai-stats"
NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)  # collect·report 의 기준 시각
NOW_TEXT = "2026-12-17T12:00:00Z"
A = "aaaaaaaa-0001-4000-8000-000000000001"
B = "bbbbbbbb-0002-4000-8000-000000000002"
C = "cccccccc-0003-4000-8000-000000000003"
D = "dddddddd-0004-4000-8000-000000000004"
E = "eeeeeeee-0005-4000-8000-000000000005"
F = "ffffffff-0006-4000-8000-000000000006"
G = "gggggggg-0007-4000-8000-000000000007"
H = "hhhhhhhh-0008-4000-8000-000000000008"
FAILED = "iiiiiiii-0009-4000-8000-000000000009"  # 자료 H + CLI 알림 레코드(파일은 없다)
ALL_RUNS = (A, B, C, D, E, F, G, H, FAILED)
RUN_IDS = [session[:8] for session in ALL_RUNS]
# CLI 가 API 재시도를 포기하며 스스로 쓰는 assistant 레코드. 모델이 낸 응답이 아니다.
NOTICE = {
    "id": "msg_h04",
    "role": "assistant",
    "model": "<synthetic>",
    "content": [{"type": "text", "text": "API Error: Request timed out."}],
}
NOTICE_AT = "2026-12-15T17:44:00Z"  # 자료 H 의 마지막 기록(14:01:00)에서 3시간 43분 뒤
# 읽기 7번 가운데 범위 읽기(offset·limit) 6번, `sed -n`·Grep 이 search, cargo 가 build_test.
A_BY_KIND = {
    "read": 7,
    "edit": 1,
    "search": 2,
    "build_test": 1,
    "shell_other": 0,
    "map": 2,
    "skill": 1,
    "tool_search": 0,
    "other": 0,
}
SVG_NS = "{http://www.w3.org/2000/svg}"


@pytest.fixture(scope="session")
def stats():
    """zai_stats 패키지를 파일에서 불러 함수 단위로도 시험한다(sys.path 에는 넣지 않는다)."""
    package = Path(__file__).resolve().parents[1] / "zai_stats"
    spec = importlib.util.spec_from_file_location(
        "zai_stats", package / "__init__.py", submodule_search_locations=[str(package)]
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules["zai_stats"] = module  # 하위 모듈이 zai_stats._x 로 서로를 찾을 수 있게
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def make_cli(stats, tmp_path, capsys):
    """실행기 공장: 넘긴 자료만 임시 기록 폴더에 복사한 뒤 CLI 를 프로세스 안에서 돌린다.
    DB 는 임시 폴더, 수정 시각·기준 시각은 NOW 고정."""

    def make(*names):
        projects = tmp_path / names[0][:8] / "-work-demo"
        projects.mkdir(parents=True)
        for name in names:
            shutil.copy(FIXTURES / f"{name}.jsonl", projects / f"{name}.jsonl")
            os.utime(projects / f"{name}.jsonl", (NOW.timestamp(), NOW.timestamp()))
        db = tmp_path / f"{names[0][:8]}-runs.jsonl"

        def run(*args, now=NOW_TEXT):
            code = stats.main([*args, "--db", str(db), "--now", now])
            return code, capsys.readouterr().out

        return SimpleNamespace(run=run, db=db, projects=projects.parent)

    return make


@pytest.fixture
def cli(make_cli):
    """자료 다섯(A–E)을 둔 기록 폴더의 실행기."""
    return make_cli(A, B, C, D, E)


@pytest.fixture
def runs(stats, cli):
    """자료 다섯을 모은 뒤 session_id → 실행 기록."""
    code, out = cli.run(
        "collect", "--projects-dir", str(cli.projects), "--since", "all"
    )
    assert code == 0, out
    return {run["session_id"]: run for run in stats.load_runs(cli.db)}


@pytest.fixture
def time_cli(make_cli):
    """2b 자료 셋(F–H)만 둔 실행기."""
    return make_cli(F, G, H)


@pytest.fixture
def time_runs(stats, time_cli):
    """2b 자료 셋을 모은 뒤 session_id → 실행 기록."""
    code, out = time_cli.run(
        "collect", "--projects-dir", str(time_cli.projects), "--since", "all"
    )
    assert code == 0, out
    return {run["session_id"]: run for run in stats.load_runs(time_cli.db)}


# --- 1. (a) 손으로 계산한 값 ----------------------------------------------------


def test_with_map_run_calls_and_reads_match_hand_counted_values(runs):
    run = runs[A]
    tools, read, context = run["tools"], run["context"]["read"], run["context"]
    assert tools["by_kind"] == A_BY_KIND
    assert tools["total"] == 14
    assert tools["map_by_tool"] == {"context_for_task": 1, "get_symbol": 1}
    assert tools["skills"] == ["source-map"]
    assert tools["errors"] == 1  # cargo test 결과만 is_error
    assert (read["ranged"], read["whole_file"], read["calls"]) == (6, 1, 7)
    # store.rs 54+90+72+18+36+18 = 288글자(6번), main.rs 36글자(1번)
    assert read["top_files"] == [["src/store.rs", 6, 288], ["src/main.rs", 1, 36]]
    assert read["chars"] == 324
    assert read["line_counts"] == {
        "src/store.rs": 4
    }  # 통째로 읽은 store.rs 의 줄 번호 최댓값
    assert context["result_chars_by_kind"] == {
        "read": 324,
        "edit": 20,
        "search": 20 + 40,
        "build_test": 90,
        "shell_other": 0,
        "map": 60 + 30,
        "skill": 40,
        "tool_search": 0,
        "other": 0,
    }
    assert context["largest_results"] == [
        ["Read", "src/store.rs", 90],
        ["Bash", "cargo test -p store", 90],
        ["Read", "src/store.rs", 72],
        ["mcp__sourcemap__context_for_task", "store 리팩터링", 60],
        ["Read", "src/store.rs", 54],
    ]


def test_with_map_run_times_and_tokens_match_hand_counted_values(runs):
    run = runs[A]
    assert run["milestones_s"] == {
        "first_skill": 4,
        "first_map": 20,
        "first_edit": 1010,
        "first_test": 1800,
    }
    assert (
        run["context"]["peak_context_tokens"] == 9655
    )  # 마지막 응답 55 + 캐시 생성 0 + 캐시 읽기 9,600
    # 응답 15번(msg_a05 는 레코드 둘이지만 응답 하나): 입력 467, 출력 15×100,
    # 캐시 생성 2,000+3,000+400+500, 캐시 읽기 98,400.
    assert run["tokens"] == {
        "input": 467,
        "output": 1500,
        "cache_creation": 5900,
        "cache_read": 98400,
    }
    assert run["turns"] == 15
    assert run["ratios"] == {
        "map_share_of_locate": 2 / 4,
        "ranged_read_share": 6 / 7,
        "edit_share": 1 / 14,
    }
    identity = (run["title"], run["cwd"], run["model"], run["cli_version"])
    assert identity == (
        "A 지도 우선 실행 — store 리팩터링",
        "/work/demo",
        "glm-5.4",
        "2.1.347",
    )
    assert (run["started_at"], run["ended_at"], run["duration_s"]) == (
        "2026-12-16T09:00:00Z",
        "2026-12-16T09:40:00Z",
        2400,
    )
    assert run["warnings"] == 0
    assert run["in_progress"] is False
    assert run["exit_code"] is None


# --- 2. (b) 지도 비율 0 과 개선 신호 ---------------------------------------------


def test_no_map_run_has_zero_map_share_and_is_flagged(runs, stats, cli):
    run = runs[B]
    assert run["ratios"]["map_share_of_locate"] == 0  # 지도 0 / (지도 0 + search 2)
    assert run["context"]["read"]["line_counts"] == {
        "src/config.rs": 2000,
        "src/main.rs": 5,
    }
    signals = stats.improvement_signals(run)
    assert "source-map 없음" in signals
    assert any(signal.startswith("지도 비율 낮음") for signal in signals)
    _, report = cli.run("report", "--since", "all")
    flagged = report.split("## 개선 신호", 1)[1]
    assert "source-map 없음" in flagged and "지도 비율 낮음" in flagged


def test_improvement_signals_list_exactly_what_each_rule_caught(runs, stats):
    assert stats.improvement_signals(runs[A]) == [
        "같은 파일 반복 읽음: src/store.rs 6번",
        "탐색 30% 초과: 42%",  # 탐색 1,010초 / 2,400초
        "API 정체 2회·24분",  # 639초 + 788초 = 1,427초
    ]
    assert stats.improvement_signals(runs[B]) == [
        "첫 편집까지 20분 초과: 30m",
        "지도 비율 낮음: 0%",
        "큰 파일 전체 읽기: src/config.rs 2,000줄",
        "source-map 없음",
        "탐색 30% 초과: 75%",  # 첫 편집까지 1,800초 / 2,400초
    ]
    assert stats.improvement_signals(runs[D]) == []  # 탐색 25%, 시험 8%, 정체 없음
    assert stats.improvement_signals(runs[E]) == [
        "지도 비율 낮음: 0%",
        "source-map 없음",
        "탐색 30% 초과: 60%",
    ]


@pytest.mark.parametrize("lines", [2000, 1999])
def test_whole_file_read_is_flagged_from_2000_lines(stats, tmp_path, lines):
    """전체 읽기한 파일의 줄 수가 2,000부터 걸린다. 범위 읽기의 끝 줄 번호는 파일 길이가 아니다."""
    run = single_read_run(stats, tmp_path, lines, ranged=False)
    big = ["큰 파일 전체 읽기: src/big.rs 2,000줄"] if lines >= 2000 else []
    assert stats.improvement_signals(run) == big + [
        "source-map 없음"
    ]  # Skill 을 부르지 않은 실행이다
    ranged = single_read_run(stats, tmp_path, lines, ranged=True)
    assert stats.improvement_signals(ranged) == ["source-map 없음"]


def single_read_run(stats, tmp_path, lines, ranged):
    """Read 호출 하나와 그 결과(번호 붙은 `lines`줄)만 있는 세션에서 실행 기록을 만든다."""
    args = {"file_path": "/work/demo/src/big.rs"}
    args.update({"offset": 5, "limit": lines} if ranged else {})
    call = {"type": "tool_use", "id": "t1", "name": "Read", "input": args}
    text = "".join(f"{number:>6}→0123456789\n" for number in range(1, lines + 1))
    assistant = record("assistant", {"id": "m1", "model": "glm-5.4", "content": [call]})
    user = record(
        "user",
        {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": text}]},
    )
    session_dir = tmp_path / f"ranged-{ranged}" / "-work-demo"
    session_dir.mkdir(parents=True)
    path = session_dir / "ffffffffff-0006-4000-8000-000000000006.jsonl"
    path.write_text(f"{assistant}\n{user}\n", encoding="utf-8")
    session = stats.parse_session(path, "glm-")
    assert session is not None
    return stats.build_run(session, NOW)


def record(kind, message, at="2026-12-17T10:00:00Z"):
    base = {
        "type": kind,
        "timestamp": at,
        "cwd": "/work/demo",
        "version": "2.1.347",
    }
    return json.dumps({**base, "message": message}, ensure_ascii=False)


# --- 3. (c) 깨진 줄·진행 중 -----------------------------------------------------


def test_in_progress_run_skips_broken_lines_and_ignores_other_models(runs):
    run = runs[C]
    assert (
        run["warnings"] == 3
    )  # 잘린 JSON, `[1, 2, 3]`, 평문. 빈 줄과 모르는 종류는 세지 않는다
    assert run["in_progress"] is True  # 마지막 레코드 11:58:00Z, 기준 시각 12:00:00Z
    by_kind = run["tools"]["by_kind"]
    assert by_kind["read"] == 1 and by_kind["other"] == 1 and run["tools"]["total"] == 2
    assert (
        run["title"] == "C 진행 중 실행 — 테스트 추가"
    )  # dequeue 항목은 제목이 아니다
    assert run["milestones_s"] == {
        "first_skill": None,
        "first_map": None,
        "first_edit": None,
        "first_test": None,
    }
    assert (
        run["ratios"]["map_share_of_locate"] is None
    )  # locate = 0 이면 판정할 수 없다
    assert run["tokens"] == {
        "input": 36,
        "output": 300,
        "cache_creation": 2000,
        "cache_read": 4300,
    }
    assert (
        run["context"]["result_chars_by_kind"]["other"] == 30
    )  # image 블록은 글자가 아니다


def test_run_is_finished_exactly_five_minutes_after_the_last_record(stats, cli):
    code, out = cli.run(
        "collect",
        "--projects-dir",
        str(cli.projects),
        "--since",
        "all",
        now="2026-12-17T12:03:00Z",
    )
    assert code == 0, out
    ongoing = [
        run["session_id"] for run in stats.load_runs(cli.db) if run["in_progress"]
    ]
    assert (
        ongoing == []
    )  # 11:58:00Z 부터 정확히 5분: "5분 안"이 아니므로 끝난 것으로 본다


def test_other_model_records_are_excluded_from_calls_and_tokens(runs):
    run = runs[C]
    assert run["model"] == "glm-5.4" and run["context"]["read"]["top_files"] == [
        ["tests/test_x.py", 1, 18]
    ]


def test_model_prefix_selects_other_runs(stats, cli):
    code, out = cli.run(
        "collect",
        "--projects-dir",
        str(cli.projects),
        "--since",
        "all",
        "--model-prefix",
        "claude-",
    )
    assert code == 0, out
    (run,) = stats.load_runs(cli.db)
    assert run["session_id"] == C and run["model"] == "claude-sonnet-4-5"
    assert (
        run["tools"]["by_kind"]["read"] == 1 and run["context"]["read"]["chars"] == 100
    )


# --- 4. collect 멱등 · 거르기 · --log -------------------------------------------


def test_collect_twice_keeps_the_same_lines(stats, cli):
    args = ("collect", "--projects-dir", str(cli.projects), "--since", "all")
    assert cli.run(*args)[0] == 0
    first = cli.db.read_text(encoding="utf-8")
    assert cli.run(*args)[0] == 0
    assert cli.db.read_text(encoding="utf-8") == first
    assert len(first.splitlines()) == 5
    assert sorted(run["session_id"] for run in stats.load_runs(cli.db)) == sorted(
        [A, B, C, D, E]
    )


def test_since_filters_files_by_modification_time(stats, cli):
    old = cli.projects / "-work-demo" / f"{B}.jsonl"
    stale = NOW - timedelta(days=10)
    os.utime(old, (stale.timestamp(), stale.timestamp()))
    args = ("collect", "--projects-dir", str(cli.projects))
    assert cli.run(*args, "--since", "7d")[0] == 0
    assert sorted(run["session_id"] for run in stats.load_runs(cli.db)) == sorted(
        [A, C, D, E]
    )
    assert cli.run(*args, "--since", "30d")[0] == 0
    assert len(stats.load_runs(cli.db)) == 5


def test_project_keeps_runs_whose_cwd_matches(stats, cli):
    args = (
        "collect",
        "--projects-dir",
        str(cli.projects),
        "--since",
        "all",
        "--project",
        "/work/other/",
    )
    assert cli.run(*args)[0] == 0
    assert [run["session_id"] for run in stats.load_runs(cli.db)] == [E]


def test_collect_with_nothing_to_do_writes_nothing_and_exits_zero(
    stats, tmp_path, capsys
):
    db, empty = tmp_path / "runs.jsonl", tmp_path / "empty"
    empty.mkdir()  # 폴더는 있지만 대화 기록이 없다
    code = stats.main(
        [
            "collect",
            "--db",
            str(db),
            "--projects-dir",
            str(empty),
            "--now",
            NOW_TEXT,
        ]
    )
    assert code == 0
    assert not db.exists() and "없어" in capsys.readouterr().out
    assert (
        stats.main(
            ["collect", "--db", str(db), "--projects-dir", str(tmp_path / "missing")]
        )
        == 2
    )


def test_stream_log_adds_exit_code_and_duration_to_the_single_run(stats, cli, tmp_path):
    log = tmp_path / "stream.log"
    log.write_text(
        f'🔧 Bash {{"command":"pwd"}}\n{"0123456789" * 500}\n── 완료 (4826초) ──\nEXIT 0\n'
    )
    args = (
        "collect",
        "--projects-dir",
        str(cli.projects),
        "--since",
        "all",
        "--project",
        "/work/other",
        "--log",
    )
    assert cli.run(*args, str(log))[0] == 0
    (run,) = stats.load_runs(cli.db)
    assert (run["exit_code"], run["duration_s"]) == (0, 4826)
    log.write_text("── 실패 (12초) ──\nEXIT 2\n")
    assert cli.run(*args, str(log))[0] == 0
    (run,) = stats.load_runs(cli.db)
    assert (run["exit_code"], run["duration_s"]) == (2, 12)
    # 기록은 1,000초인데 로그가 12초라 단계는 거기서 끊긴다
    assert run["time"]["phases_s"] == {"explore": 12, "develop": 0, "finish": 0}
    log.write_text("아직 진행 중\n")
    assert cli.run(*args, str(log))[0] == 0
    (run,) = stats.load_runs(cli.db)
    assert (run["exit_code"], run["duration_s"]) == (
        None,
        1000,
    )  # 로그가 없으면 기록 시각으로 센다


def test_stream_log_needs_exactly_one_collected_run(stats, cli, tmp_path):
    log = tmp_path / "stream.log"
    log.write_text("EXIT 0\n")
    code = stats.main(
        [
            "collect",
            "--db",
            str(cli.db),
            "--projects-dir",
            str(cli.projects),
            "--now",
            NOW_TEXT,
            "--log",
            str(log),
        ]
    )
    assert code == 2  # 대상이 다섯: 어느 실행의 로그인지 알 수 없다


# --- 5. report · SVG ------------------------------------------------------------


def test_report_compares_two_groups_by_median(runs, cli, tmp_path):
    out, svg = tmp_path / "report.md", tmp_path / "chart.svg"
    assert (
        cli.run("report", "--since", "all", "--out", str(out), "--svg", str(svg))[0]
        == 0
    )
    report = out.read_text(encoding="utf-8")
    assert "| 지표 | source-map 사용 (2건) | source-map 미사용 (2건) |" in report
    for row in (
        "| 실행 수 | 2 | 2 |",
        "| 실행 시간 | 30m | 28m |",  # (2400+1200)/2, (2400+1000)/2
        "| 첫 편집까지 | 10m | 20m |",  # (1010+300)/2 = 655초, (1800+600)/2
        "| 도구 합계 | 9.5 | 7 |",  # (14+5)/2, (10+4)/2
        "| 지도 비율 | 75% | 0% |",  # (0.5+1.0)/2
        "| 최대 컨텍스트 | 6,195 | 7,797.5 |",  # (9655+2735)/2, (13065+2530)/2
        "| 캐시 읽기 | 56,500 | 50,800 |",  # (98,400+14,600)/2, (90,100+11,500)/2
    ):
        assert row in report
    table1 = report.split("## 표 1 실행별", 1)[1].split("## 표 1-2", 1)[0]
    # (a): 실행 시간, 첫 편집까지, 도구 합계, 지도 비율 2/4, 범위 읽기 6/7,
    # 최대 컨텍스트, 개발 870초 / 시험 100초
    assert "(aaaaaaaa)" in table1 and "(cccccccc · 진행 중)" in table1
    assert "| 12-16 09:00 | 40m | 16m | 14 | 50% | 86% | 9,655 | 14m/1m |" in table1
    assert (
        "| 제목 | 시작 | 실행 시간 | 첫 편집까지 | 도구 합계 | 지도 비율 | 범위 읽기 비율 | 최대 컨텍스트 | 개발/시험 |"
        in table1
    )  # 표 1 은 아홉 열. kind별 수와 토큰은 show 와 JSON 에만 둔다
    assert "| 14 | 7 | 1 | 2 | 1 | 0 |" not in table1
    assert (
        "| src/config.rs | 1 | 36,000 | 98% | 1 |" in report
    )  # 표 3: 결과 글자 많은 순
    assert (
        "| src/main.rs | 5 | 396 | 1% | 2 |" in report
    )  # a(1번·36글자) + b(4번·360글자)
    assert "- 진행 중 1건은 표 1, 표 1-2 와 차트에만 나타나고" in report
    check_svg(
        svg.read_text(encoding="utf-8"),
        runs=5,
        stacked=22,
        first_edit=4,
        timed=8,
        guide=True,
    )


def test_report_baseline_splits_by_date_or_by_session(runs, cli):
    _, report = cli.run("report", "--since", "all", "--baseline", "2026-12-17")
    assert "| 지표 | 2026-12-17 앞 (2건) | 2026-12-17 뒤 (2건) |" in report
    assert "| 실행 시간 | 40m | 18m |" in report  # 앞 {a, b}, 뒤 {d, e}
    _, report = cli.run("report", "--since", "all", "--baseline", D[:8])
    assert f"| 지표 | {D[:8]}까지 (3건) | {D[:8]} 다음 (1건) |" in report
    assert "| 실행 시간 | 40m | 16m |" in report  # a·b·d 까지, 그 다음 e


def test_report_with_no_runs_is_empty_but_valid(cli, tmp_path):
    out, svg = tmp_path / "report.md", tmp_path / "chart.svg"
    assert (
        cli.run("report", "--since", "all", "--out", str(out), "--svg", str(svg))[0]
        == 0
    )
    assert "기간 안 실행이 없습니다" in out.read_text(encoding="utf-8")
    assert "걸린 실행이 없습니다" in out.read_text(encoding="utf-8")
    check_svg(svg.read_text(encoding="utf-8"), runs=0, stacked=0, first_edit=0, timed=0)


def test_report_on_stdout_is_not_mixed_with_status_lines(
    runs, stats, cli, tmp_path, capsys
):
    svg = tmp_path / "chart.svg"
    code = stats.main(
        [
            "report",
            "--since",
            "all",
            "--svg",
            str(svg),
            "--db",
            str(cli.db),
            "--now",
            NOW_TEXT,
        ]
    )
    captured = capsys.readouterr()
    assert code == 0 and svg.is_file()
    assert (
        "## 개선 신호" in captured.out and "차트:" not in captured.out
    )  # Markdown 그대로
    assert "차트:" in captured.err  # 상태 줄은 stderr


def test_report_period_ends_at_now(runs, cli):
    """기간은 실행의 끝 시각 기준이다. 12월 16일 실행 둘은 18시간 뒤 기준 12시간 밖이다."""
    code, report = cli.run("report", "--since", "12h")
    assert code == 0
    assert "- 기간: 최근 12h · 실행 3건" in report and "(bbbbbbbb" not in report


def check_svg(svg, runs, stacked, first_edit, timed, guide=False):
    """SVG 가 XML 로 읽히고 막대마다 <title> 수치가 있다. stacked·timed 은 0 이 아닌 조각의 합
    (kind별 도구 호출 수, 개발·시험 시간), guide 는 20분 기준선이 그림 안에 보이는지이다."""
    root = ET.fromstring(svg)
    rects = list(root.iter(f"{SVG_NS}rect"))
    bars = [rect for rect in rects if rect.get("data-bar")]
    assert len([rect for rect in bars if rect.get("data-bar") == "tools"]) == stacked
    assert (
        len([rect for rect in bars if rect.get("data-bar") == "first-edit"])
        == first_edit
    )
    assert len([rect for rect in bars if rect.get("data-bar") == "time"]) == timed
    assert (
        len(rects) >= runs * 2
    )  # 실행 수 × (kind 수 중 0 아닌 것) 이상(범례 9개 포함)
    assert all(rect.find(f"{SVG_NS}title") is not None for rect in bars)
    assert root.get("font-family") == "system-ui, sans-serif"
    text = " ".join(element.text or "" for element in root.iter(f"{SVG_NS}text"))
    if runs:
        assert "첫 편집까지 — 분" in text
        assert "실행별 시간 — 분" in text  # 세 번째 그림(개발·시험 누적, 분)
        assert "tool_search" in text  # 범례는 9종 고정
    if guide:  # 기준선은 첫 편집이 20분을 넘는 실행이 있어야 막대 끝보다 왼쪽에 보인다
        assert "20분 기준" in text


# --- show ----------------------------------------------------------------------


def test_show_prints_one_run_by_id_or_prefix(runs, stats, cli):
    code, shown = cli.run("show", A)
    assert code == 0
    for line in (
        "제목: A 지도 우선 실행 — store 리팩터링",
        "상태: 끝남 · EXIT 없음",
        "실행 시간: 40m",
        "첫 편집까지: 16m",  # 1010초: `1h 21m` 꼴이라 분까지만
        "지도 비율: 50%",
        "캐시 읽기: 98,400",
        "경고: 0",
        "read: 7",  # 표 1 에서 뺀 kind별 수와 토큰 4종은 show 에 있다
        "tool_search: 0",
        "출력 토큰: 1,500",
        "개발/시험: 14m/1m",
    ):
        assert line in shown
    code, shown = cli.run("show", "cccccccc")
    assert code == 0 and "상태: 진행 중" in shown
    code, shown = cli.run("show", "--json", A)
    stored = next(run for run in stats.load_runs(cli.db) if run["session_id"] == A)
    assert json.loads(shown) == stored


def test_show_rejects_unknown_or_ambiguous_session(runs, stats, cli):
    assert cli.run("show", "zzzzzzzz")[0] == 2
    assert cli.run("show", "")[0] == 2
    with pytest.raises(stats.StatsError, match="2건과 겹침"):
        stats.find_run([{"session_id": "ab-1"}, {"session_id": "ab-2"}], "ab")


def test_broken_db_is_an_error(stats, tmp_path):
    db = tmp_path / "runs.jsonl"
    db.write_text('{"schema": 1, "session_id": "x"}\n{broken\n', encoding="utf-8")
    with pytest.raises(stats.StatsError, match="2 줄이 깨졌습니다"):
        stats.load_runs(db)
    db.write_text('{"schema": 0, "session_id": "x"}\n', encoding="utf-8")
    with pytest.raises(stats.StatsError, match="schema 0"):
        stats.load_runs(db)


# --- 분류·시각·꼴 (함수 단위) ------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "args", "kind"),
    [
        ("Read", {}, "read"),
        ("NotebookRead", {}, "read"),
        ("MultiEdit", {}, "edit"),
        ("NotebookEdit", {}, "edit"),
        ("mcp__sourcemap__find_references", {}, "map"),
        ("Skill", {"skill": "source-map"}, "skill"),
        ("ToolSearch", {}, "tool_search"),
        ("WebFetch", {}, "other"),
        ("Bash", {"command": "cargo build 2>&1 | grep error"}, "build_test"),
        ("Bash", {"command": "uv run pytest -q"}, "build_test"),
        ("Bash", {"command": "go test ./..."}, "build_test"),
        ("Bash", {"command": "sed -n '1,40p' Cargo.toml"}, "search"),
        ("Bash", {"command": "cat notes.md | head -20"}, "search"),
        ("Bash", {"command": "ls -la; git status"}, "shell_other"),
        ("Bash", {"command": "ls node_modules"}, "shell_other"),
        ("Bash", {"command": "cmake -B build"}, "shell_other"),
        ("Bash", {}, "shell_other"),
    ],
)
def test_classify_tool(stats, name, args, kind):
    assert stats.classify_tool(name, args) == kind


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("7d", timedelta(days=7)),
        ("30d", timedelta(days=30)),
        ("24h", timedelta(hours=24)),
        ("45m", timedelta(minutes=45)),
        ("all", None),
    ],
)
def test_parse_since(stats, text, expected):
    assert stats.parse_since(text) == expected


def test_parse_since_rejects_other_text(stats):
    with pytest.raises(stats.StatsError, match="7d, 24h"):
        stats.parse_since("1w")


def test_parse_time_accepts_z_suffix_and_naive(stats):
    assert stats.parse_utc("2026-12-16T09:00:00.123Z") == datetime(
        2026, 12, 16, 9, 0, 0, 123000, tzinfo=UTC
    )
    assert stats.parse_utc("2026-12-16 18:00:00+09:00") == datetime(
        2026, 12, 16, 9, 0, tzinfo=UTC
    )
    with pytest.raises(stats.StatsError, match="ISO 8601"):
        stats.parse_time("어제")


def test_display_formats(stats):
    assert stats.fmt_int(1234567) == "1,234,567"
    assert stats.fmt_int(9.5) == "9.5"
    assert stats.fmt_int(None) == "—"
    assert [
        stats.fmt_duration(seconds) for seconds in (4860, 1250, 2400, 40, None)
    ] == ["1h 21m", "20m", "40m", "40s", "—"]
    assert (stats.fmt_pct(0.3125), stats.fmt_pct(None)) == ("31%", "—")


# --- 실행 파일 ------------------------------------------------------------------


def test_script_runs_by_itself_and_shows_usage():
    for args in (
        ["--help"],
        ["collect", "--help"],
        ["show", "--help"],
        ["report", "--help"],
    ):
        done = subprocess.run(
            [str(SCRIPT), *args],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert done.returncode == 0, done.stderr
        assert "zai-stats" in done.stdout
    done = subprocess.run(
        [str(SCRIPT)], check=False, capture_output=True, text=True, timeout=30
    )
    assert done.returncode == 2  # 사용법 오류


def test_usage_errors_exit_with_two(stats, cli, capsys):
    assert (
        stats.main(
            [
                "collect",
                "--db",
                str(cli.db),
                "--projects-dir",
                str(cli.projects),
                "--since",
                "x",
            ]
        )
        == 2
    )
    assert "--since" in capsys.readouterr().err
    assert (
        stats.main(["report", "--db", str(cli.db), "--now", "2026-13-45"]) == 2
    )  # 시각을 읽을 수 없음
    with pytest.raises(SystemExit) as stopped:
        stats.main(["nonsense"])
    assert stopped.value.code == 2


# --- 7. 2b: 시간 분류·제목 대체·하위 에이전트 -------------------------------------
# 시간은 손으로 잰 초. kind별 실행 시간은 KINDS 차례(read edit search build_test shell_other
# map skill tool_search other), 단계는 (탐색, 개발, 마무리), 정체는 입력을 받은 뒤
# 600초를 넘게 걸린 응답이다.
TIME_CASES = [
    (A, (7, 2, 2, 100, 0, 4, 2, 0, 0), 853, 2, 1427, 870, 100, (1010, 0, 1390)),
    (B, (6, 1, 3, 100, 1, 0, 0, 0, 0), 2279, 0, 0, 2290, 100, (1800, 0, 600)),
    (C, (1, 0, 0, 0, 0, 0, 0, 0, 1), 599, 1, 2879, 600, 0, (3480, 0, 0)),
    (D, (1, 1, 0, 100, 0, 1, 1, 0, 0), 1094, 0, 0, 1098, 100, (300, 0, 900)),
    (E, (1, 1, 1, 0, 1, 0, 0, 0, 0), 991, 0, 0, 995, 0, (600, 0, 400)),
]


@pytest.mark.parametrize(
    ("session", "exec_s", "model_s", "stalls", "stall_s", "dev_s", "test_s", "phases"),
    TIME_CASES,
    ids=[case[0][:8] for case in TIME_CASES],
)
def test_time_matches_hand_counted_values(
    runs, session, exec_s, model_s, stalls, stall_s, dev_s, test_s, phases
):
    """(a) 응답 a01·a02 앞에는 입력이 없고, a08 앞 639초와 a12 앞 788초가 정체다.
    (c) 11:00:01 → 11:10:00 의 599초는 모델 시간으로 남고 other 1초는 개발 시간에 더하지 않는다."""
    time = runs[session]["time"]
    assert list(time["tool_exec_s_by_kind"].values()) == list(exec_s)
    assert (time["model_s"], time["api_stalls"], time["api_stall_s"]) == (
        model_s,
        stalls,
        stall_s,
    )
    assert (time["dev_s"], time["test_s"]) == (dev_s, test_s)
    assert time["phases_s"] == dict(zip(("explore", "develop", "finish"), phases))
    assert time["test_share"] == pytest.approx(test_s / (dev_s + test_s))


def test_api_stall_threshold_is_strictly_over_600_seconds(stats, tmp_path):
    """도구 결과 뒤 600초까지는 모델 시간이고 601초부터 정체다."""
    call = {
        "id": "m1",
        "model": "glm-5.4",
        "content": [
            {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}
        ],
    }
    reply = {
        "id": "m2",
        "model": "glm-5.4",
        "content": [{"type": "text", "text": "끝"}],
    }
    done = {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "x"}]}

    def time_of(label, result_at, reply_at):  # 호출 10:00:00 → 결과 → 다음 응답
        path = tmp_path / label / "-w" / "abababab-0009-4000-8000-000000000009.jsonl"
        path.parent.mkdir(parents=True)
        path.write_text(
            "\n".join(
                [
                    record("assistant", call),
                    record("user", done, result_at),
                    record("assistant", reply, reply_at),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        return stats.build_run(stats.parse_session(path, "glm-"), NOW)["time"]

    within = time_of("within", "2026-12-17T10:00:01Z", "2026-12-17T10:10:01Z")
    over = time_of("over", "2026-12-17T10:00:00Z", "2026-12-17T10:10:01Z")
    assert (within["model_s"], within["api_stalls"]) == (600, 0)
    assert (over["model_s"], over["api_stalls"], over["api_stall_s"]) == (0, 1, 601)


def test_parallel_calls_in_one_response_are_timed_each(time_runs):
    """t_f01(Bash)·t_f02(Read) 는 한 응답(10:00:05)에서 나갔다. 늦은 결과가 10:12:05 라
    벽시계는 720초인데 둘을 따로 재어 더하면 1,435초다."""
    exec_by_kind = time_runs[F]["time"]["tool_exec_s_by_kind"]
    assert (exec_by_kind["build_test"], exec_by_kind["read"]) == (
        720,
        715,
    )  # 10:00:05 → 10:12:05, 10:00:05 → 10:12:00


def test_call_without_result_is_not_timed_and_adds_a_warning(time_runs):
    run = time_runs[F]  # t_f04(cargo test, 10:12:08) 는 결과가 없다
    assert run["time"]["tool_exec_s_by_kind"]["build_test"] == 720  # t_f01 것만
    assert (run["tools"]["total"], run["warnings"]) == (4, 1)  # 호출은 세되 경고 하나


def test_run_without_edits_spends_all_time_in_explore(time_runs):
    """편집이 없으면 탐색 = 첫 기록(14:00:10) → 마지막 기록(14:01:00) = 실행 시간."""
    run = time_runs[H]
    assert run["time"]["phases_s"] == {"explore": 50, "develop": 0, "finish": 0}
    assert run["duration_s"] == 50


# --- 실행의 끝과 단계의 합: CLI 알림 레코드·로그 실행 시간·진행 중 --------------------


def session_file(tmp_path, session):
    """자료 파일 경로. FAILED 는 자료 H 뒤에 CLI 알림 레코드를 덧붙인 파일을 임시 폴더에 만든다."""
    if session != FAILED:
        return FIXTURES / f"{session}.jsonl"
    path = tmp_path / "-work-demo" / f"{FAILED}.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text(
        (FIXTURES / f"{H}.jsonl").read_text(encoding="utf-8")
        + record("assistant", NOTICE, NOTICE_AT)
        + "\n",
        encoding="utf-8",
    )
    return path


def test_notice_written_after_failure_is_not_the_run_s_last_record(stats, tmp_path):
    """탐색은 첫 기록부터 그 실행의 마지막 기록까지다. API 재시도를 포기하며 CLI 가 3시간 43분 뒤에
    쓴 알림 레코드는 실행의 기록이 아니므로 실행 시간·끝 시각·진행 중 판정에도 들어가지 않는다."""
    run = stats.build_run(
        stats.parse_session(session_file(tmp_path, FAILED), "glm-"),
        datetime(2026, 12, 15, 17, 45, tzinfo=UTC),  # 알림이 1분 전에 쓰였다
    )
    assert run["time"]["phases_s"] == {"explore": 50, "develop": 0, "finish": 0}
    assert (run["duration_s"], run["ended_at"], run["in_progress"]) == (
        50,
        "2026-12-15T14:01:00Z",
        False,
    )


@pytest.mark.parametrize("logged", [None, 7], ids=["기록으로", "로그 7초"])
@pytest.mark.parametrize("session", ALL_RUNS, ids=RUN_IDS)
def test_phases_never_exceed_run_duration(stats, tmp_path, session, logged):
    """단계 셋의 합은 어느 실행에서나 duration_s 를 넘지 않는다. 로그의 실행 시간이 기록보다 짧으면
    (7초) 단계는 거기서 끊긴다. 어느 자료의 첫 편집도 7초 뒤라 전부 탐색이다."""
    run = stats.build_run(
        stats.parse_session(session_file(tmp_path, session), "glm-"),
        NOW,
        None if logged is None else {"duration_s": logged},
    )
    phases = run["time"]["phases_s"]
    if logged is not None:
        assert run["duration_s"] == logged
        assert phases == {"explore": logged, "develop": 0, "finish": 0}
    assert min(phases.values()) >= 0 and sum(phases.values()) <= run["duration_s"]


@pytest.mark.parametrize(
    ("session", "logged", "phases"),
    [
        (A, 1200, (1010, 0, 190)),  # 첫 편집(1,010초)은 안, 마지막 기록(2,400초)은 밖
        (D, 600, (300, 0, 300)),
        (F, 870, (721, 0, 149)),
    ],
    ids=["aaaaaaaa", "dddddddd", "ffffffff"],
)
def test_phases_stop_where_a_shorter_logged_duration_ends(
    stats, session, logged, phases
):
    """로그의 실행 시간이 첫 편집과 마지막 기록 사이면 마무리가 짧아질 뿐이다."""
    run = stats.build_run(
        stats.parse_session(FIXTURES / f"{session}.jsonl", "glm-"),
        NOW,
        {"duration_s": logged},
    )
    assert run["time"]["phases_s"] == dict(
        zip(("explore", "develop", "finish"), phases, strict=True)
    )


def test_in_progress_run_is_timed_up_to_its_own_last_record(stats):
    """진행 중 실행(자료 C, 마지막 기록 11:58:00Z)의 단계는 기준 시각에서 자라지 않는다."""
    session = stats.parse_session(FIXTURES / f"{C}.jsonl", "glm-")
    for now, ongoing in ((NOW, True), (NOW + timedelta(hours=1), False)):
        run = stats.build_run(session, now)
        assert run["in_progress"] is ongoing
        assert run["time"]["phases_s"] == {"explore": 3480, "develop": 0, "finish": 0}
        assert run["duration_s"] == 3480


def test_title_falls_back_to_the_first_user_message(time_runs):
    """enqueue 가 없는 실행(-p)은 첫 user 메시지의 첫 줄. `# ` 를 떼고 60자에서 자른다."""
    title = time_runs[F]["title"]  # 둘째 줄 "본문"과 뒤의 user 메시지는 제목이 아니다
    assert len(title) == 60
    assert title == "F -p run — title line 012345678901234567890123456789ABCDEFXY"
    assert time_runs[H]["title"] == "코드 구조만 설명해 줘"
    assert (
        time_runs[G]["title"] == "G 하위 에이전트 실행 — 문서 폴더 조사"
    )  # enqueue 우선


def test_sidechain_records_are_counted_apart_from_the_main_line(time_runs):
    run = time_runs[G]  # 하위 에이전트가 Read·Edit, 본줄이 Agent·Edit
    tools, time = run["tools"], run["time"]
    assert (tools["total"], tools["by_kind"]["edit"], tools["by_kind"]["other"]) == (
        2,
        1,
        1,
    )
    side_tools, side_time = tools["sidechain"], time["sidechain"]
    assert (
        side_tools["total"],
        side_tools["by_kind"]["read"],
        side_tools["by_kind"]["edit"],
    ) == (
        2,
        1,
        1,
    )
    assert (
        time["tool_exec_s_by_kind"]["other"],
        time["tool_exec_s_by_kind"]["edit"],
    ) == (
        300,
        2,
    )  # 08:00:00 → 08:05:00, 08:05:10 → 08:05:12
    assert (time["model_s"], time["dev_s"]) == (58, 60)  # 10초 + 48초
    assert time["phases_s"] == {"explore": 310, "develop": 0, "finish": 50}
    assert (
        side_time["tool_exec_s_by_kind"]["read"],
        side_time["tool_exec_s_by_kind"]["edit"],
        side_time["model_s"],
    ) == (3, 2, 2)
    # 하위 에이전트의 편집(08:00:10)은 본줄의 첫 편집이 아니고, 그 읽기는 본줄 컨텍스트가 아니다
    assert run["milestones_s"]["first_edit"] == 310
    assert run["context"]["read"]["calls"] == 0


def test_report_has_time_table_test_signal_and_time_chart(
    time_runs, time_cli, tmp_path
):
    out, svg = tmp_path / "report.md", tmp_path / "chart.svg"
    assert (
        time_cli.run("report", "--since", "all", "--out", str(out), "--svg", str(svg))[
            0
        ]
        == 0
    )
    report = out.read_text(encoding="utf-8")
    table = report.split("## 표 1-2 시간", 1)[1].split("## 표 2", 1)[0]
    assert (
        "| 제목 | 개발 | 시험 | 시험 비율 | API 정체 | 탐색 | 개발 단계 | 마무리 |"
        in table
    )
    assert (
        "| F -p run — title line 012345678901234567 (ffffffff) | 12m | 12m | 50% | — | 12m | 0s | 17m |"
        in table
    )
    assert "(gggggggg) | 1m | 0s | 0% | — | 5m | 0s | 50s |" in table
    assert "(hhhhhhhh) | 1m | 0s | 0% | — | 50s | 0s | 0s |" in table
    assert "병렬 호출) 합계가 벽시계 시간을 넘을 수 있다" in table  # 각주
    flagged = report.split("## 개선 신호", 1)[1]
    assert "- 시험 실행 40% 초과: 50%" in flagged
    assert "API 정체 " not in flagged  # 이 셋에는 정체가 없다
    check_svg(svg.read_text(encoding="utf-8"), runs=3, stacked=7, first_edit=2, timed=4)


def test_run_collected_before_time_shows_dashes_in_time_columns(
    runs, stats, cli, tmp_path
):
    """time 을 재기 전에 모은 줄(1·2단계 빌드)이 섞여 있어도 보고서와 차트가 깨지지 않는다."""
    stale = [
        {key: value for key, value in run.items() if key != "time"}
        for run in runs.values()
    ]
    stats.write_jsonl(cli.db, stale)
    out, svg = tmp_path / "report.md", tmp_path / "chart.svg"
    assert (
        cli.run("report", "--since", "all", "--out", str(out), "--svg", str(svg))[0]
        == 0
    )
    report = out.read_text(encoding="utf-8")
    table = report.split("## 표 1-2 시간", 1)[1].split("## 표 2", 1)[0]
    assert "| — | — | — | — | — | — | — |" in table
    assert "시험 실행 40% 초과" not in report and "API 정체 2회" not in report
    chart = svg.read_text(encoding="utf-8")
    assert "시간 없음" in chart
    check_svg(chart, runs=5, stacked=22, first_edit=4, timed=0, guide=True)
