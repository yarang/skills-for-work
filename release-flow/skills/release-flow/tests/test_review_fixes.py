"""리뷰 지적 결함의 재현(회귀) 테스트 (⑧ 리뷰 지적 수정, bugfix).

수정 전 코드에서 아래 여덟 결함 때문에 실패(RED)해야 합니다. 기대 동작은 설계서
C5·C7·C8·C13·C15, 계약 보완 A1~A10, 리뷰의 증상 설명에서 가져왔습니다. CLI 증상은
모두 `[sys.executable, scripts/release_flow.py, ...]`를 subprocess로 돌려 재현하고,
각 결함의 대조(수정 뒤에도 그대로여야 하는 동작)는 같은 절에 함께 있습니다.

1. 신규 모드(단위가 모두 planned)의 순환: `plan`이 `CycleFoundError` 트레이스백으로 3
   → 종료 4, rows [], provider-first block, mode "new" (C13 규칙 4).
2. 커밋이 없는 저장소(`git init`만): `plan`이 `git rev-parse HEAD 실패`로 3
   → 트레이스백 없이 plan.json.
3. PEP 440 세 자리 release로 읽을 수 없는 매니페스트 버전: levels를 주면
   `VersionFormatError`로 3 → manifest-unreadable 질문과 current None (C8).
4. `--repo`가 저장소의 하위 디렉터리: changed_files가 git 루트 기준(`sub/u/f`)으로 나옴.
5. UTF-8이 아닌 입력 파일: `UnicodeDecodeError`로 3 → 2, stdout 비움 (C15).
6. 중첩 서식 지정·변환 지정자가 든 템플릿: `validate_spec`이 invalid-template을
   내지 않음 (C5).
7. git 호출 공통 옵션에 `-c core.fsmonitor=false`가 없음 (C7).
8. 보조 매니페스트 파싱 실패를 `merge_scan`이 조용히 삼킴 (C8, A1).

임시 저장소는 tests/gitrepo.py 도우미로 만듭니다. 이 파일이 `gitrepo`나
tests/test_cli.py를 import하지 않는 이유는 tests/test_gitq.py·tests/test_cli.py
머리말과 같습니다(mypy가 `tests/`를 모듈 경로로 찾지 못함). 쓰는 도우미는 작게
다시 썼습니다.
"""

from __future__ import annotations

import json
import logging
import shlex
import subprocess
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Protocol

import pytest
from rf.errors import ReleaseFlowError
from rf.gitq import open_git
from rf.plan import Plan, Row, build_plan, exit_code, load_plan
from rf.report import CheckResult, OpenQuestion, ValidationIssue
from rf.scan import MirrorValue, merge_scan
from rf.spec import Conventions, Project, Spec, Unit, VersionSpec, validate_spec

pytest_plugins = ["gitrepo"]

PROJECT_DIR = Path(__file__).resolve().parent.parent
SCRIPT = PROJECT_DIR / "scripts" / "release_flow.py"
_TIMEOUT_SECONDS = 60
EXIT_CODES: tuple[int, ...] = (0, 1, 3, 4)
PLUGIN_JSON = ".claude-plugin/plugin.json"
CHECK_NAMES = {
    "provider-first",
    "consumer-range",
    "single-source",
    "one-commit-one-unit",
    "changed-same-version",
}


class Repo(Protocol):
    """gitrepo.GitRepo 중 이 파일이 쓰는 멤버만."""

    path: Path

    def write(self, rel: str, content: str) -> Path: ...

    def commit(self, message: str = "commit") -> str: ...

    def tag(self, name: str) -> None: ...


MakeRepo = Callable[..., Repo]
"""`make_repo("name")` → 격리된 빈 저장소. `git init`만 한 상태입니다(커밋 없음)."""


@pytest.fixture(autouse=True)
def _isolated_git(git_env: Mapping[str, str]) -> None:
    """CLI 자식 프로세스가 gitrepo의 격리 환경(HOME, 전역 git 설정 무시)을 상속하게 합니다."""


# ── CLI 호출과 출력 읽기 ──


def _run(*args: str, cwd: Path, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    """`[sys.executable, SCRIPT, *args]`를 cwd에서 돌립니다."""
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=cwd,
        input=stdin,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=_TIMEOUT_SECONDS,
    )


def _symptom(result: subprocess.CompletedProcess[str]) -> str:
    """실패 메시지에 싣는 실제 결과 요약: 종료 코드, stdout 길이, stderr의 예외 줄.

    예외 줄은 "Error"가 든 마지막 줄입니다. git이 트레이스백 뒤에 쓰는 사용법 안내처럼
    예외 다음에 따라오는 줄은 증상이 아니므로 뺍니다. 없으면 마지막 줄입니다.
    """
    lines = result.stderr.strip().splitlines()
    errors = [line for line in lines if "Error" in line]
    tail = (errors or lines or [""])[-1]
    return f"종료 {result.returncode}, stdout {len(result.stdout)}자, stderr: {tail!r}"


def _plan(result: subprocess.CompletedProcess[str]) -> Plan:
    """CLI의 stdout을 plan.json으로 읽습니다. 비어 있거나 형식이 틀리면 실패합니다."""
    assert result.stdout, f"stdout에 plan.json이 없습니다. {_symptom(result)}"
    try:
        return load_plan(result.stdout)
    except ReleaseFlowError as e:
        pytest.fail(f"stdout가 plan.json이 아닙니다: {e}", pytrace=False)


def _json_object(text: str) -> dict[str, object]:
    """stdout의 JSON을 개체로 읽습니다. 읽히지 않으면 그대로 실패합니다."""
    document = json.loads(text)
    assert isinstance(document, dict)
    return document


def _asked(questions: Iterable[OpenQuestion], code: str) -> list[tuple[str, str | None]]:
    """code에 해당하는 질문의 (code, unit)."""
    return [(question.code, question.unit) for question in questions if question.code == code]


def _row(plan: Plan, unit_id: str) -> Row:
    return next(row for row in plan.rows if row.id == unit_id)


# ── 입력 만들기 ──


def _manifest_json(name: str, version: str) -> str:
    """name과 version만 든 매니페스트(plugin.json·package.json 같은 꼴)."""
    return json.dumps({"name": name, "version": version}, indent=2) + "\n"


def _write(tmp_path: Path, name: str, text: str) -> str:
    """tmp_path에 입력 파일을 쓰고 경로를 돌려줍니다."""
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return str(path)


def _unit_toml(
    unit_id: str,
    path: str,
    *,
    file: str = "package.json",
    status: str | None = None,
    baseline: str | None = None,
    depends_on: Sequence[str] = (),
) -> str:
    """`[[units]]` 표 조각. 의존은 범위 없는 implicit 항목입니다."""
    lines = ["\n[[units]]", f'id = "{unit_id}"', f'path = "{path}"']
    if status is not None:
        lines.append(f'status = "{status}"')
    lines.append("  [units.version]")
    lines.append(f'  file = "{file}"')
    if baseline is not None:
        lines.append(f'  baseline = "{baseline}"')
    for provider in depends_on:
        lines.append(f'  [[units.depends_on]]\n  unit = "{provider}"\n  via = "implicit"')
    return "\n".join(lines)


def _spec_toml(*units: str, conventions: Mapping[str, str] | None = None) -> str:
    """project.name이 "repo"인 명세 TOML. conventions는 `[conventions]`의 문자열 필드."""
    text = 'schema = 1\n\n[project]\nname = "repo"\n'
    if conventions:
        text += "\n[conventions]\n"
        text += "".join(f'{key} = "{value}"\n' for key, value in conventions.items())
    return text + "\n".join(units) + "\n"


def _unit(unit_id: str = "u", *, file: str = "package.json") -> Unit:
    return Unit(id=unit_id, path=unit_id, version=VersionSpec(file=file))


def _spec(*units: Unit, conventions: Conventions | None = None) -> Spec:
    return Spec(
        project=Project(name="repo"), units=list(units), conventions=conventions or Conventions()
    )


PLANNED_UNIT = _unit_toml("alpha", "a", status="planned")
EXISTING_UNIT = _unit_toml("shared", "shared", file=PLUGIN_JSON)

# ── 1. 신규 모드의 순환 (C13 규칙 1·4·13) ──

CYCLE_NEW_SPEC = _spec_toml(
    _unit_toml("a", "a", status="planned", depends_on=["b"]),
    _unit_toml("b", "b", status="planned", depends_on=["a"]),
)
_CYCLE_BLOCK = CheckResult(name="provider-first", result="block", target="a, b", detail="a → b → a")


def test_plan_in_new_mode_with_cycle_exits_4_with_block_and_no_rows(tmp_path: Path) -> None:
    """결함 1·C13 규칙 4: 신규 모드(planned a↔b)의 순환은 `provider-first` block → 종료 4,
    rows == [], mode == "new"입니다. `CycleFoundError` 트레이스백으로 3이 되면 안 됩니다.
    같은 명세를 `validate`는 이미 4로 봅니다(C13 run_validate)."""
    empty = tmp_path / "empty"
    empty.mkdir()
    spec = _write(tmp_path, "cycle-new.toml", CYCLE_NEW_SPEC)

    result = _run("plan", "--repo", str(empty), "--spec", spec, cwd=tmp_path)

    assert result.returncode == 4, _symptom(result)
    plan = _plan(result)
    assert (plan.mode, plan.verdict, plan.rows) == ("new", "block", [])
    assert [check for check in plan.checks if check.result == "block"] == [_CYCLE_BLOCK]
    assert {check.name for check in plan.checks} == CHECK_NAMES  # 나머지 검사도 그대로 냅니다.
    assert plan.structure is not None  # mode == "new"이면 구조안이 있습니다(규칙 13).
    validated = _run("validate", "--spec", spec, cwd=tmp_path)
    assert validated.returncode == 4, _symptom(validated)


def test_build_plan_in_new_mode_with_cycle_returns_block_plan(tmp_path: Path) -> None:
    """결함 1·C13 규칙 4: `build_plan`은 신규 모드의 순환도 예외 없이 block 계획으로 돌려줍니다."""
    plan = build_plan(tmp_path, CYCLE_NEW_SPEC, "stdin", None, None)

    assert (plan.mode, plan.verdict, plan.rows) == ("new", "block", [])
    assert exit_code(plan) == 4


# ── 2. 커밋이 없는 저장소 ──


@pytest.mark.parametrize(
    ("spec", "with_manifest", "mode", "rows"),
    [
        pytest.param(None, False, "new", [], id="no-spec"),
        pytest.param("planned", False, "new", [("alpha", "신규")], id="planned-spec"),
        pytest.param("existing", True, "existing", [], id="existing-spec"),
    ],
)
def test_plan_in_repository_without_commits_prints_a_plan_without_traceback(
    make_repo: MakeRepo,
    tmp_path: Path,
    spec: str | None,
    with_manifest: bool,
    mode: str,
    rows: list[tuple[str, str]],
) -> None:
    """결함 2: `git init`만 한 저장소(커밋이 없어 HEAD가 없음)에서 `plan`은 트레이스백 없이
    plan.json을 냅니다. 수정 전에는 `GitError: git rev-parse HEAD 실패`로 3이었습니다.

    C13이 커밋 없는 저장소의 `head` 값을 정하지 않아(빈 값·null·질문 가운데 무엇인지)
    가장 보수적인 것만 봅니다: 트레이스백 없음, 종료 0~4, stdout가 유효한 plan.json.
    모드와 행 종류는 `head`와 무관한 규칙 1·7·10의 결과입니다.
    """
    repo = make_repo()
    args = ["plan", "--repo", str(repo.path)]
    if with_manifest:
        repo.write("shared/.claude-plugin/plugin.json", _manifest_json("shared", "0.2.2"))
    if spec == "planned":
        args += ["--spec", _write(tmp_path, "planned.toml", _spec_toml(PLANNED_UNIT))]
    elif spec == "existing":
        args += ["--spec", _write(tmp_path, "existing.toml", _spec_toml(EXISTING_UNIT))]

    result = _run(*args, cwd=tmp_path)

    assert "Traceback" not in result.stderr, _symptom(result)
    assert result.returncode in EXIT_CODES, _symptom(result)
    plan = _plan(result)
    assert plan.mode == mode
    assert [(row.id, row.kind) for row in plan.rows] == rows


# ── 3. PEP 440으로 쓸 수 없는 매니페스트 버전 (C8, A1) ──

UNUSABLE_VERSIONS = ["0.0.0-development", "1.2.3.4"]
LEVELS_U_PATCH = json.dumps(
    {
        "schema": 1,
        "levels": {"u": {"value": "patch", "basis": "user", "why": "패치 수정"}},
    }
)


def _repo_with_changed_unit(make_repo: MakeRepo, version: str) -> tuple[Repo, str]:
    """u/package.json 버전이 version인 단위에 태그를 달고, 태그 뒤 u/src/f.txt를 더한 저장소."""
    repo = make_repo()
    tag = f"u-v{version}"
    repo.write("u/package.json", _manifest_json("u", version))
    repo.commit("c1")
    repo.tag(tag)
    repo.write("u/src/f.txt", "fixed\n")
    repo.commit("c2")
    return repo, tag


@pytest.mark.parametrize("version", UNUSABLE_VERSIONS)
def test_plan_with_unusable_manifest_version_is_unverified_instead_of_traceback(
    make_repo: MakeRepo, tmp_path: Path, version: str
) -> None:
    """결함 3: 단위에 levels(patch, 사용자)를 주고 `plan`하면 수정 전에는 `VersionFormatError`
    트레이스백으로 3이었습니다. 기대는 트레이스백 없는 정상 plan.json입니다: 그 단위에
    `manifest-unreadable` 질문(unverified → 종료 3 이하)이 있고, current가 없어 행의
    현재 값(`from`)과 제안(`to`)이 비어 있습니다."""
    repo, tag = _repo_with_changed_unit(make_repo, version)
    spec = _write(tmp_path, "spec.toml", _spec_toml(_unit_toml("u", "u", baseline=tag)))
    levels = _write(tmp_path, "levels.json", LEVELS_U_PATCH)

    result = _run(
        "plan", "--repo", str(repo.path), "--spec", spec, "--levels", levels, cwd=tmp_path
    )

    assert "Traceback" not in result.stderr, _symptom(result)
    assert result.returncode in (0, 1, 3), _symptom(result)
    plan = _plan(result)
    assert _asked(plan.open_questions, "manifest-unreadable") == [("manifest-unreadable", "u")]
    row = _row(plan, "u")
    assert (row.from_version, row.to_version) == (None, None)


@pytest.mark.parametrize("version", UNUSABLE_VERSIONS)
def test_merge_scan_treats_unusable_manifest_version_as_unreadable(
    make_repo: MakeRepo, version: str
) -> None:
    """결함 3·C8: 버전 문자열을 PEP 440 세 자리 release로 읽을 수 없으면 정본을 읽지 못한
    것으로 봅니다. 그 단위에 `manifest-unreadable` 질문이 하나 있고 current는 None입니다
    (A1의 "문자열이 아닌 값"과 같은 취급)."""
    repo = make_repo()
    repo.write("u/package.json", _manifest_json("u", version))

    result = merge_scan(_spec(_unit()), repo.path, None)

    assert _asked(result.questions, "manifest-unreadable") == [("manifest-unreadable", "u")]
    assert result.facts["u"].current is None
    assert result.spec.units[0].version.current is None


# ── 4. --repo가 저장소의 하위 디렉터리 ──


def test_plan_with_repo_below_repository_root_reports_only_unit_relative_changed_files(
    make_repo: MakeRepo, tmp_path: Path
) -> None:
    """결함 4: `--repo`가 git 저장소 루트 R의 하위 디렉터리 R/sub이고 단위 경로가 `u`(R/sub/u)일 때,
    태그 뒤 바뀐 R/sub/u/f.txt는 단위 기준 상대 경로 `f.txt`여야 합니다(C10 changed_files
    "단위 기준 상대"). 수정 전에는 git 루트 기준 `sub/u/f.txt`가 그대로 나왔습니다.

    설계서는 하위 디렉터리 `--repo`를 단위 기준으로 바꿔 계산할지, `git-unavailable`로
    확인 못 함 처리할지 정하지 않았습니다. 둘 다 통과하는 단언만 씁니다: 계획에 실리는
    changed_files는 `f.txt`만 허용합니다(`sub/` 접두사 없음). git-unavailable이면 행이
    없어 빈 목록입니다.
    """
    root = make_repo("root")
    root.write("sub/u/package.json", _manifest_json("u", "1.0.0"))
    root.write("other/README.md", "readme\n")
    root.commit("c1")
    root.tag("u-v1.0.0")
    root.write("sub/u/f.txt", "changed\n")
    root.commit("c2")
    spec = _write(tmp_path, "spec.toml", _spec_toml(_unit_toml("u", "u", baseline="u-v1.0.0")))

    result = _run("plan", "--repo", str(root.path / "sub"), "--spec", spec, cwd=tmp_path)

    assert "Traceback" not in result.stderr, _symptom(result)
    changed = [file for row in _plan(result).rows for file in row.changed_files]
    assert set(changed) <= {"f.txt"}, changed


# ── 5. UTF-8이 아닌 입력 파일 (C15) ──

_NON_UTF8 = b"\xff\xfe"


@pytest.mark.parametrize(
    ("command", "flag", "with_spec"),
    [
        pytest.param("validate", "--spec", False, id="validate-spec"),
        pytest.param("plan", "--spec", False, id="plan-spec"),
        pytest.param("plan", "--levels", True, id="plan-levels"),
        pytest.param("render", "--plan", False, id="render-plan"),
    ],
)
def test_non_utf8_input_file_exits_2_with_empty_stdout(
    tmp_path: Path, command: str, flag: str, with_spec: bool
) -> None:
    """결함 5·C15: UTF-8로 읽을 수 없는 입력 파일은 다른 못 쓴 입력과 같이 2이고 stdout은
    비움. 수정 전에는 `UnicodeDecodeError` 트레이스백으로 3이었습니다."""
    bad = tmp_path / "input.bin"
    bad.write_bytes(_NON_UTF8)
    args = [command]
    if command == "plan":
        args += ["--repo", str(tmp_path)]
        if with_spec:  # levels 파일만 문제 삼도록 명세는 정상으로 둡니다.
            args += ["--spec", _write(tmp_path, "planned.toml", _spec_toml(PLANNED_UNIT))]
    args += [flag, str(bad)]

    result = _run(*args, cwd=tmp_path)

    assert (result.returncode, result.stdout) == (2, ""), _symptom(result)
    assert "Traceback" not in result.stderr


# ── 6. 중첩 서식 지정·변환 지정자가 든 템플릿 (C5 invalid-template) ──

REJECTED_TEMPLATES = [
    pytest.param("tag_format", "{id:{version.__class__}}-v{version}", id="nested-format-spec"),
    pytest.param("commit_scope", "{id!r}", id="conversion"),
]
PLAIN_TEMPLATES: Mapping[str, str] = {
    "tag_format": "{id}-v{version}",
    "commit_scope": "{id}",
}


def _template_issues(field: str, template: str) -> list[ValidationIssue]:
    """`[conventions]`의 field를 template로 바꾼 명세가 낸 invalid-template 이슈."""
    spec = _spec(_unit(), conventions=Conventions.model_validate({field: template}))
    return [issue for issue in validate_spec(spec) if issue.code == "invalid-template"]


def _spec_file_with(tmp_path: Path, name: str, unit: str, field: str, template: str) -> str:
    return _write(tmp_path, name, _spec_toml(unit, conventions={field: template}))


@pytest.mark.parametrize(("field", "template"), REJECTED_TEMPLATES)
def test_validate_spec_rejects_nested_format_spec_and_conversion_as_invalid_template(
    field: str, template: str
) -> None:
    """결함 6·C5: tag_format의 중첩 서식 지정(`{id:{version.__class__}}`)과 commit_scope의
    변환 지정자(`{id!r}`)는 `{id}`·`{version}` 밖의 자리 표시자를 쓰는 템플릿이므로
    `validate_spec`이 invalid-template(error)을 내야 합니다. 수정 전에는 통과시켰습니다."""
    issues = _template_issues(field, template)

    assert [(issue.code, issue.severity) for issue in issues] == [("invalid-template", "error")]


def test_validate_spec_keeps_accepting_plain_templates() -> None:
    """결함 6의 대조: `{id}`·`{version}`만 쓴 정상 템플릿은 invalid-template이 아닙니다."""
    assert _template_issues("tag_format", "{id}-v{version}") == []
    assert _template_issues("commit_scope", "{id}") == []


@pytest.mark.parametrize(("field", "template"), REJECTED_TEMPLATES)
def test_validate_exits_2_for_nested_format_spec_or_conversion(
    tmp_path: Path, field: str, template: str
) -> None:
    """결함 6·C15: 템플릿 검증 오류는 error이므로 `validate`는 2입니다."""
    spec = _spec_file_with(tmp_path, "spec.toml", _unit_toml("a", "a"), field, template)

    result = _run("validate", "--spec", spec, cwd=tmp_path)

    assert result.returncode == 2, _symptom(result)
    errors = _json_object(result.stdout)["errors"]
    assert isinstance(errors, list)
    assert [issue["code"] for issue in errors] == ["invalid-template"]


def test_validate_keeps_exiting_0_for_plain_templates(tmp_path: Path) -> None:
    """결함 6의 대조: 정상 템플릿(`{id}-v{version}`, `{id}`)은 계속 0입니다."""
    unit = _unit_toml("a", "a")
    spec = _write(tmp_path, "plain.toml", _spec_toml(unit, conventions=PLAIN_TEMPLATES))

    result = _run("validate", "--spec", spec, cwd=tmp_path)

    assert result.returncode == 0, _symptom(result)
    assert _json_object(result.stdout) == {"errors": [], "warnings": []}


@pytest.mark.parametrize(("field", "template"), REJECTED_TEMPLATES)
def test_plan_rejects_nested_format_spec_or_conversion_with_exit_2(
    tmp_path: Path, field: str, template: str
) -> None:
    """결함 6·C13 규칙 2·C15: 검증이 거절하는 명세는 `plan`도 SpecError → 2이고 stdout은
    비움. 수정 전에는 중첩 서식 지정이 `tag_format.format`의 ValueError로 3이었습니다."""
    empty = tmp_path / "empty"
    empty.mkdir()
    unit = _unit_toml("a", "a", status="planned")
    spec = _spec_file_with(tmp_path, "planned.toml", unit, field, template)

    result = _run("plan", "--repo", str(empty), "--spec", spec, cwd=tmp_path)

    assert (result.returncode, result.stdout) == (2, ""), _symptom(result)
    assert "Traceback" not in result.stderr


# ── 7. git 호출의 공통 옵션 (C7) ──


def _recording_git(tmp_path: Path) -> tuple[str, Path]:
    """받은 인자를 한 줄에 하나씩 기록 파일에 덧붙이고 호출마다 빈 줄로 끝내는 가짜 git."""
    log = tmp_path / "git-args.log"
    script = tmp_path / "git"
    script.write_text(
        "#!/bin/sh\n{ printf '%s\\n' \"$@\"; printf '\\n'; } >> " + shlex.quote(str(log)) + "\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return str(script), log


def _recorded_calls(log: Path) -> list[list[str]]:
    """기록 파일의 호출별 인자 목록."""
    return [line.split("\n") for line in log.read_text(encoding="utf-8").split("\n\n") if line]


def _has_setting(call: Sequence[str], setting: str) -> bool:
    """인자 목록에 짝 `-c <setting>`이 있는지."""
    return any(call[index : index + 2] == ["-c", setting] for index in range(len(call) - 1))


def _command(call: Sequence[str]) -> list[str]:
    """앞의 `-C <dir>`·`-c <key=value>` 짝을 뗀 나머지 인자."""
    index = 0
    while index + 1 < len(call) and call[index] in {"-C", "-c"}:
        index += 2
    return list(call[index:])


def test_every_git_call_disables_fsmonitor(tmp_path: Path) -> None:
    """결함 7: `SubprocessGit`이 git을 부르는 모든 호출에 `-c core.fsmonitor=false`가
    들어갑니다. 사용자 저장소의 core.fsmonitor 설정(훅 경로)이 실행되지 않게 합니다.
    C7의 `-C <repo>`와 `-c core.quotepath=off`도 그대로 있습니다. 가짜 `executable`이
    받은 인자를 기록하므로 실제 git을 부르지 않습니다."""
    executable, log = _recording_git(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    git = open_git(repo, executable=executable)
    git.head()
    git.tags()
    git.rev_exists("v1")
    git.changed_files("v1", "a")
    git.show("v1", "a/one.txt")
    calls = _recorded_calls(log)
    commands = [_command(call) for call in calls]

    # 검사가 헛돌지 않게: C7의 명령 다섯 가지가 모두 기록되었는지 봅니다.
    heads = {tuple(command[:2]) for command in commands}
    expected = {
        ("rev-parse", "HEAD"),
        ("tag", "--list"),
        ("rev-parse", "--verify"),
        ("diff", "--name-only"),
        ("show", "v1:a/one.txt"),
    }
    assert expected <= heads, calls
    without = [
        " ".join(command)
        for call, command in zip(calls, commands, strict=True)
        if not _has_setting(call, "core.fsmonitor=false")
    ]
    assert without == [], f"-c core.fsmonitor=false가 없는 git 호출: {without}"
    assert all(_has_setting(call, "core.quotepath=off") for call in calls)
    assert all(call[:2] == ["-C", str(repo)] for call in calls)


# ── 8. 보조 매니페스트 파싱 실패 가시화 (C8, A1) ──

BROKEN_PLUGIN_JSON = '{"name": "u", "version": '
AUXILIARY_FILES: Mapping[str, str] = {  # 단위 u 기준 상대 경로 → 내용
    "package.json": _manifest_json("u", "1.0.0"),
    PLUGIN_JSON: BROKEN_PLUGIN_JSON,  # 깨진 JSON
}


def _repo_with_broken_auxiliary_manifest(make_repo: MakeRepo) -> Repo:
    """같은 단위에 정본 package.json 1.0.0과 깨진 .claude-plugin/plugin.json이 있는 저장소."""
    repo = make_repo()
    for rel, content in AUXILIARY_FILES.items():
        repo.write(f"u/{rel}", content)
    return repo


def _messages(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records]


def _warned(caplog: pytest.LogCaptureFixture) -> bool:
    """깨진 보조 매니페스트 파일을 언급하는 WARNING 이상의 로그가 남았는지."""
    return any(
        record.levelno >= logging.WARNING and PLUGIN_JSON in record.getMessage()
        for record in caplog.records
    )


def test_merge_scan_does_not_swallow_a_broken_auxiliary_manifest(
    make_repo: MakeRepo, caplog: pytest.LogCaptureFixture
) -> None:
    """결함 8: 정본(version.file)은 정상이고 보조 매니페스트가 깨졌으면 `merge_scan`은
    그 사실을 조용히 삼키지 않습니다. 설계서가 방법을 정하지 않아 둘 중 하나를 봅니다:
    그 단위의 `manifest-unreadable` 질문 하나, 또는 깨진 파일을 언급하는 WARNING 로그.
    수정 전에는 질문도 로그도 없었습니다."""
    repo = _repo_with_broken_auxiliary_manifest(make_repo)
    spec = _spec(_unit())  # 정본은 package.json

    with caplog.at_level(logging.WARNING):
        result = merge_scan(spec, repo.path, None)

    asked = _asked(result.questions, "manifest-unreadable")
    assert asked == [("manifest-unreadable", "u")] or _warned(caplog), (
        f"질문도 WARNING 로그도 없습니다. 질문 {asked}, 로그 {_messages(caplog)}"
    )
    assert result.facts["u"].current == "1.0.0"  # 정본은 그대로 읽습니다.


def test_merge_scan_broken_primary_manifest_is_still_one_unreadable_question(
    make_repo: MakeRepo,
) -> None:
    """결함 8의 대조: 정본(version.file)이 깨진 경우의 기존 동작(C8)은 바뀌지 않습니다.
    그 단위에 manifest-unreadable 질문 하나, current None, 읽힌 보조 매니페스트는 미러입니다."""
    repo = _repo_with_broken_auxiliary_manifest(make_repo)
    spec = _spec(_unit(file=PLUGIN_JSON))  # 정본이 깨진 plugin.json

    result = merge_scan(spec, repo.path, None)

    assert _asked(result.questions, "manifest-unreadable") == [("manifest-unreadable", "u")]
    assert result.facts["u"].current is None
    assert result.facts["u"].mirror_values == (MirrorValue("package.json", "version", "1.0.0"),)


def test_plan_tells_the_user_about_a_broken_auxiliary_manifest(
    make_repo: MakeRepo, tmp_path: Path
) -> None:
    """결함 8(CLI): 같은 저장소에서 `plan`은 질문 또는 기본 WARNING 수준의 stderr 로그
    중 하나로 그 사실을 보입니다. 수정 전에는 어느 쪽도 없었습니다."""
    repo = _repo_with_broken_auxiliary_manifest(make_repo)
    repo.commit("c1")
    spec = _write(tmp_path, "spec.toml", _spec_toml(_unit_toml("u", "u")))

    result = _run("plan", "--repo", str(repo.path), "--spec", spec, cwd=tmp_path)

    asked = _asked(_plan(result).open_questions, "manifest-unreadable")
    swallowed = f"질문도 stderr 경고도 없습니다. 질문 {asked}, stderr {result.stderr!r}"
    assert asked == [("manifest-unreadable", "u")] or PLUGIN_JSON in result.stderr, swallowed
