"""zai-stats 테스트 — 가짜 대화 기록(tests/fixtures/zai-stats)만으로 검증한다. 실제 기록은 열지 않는다.

정답은 모두 손으로 계산한 값이다. 결과 글자 수는 두 규칙으로 세었다.

- `0123456789`(10글자) 뭉치 n개 = 10n 글자
- Read 결과의 번호 붙은 줄 하나(`     1→0123456789\\n`) = 6 + 1 + 10 + 1 = 18글자

자료 다섯(파일 이름 = session-id 의 앞 8글자): (a) aaaaaaaa 지도 사용·범위 읽기,
(b) bbbbbbbb grep·전체 읽기, (c) cccccccc 깨진 줄·모르는 레코드·진행 중,
(d) dddddddd 지도 사용, (e) eeeeeeee 지도 미사용(cwd 가 다름).
"""

import importlib.machinery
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
    """확장자 없는 스크립트를 모듈로 불러 함수 단위로도 시험한다."""
    loader = importlib.machinery.SourceFileLoader("zai_stats", str(SCRIPT))
    spec = importlib.util.spec_from_loader("zai_stats", loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules["zai_stats"] = module  # dataclass 가 모듈 전역을 찾을 수 있게
    loader.exec_module(module)
    return module


@pytest.fixture
def cli(stats, tmp_path, capsys):
    """CLI 를 프로세스 안에서 돌린다. 기록 폴더·DB 는 임시 폴더, 수정 시각·기준 시각은 NOW 고정."""
    projects = tmp_path / "projects" / "-work-demo"
    projects.mkdir(parents=True)
    for path in FIXTURES.glob("*.jsonl"):
        shutil.copy(path, projects / path.name)
        os.utime(projects / path.name, (NOW.timestamp(), NOW.timestamp()))

    def run(*args, now=NOW_TEXT):
        code = stats.main([*args, "--db", str(db), "--now", now])
        return code, capsys.readouterr().out

    db = tmp_path / "runs.jsonl"
    return SimpleNamespace(run=run, db=db, projects=projects.parent)


@pytest.fixture
def runs(stats, cli):
    """자료 다섯을 모은 뒤 session_id → 실행 기록."""
    code, out = cli.run(
        "collect", "--projects-dir", str(cli.projects), "--since", "all"
    )
    assert code == 0, out
    return {run["session_id"]: run for run in stats.load_runs(cli.db)}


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
        "같은 파일 반복 읽음: src/store.rs 6번"
    ]
    assert stats.improvement_signals(runs[B]) == [
        "첫 편집까지 20분 초과: 30m",
        "지도 비율 낮음: 0%",
        "큰 파일 전체 읽기: src/config.rs 2,000줄",
        "source-map 없음",
    ]
    assert stats.improvement_signals(runs[D]) == []
    assert stats.improvement_signals(runs[E]) == [
        "지도 비율 낮음: 0%",
        "source-map 없음",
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


def record(kind, message):
    base = {
        "type": kind,
        "timestamp": "2026-12-17T10:00:00Z",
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
    table1 = report.split("## 표 1", 1)[1].split("## 표 2", 1)[0]
    # (a): 실행 시간, 첫 편집까지, 도구 합계, kind 별(read edit search build_test shell_other map skill tool_search other)
    assert "(aaaaaaaa)" in table1 and "(cccccccc · 진행 중)" in table1
    assert (
        "| 12-16 09:00 | 40m | 16m | 14 | 7 | 1 | 2 | 1 | 0 | 2 | 1 | 0 | 0 |" in table1
    )
    assert (
        "| src/config.rs | 1 | 36,000 | 98% | 1 |" in report
    )  # 표 3: 결과 글자 많은 순
    assert (
        "| src/main.rs | 5 | 396 | 1% | 2 |" in report
    )  # a(1번·36글자) + b(4번·360글자)
    assert "- 진행 중 1건은 표 1 과 차트에만 나타나고" in report
    check_svg(svg.read_text(encoding="utf-8"), runs=5, stacked=22, first_edit=4)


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
    check_svg(svg.read_text(encoding="utf-8"), runs=0, stacked=0, first_edit=0)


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


def check_svg(svg, runs, stacked, first_edit):
    """SVG 가 XML 로 읽히고 막대마다 <title> 수치가 있다. stacked 은 0 이 아닌 kind 조각의 합이다."""
    root = ET.fromstring(svg)
    rects = list(root.iter(f"{SVG_NS}rect"))
    bars = [rect for rect in rects if rect.get("data-bar")]
    assert len([rect for rect in bars if rect.get("data-bar") == "tools"]) == stacked
    assert (
        len([rect for rect in bars if rect.get("data-bar") == "first-edit"])
        == first_edit
    )
    assert (
        len(rects) >= runs * 2
    )  # 실행 수 × (kind 수 중 0 아닌 것) 이상(범례 9개 포함)
    assert all(rect.find(f"{SVG_NS}title") is not None for rect in bars)
    assert root.get("font-family") == "system-ui, sans-serif"
    text = " ".join(element.text or "" for element in root.iter(f"{SVG_NS}text"))
    if runs:
        assert "첫 편집까지 — 분" in text and "20분 기준" in text
        assert "tool_search" in text  # 범례는 9종 고정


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
