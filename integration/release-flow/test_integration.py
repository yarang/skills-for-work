"""release-flow 통합 인수 테스트 I1~I8 (설계서 「통합 인수 조건」).

CLI만 subprocess로 부르고 `rf`를 import하지 않습니다. 기대값은 설계서의 통합 인수
조건과 계약 C4·C11·C13·C14에서 손으로 도출한 리터럴입니다.
"""

from __future__ import annotations

import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import pytest
from conftest import (
    LEVELS_SHARED_MAJOR,
    LEVELS_SHARED_MINOR,
    MUTUAL_SPEC,
    NESTED_UNIT_SPEC,
    SPEC_NAME,
    TWO_UNITS_SPEC,
    WS_RANGE_WIDE_SPEC,
    GitRepo,
    as_json,
    check_named,
    checks_of,
    codes_of,
    copy_without_git,
    pipe_cli,
    plan_of,
    plugin_json,
    remove_spec,
    rows_of,
    run_cli,
    snapshot,
    unchanged_of,
    write_levels,
)


def _object(value: object) -> dict[str, object]:
    """JSON 개체 칸을 표로 좁힙니다."""
    assert isinstance(value, dict)
    return value


def _table(document: Mapping[str, object], key: str) -> list[dict[str, object]]:
    """JSON 개체의 목록 칸을 표 목록으로 좁힙니다."""
    value = document[key]
    assert isinstance(value, list)
    assert all(isinstance(item, dict) for item in value)
    return value


# ── I1 전체 흐름 ──


def test_i1_plan_without_levels_exits_1_and_leaves_shared_level_null(
    two_units: GitRepo,
) -> None:
    """I1: `plan` → 종료 1, shared 행의 수준은 null입니다."""
    result = run_cli("plan", "--repo", str(two_units.path), cwd=two_units.path)
    assert result.returncode == 1
    shared = [row for row in rows_of(as_json(result.stdout)) if row["id"] == "shared"]
    assert len(shared) == 1
    assert _object(shared[0]["level"])["value"] is None


def test_i1_plan_with_levels_bumps_shared_then_transfers_to_consumer(
    two_units: GitRepo, workdir: Path
) -> None:
    """I1: levels.json(shared minor estimate)를 tmp에 쓰고 `plan --levels` → row1 shared
    `0.2.2→0.3.0`, row2 work-standards `전이` `0.6.0→0.6.1`(`depends_on_rows=[1]`,
    `layer=2`), 종료 1."""
    levels = write_levels(workdir, LEVELS_SHARED_MINOR)
    result = run_cli("plan", "--repo", str(two_units.path), "--levels", levels, cwd=two_units.path)
    assert result.returncode == 1
    rows = rows_of(as_json(result.stdout))
    cells = [(row["row"], row["id"], row["kind"], row["from"], row["to"]) for row in rows]
    assert cells == [
        (1, "shared", "변경", "0.2.2", "0.3.0"),
        (2, "work-standards", "전이", "0.6.0", "0.6.1"),
    ]
    assert (rows[1]["depends_on_rows"], rows[1]["layer"]) == ([1], 2)


def test_i1_render_of_piped_plan_has_the_two_task_rows(two_units: GitRepo, workdir: Path) -> None:
    """I1: `plan ... | render --plan -`의 출력에 두 할 일 줄이 정확히 있습니다."""
    levels = write_levels(workdir, LEVELS_SHARED_MINOR)
    piped = pipe_cli(
        ("plan", "--repo", str(two_units.path), "--levels", levels),
        ("render", "--plan", "-"),
        cwd=two_units.path,
    )
    assert (piped.first, piped.second) == (1, 0), piped.stderr
    lines = piped.stdout.splitlines()
    assert "| 1 | shared | 버전 올림·CHANGELOG·태그 | — | 아니오 |" in lines
    expected = (
        "| 2 | developer | 버전 올림·CHANGELOG·태그; 범위 갱신: shared >=0.2.0 <0.3 | 1 | 아니오 |"
    )
    assert expected in lines


# ── I2 결정성 ──


def test_i2_plan_and_render_are_byte_for_byte_deterministic(
    two_units: GitRepo, workdir: Path
) -> None:
    """I2: 같은 저장소와 입력으로 `plan`을 두 번 돌리면 stdout이 바이트 단위로 같습니다.
    `render`도 같습니다."""
    levels = write_levels(workdir, LEVELS_SHARED_MINOR)
    args = ("plan", "--repo", str(two_units.path), "--levels", levels)
    first = run_cli(*args, cwd=two_units.path)
    second = run_cli(*args, cwd=two_units.path)
    assert first.returncode == second.returncode
    assert first.stdout != ""
    assert first.stdout.encode("utf-8") == second.stdout.encode("utf-8")

    plan_file = workdir / "plan.json"
    plan_file.write_text(first.stdout, encoding="utf-8")
    rendered = [run_cli("render", "--plan", str(plan_file), cwd=workdir).stdout for _ in range(2)]
    assert rendered[0] != ""
    assert rendered[0].encode("utf-8") == rendered[1].encode("utf-8")


# ── I3 읽기 전용 ──


@dataclass(frozen=True)
class Command:
    """I3이 돌려 보는 CLI 호출 하나. `pipe_to`가 있으면 stdout을 그 명령의 stdin으로 넘깁니다."""

    args: tuple[str, ...]
    stdin: str | None = None
    pipe_to: tuple[str, ...] | None = None


def _input_files(repo: GitRepo, workdir: Path) -> tuple[str, str, str, Path]:
    """I3이 쓰는 저장소 밖 입력 파일: (levels 경로, 깨진 plan 경로, 없는 경로, 빈 폴더)."""
    levels = write_levels(workdir, LEVELS_SHARED_MINOR)
    plan_file = workdir / "plan.json"
    plan_file.write_text(
        run_cli("plan", "--repo", str(repo.path), cwd=repo.path).stdout, encoding="utf-8"
    )
    broken = workdir / "broken.json"
    broken.write_text('{"schema": 1,', encoding="utf-8")
    empty = workdir / "empty"
    empty.mkdir()
    missing = str(workdir / "does-not-exist")
    return levels, str(broken), missing, empty


def _commands(repo: GitRepo, workdir: Path) -> dict[str, Command]:
    """I1~I11이 쓰는 명령 형태. 픽스처에 파일을 더하지 않는 것만 모았습니다
    (파일을 더하는 I6·I7·I10은 각 테스트에서 실행 앞뒤를 따로 비교합니다)."""
    home = str(repo.path)
    levels, broken, missing, empty = _input_files(repo, workdir)
    return {
        "plan": Command(("plan", "--repo", home)),
        "plan-default-repo": Command(("plan",)),
        "plan-levels": Command(("plan", "--repo", home, "--levels", levels)),
        "plan-levels-missing": Command(("plan", "--repo", home, "--levels", missing)),
        "plan-spec-stdin": Command(("plan", "--repo", home, "--spec", "-"), stdin=MUTUAL_SPEC),
        "plan-spec-missing": Command(("plan", "--repo", home, "--spec", missing)),
        "plan-repo-missing": Command(("plan", "--repo", missing)),
        "plan-no-git-copy": Command(("plan", "--repo", str(copy_without_git(repo, workdir)))),
        "plan-pipe-render": Command(
            ("plan", "--repo", home, "--levels", levels), pipe_to=("render", "--plan", "-")
        ),
        "validate-spec-file": Command(("validate", "--spec", str(repo.path / SPEC_NAME))),
        "validate-spec-stdin": Command(("validate", "--spec", "-"), stdin=TWO_UNITS_SPEC),
        "validate-spec-missing": Command(("validate", "--spec", missing)),
        "scan": Command(("scan", "--repo", home)),
        "scan-repo-empty": Command(("scan", "--repo", str(empty))),
        "render-plan-file": Command(
            ("render", "--plan", str(workdir / "plan.json")),
        ),
        "render-plan-broken": Command(("render", "--plan", broken)),
        "render-plan-missing": Command(("render", "--plan", missing)),
        "unknown-subcommand": Command(("frobnicate",)),
    }


_COMMAND_NAMES: tuple[str, ...] = (
    "plan",
    "plan-default-repo",
    "plan-levels",
    "plan-levels-missing",
    "plan-spec-stdin",
    "plan-spec-missing",
    "plan-repo-missing",
    "plan-no-git-copy",
    "plan-pipe-render",
    "validate-spec-file",
    "validate-spec-stdin",
    "validate-spec-missing",
    "scan",
    "scan-repo-empty",
    "render-plan-file",
    "render-plan-broken",
    "render-plan-missing",
    "unknown-subcommand",
)


def test_i3_command_list_covers_every_prepared_command(two_units: GitRepo, workdir: Path) -> None:
    """I3 목록 준비 검사: 이름 목록과 실제 명령 딕셔너리의 키가 같아야 합니다."""
    assert set(_commands(two_units, workdir)) == set(_COMMAND_NAMES)


def _execute(command: Command, *, cwd: Path) -> tuple[int, int, str]:
    """명령을 돌리고 (종료 코드, 파이프 뒤 종료 코드, stderr 합)을 돌려줍니다."""
    if command.pipe_to is not None:
        piped = pipe_cli(command.args, command.pipe_to, cwd=cwd)
        return piped.first, piped.second, piped.stderr
    result: subprocess.CompletedProcess[str] = run_cli(*command.args, cwd=cwd, stdin=command.stdin)
    return result.returncode, 0, result.stderr


@pytest.mark.parametrize(
    "with_spec", [pytest.param(True, id="with-spec"), pytest.param(False, id="no-spec")]
)
@pytest.mark.parametrize("name", _COMMAND_NAMES)
def test_i3_no_command_changes_the_fixture(
    two_units: GitRepo, workdir: Path, with_spec: bool, name: str
) -> None:
    """I3 읽기 전용: 명령 뒤 `git status --porcelain --ignored`와 파일 트리가 명령 전과
    같습니다. 명세 없는 픽스처에는 `release-flow.toml`이 생기지 않습니다."""
    if not with_spec:
        remove_spec(two_units)
    before = snapshot(two_units)
    outcome = _execute(_commands(two_units, workdir)[name], cwd=two_units.path)
    assert snapshot(two_units) == before, f"{name} 뒤에 저장소가 달라졌습니다: {outcome}"
    if not with_spec:
        assert not (two_units.path / SPEC_NAME).exists()


# ── I4 제공자 먼저 ──


def test_i4_mutual_dependency_blocks_plan_and_validate(two_units: GitRepo) -> None:
    """I4: shared↔ws 상호 의존 명세 → `plan` 종료 4, `rows==[]`, provider-first block의
    detail은 `"shared → work-standards → shared"`. `validate` 종료 4, error code `cycle`."""
    planned = run_cli(
        "plan",
        "--repo",
        str(two_units.path),
        "--spec",
        "-",
        cwd=two_units.path,
        stdin=MUTUAL_SPEC,
    )
    assert planned.returncode == 4
    document = as_json(planned.stdout)
    assert document["rows"] == []
    provider_first = check_named(document, "provider-first")
    assert provider_first["result"] == "block"
    assert provider_first["detail"] == "shared → work-standards → shared"

    validated = run_cli("validate", "--spec", "-", cwd=two_units.path, stdin=MUTUAL_SPEC)
    assert validated.returncode == 4
    assert codes_of(_table(as_json(validated.stdout), "errors")) == ["cycle"]


# ── I5 소비자 범위 ──


def test_i5_wide_consumer_range_keeps_consumer_in_unchanged(
    two_units: GitRepo, workdir: Path
) -> None:
    """I5: 범위를 `">=0.2.0 <0.4"`로 바꾸면 levels minor 뒤 ws는 행이 아니라 `unchanged`에
    들어가고, reason에 제공자와 그 버전, 범위가 들어 있습니다.

    조사까지 단언하지 않습니다. I5는 `"제공자 shared 0.3.0이 범위"`라고 적었고 C13 규칙 10은
    `"; 제공자 <p> <to>가 범위 <range> 충족"`이라고 적어 설계서 안에서 어긋납니다
    (보고서 「계약 문제」). 두 조항이 공통으로 요구하는 부분만 봅니다.
    """
    levels = write_levels(workdir, LEVELS_SHARED_MINOR)
    result = run_cli(
        "plan",
        "--repo",
        str(two_units.path),
        "--spec",
        "-",
        "--levels",
        levels,
        cwd=two_units.path,
        stdin=WS_RANGE_WIDE_SPEC,
    )
    document = as_json(result.stdout)
    assert [row["id"] for row in rows_of(document)] == ["shared"]
    unchanged = unchanged_of(document)
    assert [item["id"] for item in unchanged] == ["work-standards"]
    reason = str(unchanged[0]["reason"])
    assert "제공자 shared 0.3.0" in reason
    assert "범위" in reason


def test_i5_major_level_before_1_0_bumps_shared_to_0_3_0(two_units: GitRepo, workdir: Path) -> None:
    """I5: levels major(0.x, pre_1_0_breaking minor) → shared `0.3.0`."""
    levels = write_levels(workdir, LEVELS_SHARED_MAJOR)
    result = run_cli("plan", "--repo", str(two_units.path), "--levels", levels, cwd=two_units.path)
    shared = [row for row in rows_of(as_json(result.stdout)) if row["id"] == "shared"]
    assert len(shared) == 1
    assert shared[0]["to"] == "0.3.0"


# ── I6 버전 정본 한 곳 ──


def test_i6_mirror_with_a_different_version_blocks(two_units: GitRepo) -> None:
    """I6: `shared/package.json`(version 0.2.3)을 추가 → `plan` 종료 4, single-source block,
    target `shared`. 실행 뒤 저장소도 그대로입니다."""
    two_units.write("shared/package.json", plugin_json("shared", "0.2.3"))
    two_units.commit("c3")
    before = snapshot(two_units)
    result = run_cli("plan", "--repo", str(two_units.path), cwd=two_units.path)
    assert result.returncode == 4
    single_source = check_named(as_json(result.stdout), "single-source")
    assert (single_source["result"], single_source["target"]) == ("block", "shared")
    assert snapshot(two_units) == before


# ── I7 한 커밋 한 단위 ──


def test_i7_nested_unit_path_warns_one_commit_one_unit(two_units: GitRepo) -> None:
    """I7: `developer/sub/.claude-plugin/plugin.json`을 세 번째 단위로 명세에 추가 →
    one-commit-one-unit warn, 종료 1 이상."""
    two_units.write("developer/sub/.claude-plugin/plugin.json", plugin_json("sub", "0.1.0"))
    two_units.commit("c3")
    before = snapshot(two_units)
    result = run_cli(
        "plan",
        "--repo",
        str(two_units.path),
        "--spec",
        "-",
        cwd=two_units.path,
        stdin=NESTED_UNIT_SPEC,
    )
    assert result.returncode >= 1
    warned = [
        check
        for check in checks_of(as_json(result.stdout))
        if check["name"] == "one-commit-one-unit" and check["result"] == "warn"
    ]
    assert warned != []
    assert snapshot(two_units) == before


# ── I8 변경 후 버전 그대로 ──


def test_i8_changed_files_with_same_version_warns_for_shared(two_units: GitRepo) -> None:
    """I8: I1의 첫 `plan`에서 changed-same-version이 warn이고 target이 `shared`입니다."""
    changed = check_named(plan_of(two_units), "changed-same-version")
    assert (changed["result"], changed["target"]) == ("warn", "shared")
