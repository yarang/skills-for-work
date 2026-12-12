"""release-flow 통합 인수 테스트 I9~I15 (설계서 「통합 인수 조건」).

CLI만 subprocess로 부르고 `rf`를 import하지 않습니다. I13 가운데 템플릿 검증은
행 6의 `templates/release-flow.toml`이 있어야 통과합니다.
"""

from __future__ import annotations

import subprocess
from collections.abc import Mapping
from pathlib import Path

from conftest import (
    DUPLICATE_ID_SPEC,
    MUTUAL_SPEC,
    NEW_PROJECT_SPEC,
    PLANNED_WITH_MANIFEST_SPEC,
    REPO_ROOT,
    SCRIPT,
    SHARED_AUTHORED_STALE_SPEC,
    TEMPLATE,
    GitRepo,
    as_json,
    codes_of,
    copy_without_git,
    mismatches_of,
    plan_of,
    plugin_json,
    questions_of,
    rows_of,
    run_cli,
    snapshot,
    unchanged_of,
)

_UV_TIMEOUT_SECONDS = 120  # I15는 uv가 캐시에서 스크립트 환경을 만들 시간을 둡니다.
_STRUCTURE_HEADER = "| 단위 | 디렉터리 | 매니페스트 | 초기 버전 | 분리 근거 |"
_TASK_SECTION = "## 작업 분해"
_STRUCTURE_SECTION = "## 구조안"


def _empty_dir(workdir: Path) -> Path:
    """저장소 밖의 빈 디렉터리(I13 신규 모드 진입용)."""
    empty = workdir / "new-project"
    empty.mkdir()
    return empty


# ── I9 소유권 병합 ──


def test_i9_stale_authored_current_is_reported_not_overwritten(
    two_units: GitRepo, workdir: Path
) -> None:
    """I9: 명세에 shared `current="0.0.9"`, 실제 0.2.2 → `mismatches`에
    `{"unit":"shared","field":"version.current","authored":"0.0.9","scanned":"0.2.2"}`.
    변경 행의 `from`은 `"0.2.2"`입니다. 명세 파일 바이트는 실행 전후가 같습니다."""
    spec_file = workdir / "release-flow.toml"
    spec_file.write_text(SHARED_AUTHORED_STALE_SPEC, encoding="utf-8")
    before = spec_file.read_bytes()

    result = run_cli(
        "plan", "--repo", str(two_units.path), "--spec", str(spec_file), cwd=two_units.path
    )

    document = as_json(result.stdout)
    expected = {
        "unit": "shared",
        "field": "version.current",
        "authored": "0.0.9",
        "scanned": "0.2.2",
    }
    assert expected in mismatches_of(document)
    shared = [row for row in rows_of(document) if row["id"] == "shared"]
    assert len(shared) == 1
    assert shared[0]["from"] == "0.2.2"
    assert spec_file.read_bytes() == before


# ── I10 planned→existing 전이 ──


def _inferences_of(document: Mapping[str, object]) -> list[dict[str, object]]:
    """plan.json의 `baseline_inferences` 목록을 표 목록으로 좁힙니다(A43·A51)."""
    assert "baseline_inferences" in document, f"baseline_inferences 키 없음: {sorted(document)}"
    value = document["baseline_inferences"]
    assert isinstance(value, list)
    assert all(isinstance(item, dict) for item in value)
    return value


def test_i10_planned_unit_with_existing_manifest_is_treated_as_existing(
    two_units: GitRepo,
) -> None:
    """I10·A51: `status="planned"`인 단위 `newpkg`(path에 package.json 0.1.0이 이미 있음) →
    `newpkg`는 `신규` 행이 아니고 existing으로 다뤄집니다. 태그가 없으므로 단위 도입 커밋을
    baseline으로 추정(`baseline_inferences` 1건)하고 `no-baseline` 질문은 없습니다."""
    two_units.write("newpkg/package.json", plugin_json("newpkg", "0.1.0"))
    introduced = two_units.commit("c3")
    before = snapshot(two_units)

    result = run_cli(
        "plan",
        "--repo",
        str(two_units.path),
        "--spec",
        "-",
        cwd=two_units.path,
        stdin=PLANNED_WITH_MANIFEST_SPEC,
    )

    assert result.returncode == 1
    document = as_json(result.stdout)
    assert document["verdict"] == "warn"
    assert all(row["id"] != "newpkg" for row in rows_of(document))
    assert "newpkg" in [item["id"] for item in unchanged_of(document)]
    assert all(question["code"] != "no-baseline" for question in questions_of(document))
    inferences = _inferences_of(document)
    assert len(inferences) == 1
    assert (inferences[0]["unit"], inferences[0]["baseline"], inferences[0]["source"]) == (
        "newpkg",
        introduced,
        "version-commit",
    )
    evidence = inferences[0]["evidence"]
    assert isinstance(evidence, str) and evidence.strip() != ""
    assert snapshot(two_units) == before


# ── I11 종료 코드 0~4 ──


def test_i11_exit_0_when_nothing_changed_since_tags(clean_repo: GitRepo) -> None:
    """I11: 태그 뒤 변경이 없는 `two-units` → 0."""
    result = run_cli("plan", "--repo", str(clean_repo.path), cwd=clean_repo.path)
    assert result.returncode == 0


def test_i11_exit_1_on_the_first_step_of_i1(two_units: GitRepo) -> None:
    """I11: I1의 첫 단계 → 1."""
    result = run_cli("plan", "--repo", str(two_units.path), cwd=two_units.path)
    assert result.returncode == 1


def test_i11_exit_2_for_missing_levels_file_and_duplicate_id(
    two_units: GitRepo, workdir: Path
) -> None:
    """I11: `plan --levels 없는파일` → 2. `duplicate-id` 명세 → 2."""
    missing = str(workdir / "does-not-exist.json")
    bad_levels = run_cli(
        "plan", "--repo", str(two_units.path), "--levels", missing, cwd=two_units.path
    )
    duplicate = run_cli(
        "plan",
        "--repo",
        str(two_units.path),
        "--spec",
        "-",
        cwd=two_units.path,
        stdin=DUPLICATE_ID_SPEC,
    )
    assert bad_levels.returncode == 2
    assert duplicate.returncode == 2


def test_i11_exit_3_without_git(two_units: GitRepo, workdir: Path) -> None:
    """I11: `.git` 없이 복사한 픽스처 → 3(`git-unavailable`)."""
    copy = copy_without_git(two_units, workdir)
    result = run_cli("plan", "--repo", str(copy), cwd=workdir)
    assert result.returncode == 3
    assert "git-unavailable" in codes_of(questions_of(as_json(result.stdout)))


def test_i11_exit_3_for_unreadable_manifest(two_units: GitRepo) -> None:
    """I11: shared plugin.json을 깨진 JSON으로 → 3(`manifest-unreadable`)."""
    two_units.write("shared/.claude-plugin/plugin.json", '{"name": "shared", "version": ')
    two_units.commit("c4")
    result = run_cli("plan", "--repo", str(two_units.path), cwd=two_units.path)
    assert result.returncode == 3
    assert "manifest-unreadable" in codes_of(questions_of(as_json(result.stdout)))


def test_i11_exit_4_on_mutual_dependency(two_units: GitRepo) -> None:
    """I11: I4(상호 의존 명세) → 4."""
    result = run_cli(
        "plan",
        "--repo",
        str(two_units.path),
        "--spec",
        "-",
        cwd=two_units.path,
        stdin=MUTUAL_SPEC,
    )
    assert result.returncode == 4


# ── I12 명세 없음 ──


def test_i12_plan_without_spec_infers_units_and_warns(no_spec_repo: GitRepo) -> None:
    """I12: `release-flow.toml`을 지운 `two-units` → `mode=="existing"`,
    `spec_source=="inferred"`, `no-spec` 질문이 있음."""
    document = plan_of(no_spec_repo)
    assert document["mode"] == "existing"
    assert document["spec_source"] == "inferred"
    assert "no-spec" in codes_of(questions_of(document))


# ── I13 신규 모드 ──


def test_i13_empty_directory_enters_new_mode(workdir: Path) -> None:
    """I13: 빈 디렉터리에서 `plan --repo` → 종료 3, `mode=="new"`, `new-mode` 질문."""
    empty = _empty_dir(workdir)
    result = run_cli("plan", "--repo", str(empty), cwd=empty)
    assert result.returncode == 3
    document = as_json(result.stdout)
    assert document["mode"] == "new"
    assert "new-mode" in codes_of(questions_of(document))


def test_i13_template_passes_validate_through_stdin(workdir: Path) -> None:
    """I13: `templates/release-flow.toml` 내용을 stdin으로 `validate --spec -` → 종료 0."""
    template = TEMPLATE.read_text(encoding="utf-8")
    result = run_cli("validate", "--spec", "-", cwd=workdir, stdin=template)
    assert result.returncode == 0, result.stderr


def test_i13_two_planned_units_make_new_rows_and_a_structure_section(
    workdir: Path,
) -> None:
    """I13: 단위 두 개(planned, 의존 범위 `default_range` 값)를 stdin으로 `plan --spec -` →
    모든 행 `신규`, `→ 0.1.0`. 렌더하면 `## 구조안`과 단위 표가 `## 작업 분해`보다
    앞에 있습니다."""
    empty = _empty_dir(workdir)
    planned = run_cli(
        "plan", "--repo", str(empty), "--spec", "-", cwd=empty, stdin=NEW_PROJECT_SPEC
    )
    rows = rows_of(as_json(planned.stdout))
    kinds = [(row["id"], row["kind"], row["from"], row["to"]) for row in rows]
    assert kinds == [("alpha", "신규", None, "0.1.0"), ("beta", "신규", None, "0.1.0")]

    rendered = run_cli("render", "--plan", "-", cwd=workdir, stdin=planned.stdout)
    assert rendered.returncode == 0, rendered.stderr
    lines = rendered.stdout.splitlines()
    assert _STRUCTURE_SECTION in lines
    assert _STRUCTURE_HEADER in lines
    assert lines.index(_STRUCTURE_SECTION) < lines.index(_TASK_SECTION)
    assert lines.index(_STRUCTURE_HEADER) < lines.index(_TASK_SECTION)
    assert sum(1 for line in lines if "| → 0.1.0 |" in line) == len(rows)


# ── I14 scan 왕복 ──


def test_i14_scan_output_round_trips_through_validate(no_spec_repo: GitRepo, workdir: Path) -> None:
    """I14: 명세 없는 `two-units`에서 `scan`의 stdout을 `validate --spec -`에 넣으면 종료 0.
    scan 출력에 `current` 문자열이 없습니다."""
    scanned = run_cli("scan", "--repo", str(no_spec_repo.path), cwd=no_spec_repo.path)
    assert scanned.stdout != ""
    assert "current" not in scanned.stdout

    validated = run_cli("validate", "--spec", "-", cwd=workdir, stdin=scanned.stdout)
    assert validated.returncode == 0, validated.stderr


# ── I15 uv 실행 ──


def test_uv_script_smoke() -> None:
    """I15: `uv run --script release-flow/skills/release-flow/scripts/release_flow.py --help`
    → 종료 0."""
    relative = SCRIPT.relative_to(REPO_ROOT).as_posix()
    result = subprocess.run(
        ["uv", "run", "--script", relative, "--help"],
        cwd=REPO_ROOT,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=_UV_TIMEOUT_SECONDS,
    )
    assert result.returncode == 0, result.stderr
