"""release_flow.py CLI 인수 테스트 (설계서 C1, C15, 인수 조건 행 5의 CLI·PEP 723 항목).

CLI는 모두 `[sys.executable, SCRIPT, ...]`를 subprocess로 돌립니다(테스트 환경에
의존성이 설치되어 있습니다). 임시 git 저장소는 tests/gitrepo.py 도우미가 만들고,
이 파일은 `gitrepo`를 import하지 않고 `pytest_plugins`로만 등록합니다(이유는
tests/test_gitq.py 머리말). CLI 자식 프로세스는 도우미가 격리한 환경을 상속받습니다.

기대값은 계약(C15 표, C13 판정·종료 코드, C12, 행 5 인수 조건)에서 손으로 도출한
리터럴입니다. 계약이 정하지 않은 값(질문·이슈의 message, spec_source의 문자열)은
단언하지 않습니다. rf 모듈은 render의 기대값을 세우는 한 곳에만 씁니다. C15 표의
`render(load_plan(...))`이 CLI가 그대로 stdout에 써야 할 문자열이기 때문입니다
(render·load_plan은 각자의 인수 테스트로 고정되어 있습니다).

통합 인수 조건(I1~I15)은 이 파일의 범위가 아닙니다. 그중 행 5의 종료 코드 검증과
겹치는 꼴(two-units 저장소)만 빌려 씁니다.
"""

from __future__ import annotations

import ast
import json
import re
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Protocol

import pytest
from rf.plan import load_plan
from rf.render import render

pytest_plugins = ["gitrepo"]

PROJECT_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PROJECT_DIR / "scripts"
SCRIPT = SCRIPTS_DIR / "release_flow.py"
PYPROJECT = PROJECT_DIR / "pyproject.toml"
FIXTURES = Path(__file__).parent / "fixtures"
PLAN_FIXTURE = FIXTURES / "plan-existing-warn.json"
MISSING = "does-not-exist"
_TIMEOUT_SECONDS = 60
_MAX_FILE_LINES = 800
_MAX_FUNCTION_LINES = 50
_HEAD_SHA = re.compile(r"[0-9a-f]{40}")

# ── 명세·levels 입력 (계약 C5 형식) ──

_CONTRACT = '  [units.contract]\n  public = ["skills/*/SKILL.md"]'


def _unit(unit_id: str, path: str, *extra: str) -> str:
    """`[[units]]` 표 조각. extra는 단위 표 안에 이어 붙이는 줄(계약·의존)."""
    lines = [
        "[[units]]",
        f'id = "{unit_id}"',
        f'path = "{path}"',
        "  [units.version]",
        '  file = ".claude-plugin/plugin.json"',
        *extra,
    ]
    return "\n".join(lines) + "\n"


def _depends_on(unit_id: str) -> str:
    return f'  [[units.depends_on]]\n  unit = "{unit_id}"\n  via = "implicit"'


def _spec(*units: str) -> str:
    """project만 든 명세 머리에 단위 조각을 이어 붙입니다."""
    return 'schema = 1\n\n[project]\nname = "skills-for-work"\n\n' + "\n".join(units)


VALID_SPEC = _spec(_unit("shared", "shared"), _unit("work-standards", "developer"))
DUPLICATE_ID_SPEC = _spec(_unit("shared", "shared"), _unit("shared", "developer"))
CYCLE_SPEC = _spec(
    _unit("shared", "shared", _depends_on("work-standards")),
    _unit("work-standards", "developer", _depends_on("shared")),
)
SPEC_WITH_CONTRACT = _spec(
    _unit("shared", "shared", _CONTRACT), _unit("work-standards", "developer")
)
UNDECIDED_SPEC = _spec(
    """[[units]]
id = "newpkg"
path = "newpkg"
status = "planned"
  [units.version]

"""
)
NEW_MODE_SPEC = (
    'schema = 1\n\n[project]\nname = "new-project"\n\n'
    + '[[units]]\nid = "alpha"\npath = "a"\nstatus = "planned"\n'
    '  [units.version]\n  file = "package.json"\n'
)
LEVELS_SHARED_MINOR = (
    '{"schema": 1, "levels": {"shared": '
    '{"value": "minor", "basis": "estimate", "why": "SKILL.md 공개 절차 추가"}}}'
)
BROKEN_LEVELS = '{"schema": 1, "levels": {'
STRAY_LEVELS = (
    '{"schema": 1, "levels": {"nobody": {"value": "minor", "basis": "estimate", "why": "x"}}}'
)
BROKEN_PLAN = '{"schema": 1,'
WRONG_SCHEMA_PLAN = '{"schema": 2}'


class Repo(Protocol):
    """gitrepo.GitRepo 중 이 파일이 쓰는 멤버만."""

    path: Path

    def write(self, rel: str, content: str) -> Path: ...

    def delete(self, rel: str) -> None: ...

    def commit(self, message: str = "commit") -> str: ...

    def tag(self, name: str) -> None: ...

    def status_porcelain(self) -> str: ...


MakeRepo = Callable[..., Repo]
"""`make_repo("name")` → 격리된 빈 저장소."""


@pytest.fixture(autouse=True)
def _isolated_git(git_env: Mapping[str, str]) -> None:
    """모든 CLI 자식 프로세스가 gitrepo와 같은 격리 환경(HOME, 전역 git 설정 무시)을
    상속하게 합니다. gitrepo가 현재 프로세스의 환경을 바꾸는 방식이기 때문에
    fixture만 요청해도 subprocess에 넘어갑니다."""


@pytest.fixture
def clean_repo(make_repo: MakeRepo) -> Repo:
    """태그 뒤 변경이 없는 두 단위 저장소: shared 0.2.2, work-standards(developer) 0.6.0."""
    repo = make_repo("clean")
    repo.write("shared/.claude-plugin/plugin.json", _plugin_json("shared", "0.2.2"))
    repo.write("developer/.claude-plugin/plugin.json", _plugin_json("work-standards", "0.6.0"))
    repo.commit("c1")
    repo.tag("shared-v0.2.2")
    repo.tag("work-standards-v0.6.0")
    return repo


@pytest.fixture
def changed_repo(clean_repo: Repo) -> Repo:
    """clean_repo에 태그 뒤 shared의 SKILL.md 하나를 더한 커밋."""
    clean_repo.write("shared/skills/x/SKILL.md", "---\nname: x\n---\nbody\n")
    clean_repo.commit("c2")
    return clean_repo


@pytest.fixture
def authored_repo(changed_repo: Repo) -> Repo:
    """changed_repo에 release-flow.toml(shared 계약 있음)과 levels.json을 둔 저장소."""
    changed_repo.write("release-flow.toml", SPEC_WITH_CONTRACT)
    changed_repo.write("levels.json", LEVELS_SHARED_MINOR)
    changed_repo.commit("c3")
    return changed_repo


@pytest.fixture
def readonly_repo(authored_repo: Repo) -> Repo:
    """authored_repo에 render 입력(plan.json)과 깨진 입력 파일을 더해 모두 커밋한 저장소."""
    authored_repo.write("plan.json", PLAN_FIXTURE.read_text(encoding="utf-8"))
    authored_repo.write("broken.json", BROKEN_PLAN)
    (authored_repo.path / "empty").mkdir()
    authored_repo.commit("c4")
    return authored_repo


# ── CLI 호출 ──


def _plugin_json(name: str, version: str) -> str:
    return json.dumps({"name": name, "version": version}, indent=2) + "\n"


def _run_python(
    flags: Sequence[str], *args: str, cwd: Path, stdin: str | None = None
) -> subprocess.CompletedProcess[str]:
    """`[sys.executable, *flags, SCRIPT, *args]`를 cwd에서 돌립니다. stdin은 글자로 넘깁니다."""
    return subprocess.run(
        [sys.executable, *flags, str(SCRIPT), *args],
        cwd=cwd,
        input=stdin,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=_TIMEOUT_SECONDS,
    )


def _run(*args: str, cwd: Path, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    """`[sys.executable, SCRIPT, *args]`를 cwd에서 돌립니다."""
    return _run_python((), *args, cwd=cwd, stdin=stdin)


_INJECTED_FAILURE = "release_flow 테스트가 주입한 실패"


def _run_with_plan_failure(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    """`rf.plan.build_plan`이 RuntimeError를 내게 한 뒤 스크립트를 `__main__`으로 실행합니다.

    subprocess 안에서만 일어나므로 CLI의 저장소·명세 준비는 그대로 두고 계획 계산
    하나만 깨뜨립니다. `main()`의 시그니처나 내부 함수 이름에는 맞추지 않습니다.
    """
    code = "\n".join(
        [
            "import runpy, sys",
            f"sys.path.insert(0, {str(SCRIPTS_DIR)!r})",
            "import rf.plan",
            "def fail(*args, **kwargs):",
            f"    raise RuntimeError({_INJECTED_FAILURE!r})",
            "rf.plan.build_plan = fail",
            f"sys.argv = [{str(SCRIPT)!r}, *sys.argv[1:]]",
            f"runpy.run_path({str(SCRIPT)!r}, run_name='__main__')",
        ]
    )
    return subprocess.run(
        [sys.executable, "-c", code, *args],
        cwd=cwd,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=_TIMEOUT_SECONDS,
    )


def _spec_file(tmp_path: Path, text: str) -> str:
    """명세를 tmp_path의 파일로 써서 경로를 돌려줍니다."""
    spec = tmp_path / "release-flow.toml"
    spec.write_text(text, encoding="utf-8")
    return str(spec)


def _validate(tmp_path: Path, spec_text: str) -> subprocess.CompletedProcess[str]:
    return _run("validate", "--spec", _spec_file(tmp_path, spec_text), cwd=tmp_path)


# ── 출력 읽기 ──


def _json_object(text: str) -> dict[str, object]:
    """stdout의 JSON을 개체로 읽습니다. 읽히지 않으면 그대로 실패합니다."""
    document = json.loads(text)
    assert isinstance(document, dict)
    return document


def _tables(document: Mapping[str, object], key: str) -> list[dict[str, object]]:
    """개체의 목록 칸(rows, checks, open_questions, errors, warnings)을 표 목록으로."""
    value = document[key]
    assert isinstance(value, list)
    assert all(isinstance(item, dict) for item in value)
    return value


def _codes(document: Mapping[str, object], key: str) -> list[object]:
    """목록 칸의 code 값들(열린 질문, 검증 이슈)."""
    return [item["code"] for item in _tables(document, key)]


def _object(value: object) -> dict[str, object]:
    assert isinstance(value, dict)
    return value


# ── 진입점 파일: PEP 723 헤더와 구조 (C1, 행 5) ──


def _script_lines() -> list[str]:
    return SCRIPT.read_text(encoding="utf-8").splitlines()


def _script_block() -> dict[str, object]:
    """스크립트 머리의 PEP 723 블록(`# /// script` ... `# ///`)을 tomllib로 읽은 표."""
    lines = _script_lines()
    start = lines.index("# /// script")
    end = lines.index("# ///", start + 1)
    document = tomllib.loads("\n".join(line[2:] for line in lines[start + 1 : end]))
    assert isinstance(document, dict)
    return document


def _pyproject_project() -> dict[str, object]:
    """pyproject.toml의 [project] 표."""
    document = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    project = document["project"]
    assert isinstance(project, dict)
    return project


def test_script_starts_with_uv_run_script_shebang() -> None:
    """C1: 맨 앞은 `#!/usr/bin/env -S uv run --script`입니다."""
    assert _script_lines()[0] == "#!/usr/bin/env -S uv run --script"


def test_pep723_dependencies_equal_pyproject_project_dependencies() -> None:
    """행 5·C0: PEP 723 블록의 dependencies를 tomllib로 읽은 목록이 pyproject.toml
    [project].dependencies와 문자열 그대로 같습니다."""
    assert _script_block()["dependencies"] == _pyproject_project()["dependencies"]


def test_pep723_requires_python_equals_pyproject_project_requires_python() -> None:
    """행 5·C0: PEP 723 블록의 requires-python이 pyproject.toml [project]와 같습니다."""
    assert _script_block()["requires-python"] == _pyproject_project()["requires-python"]


def test_script_lock_file_exists() -> None:
    """행 5: scripts/release_flow.py.lock이 있습니다 (`uv lock --script`가 만듭니다)."""
    assert (SCRIPTS_DIR / "release_flow.py.lock").is_file()


def test_script_is_at_most_800_lines() -> None:
    """행 5: 파일은 800줄 이하입니다."""
    assert len(_script_lines()) <= _MAX_FILE_LINES


def test_every_function_in_script_is_at_most_50_lines() -> None:
    """행 5: 함수는 50줄 이하입니다."""
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    functions = [
        node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    too_long = [
        function.name
        for function in functions
        if (function.end_lineno or function.lineno) - function.lineno + 1 > _MAX_FUNCTION_LINES
    ]
    assert too_long == []


def _is_sys_stdout(node: ast.AST) -> bool:
    """`sys.stdout` 또는 `from sys import stdout`으로 받은 이름인지."""
    if isinstance(node, ast.Name):
        return node.id == "stdout"
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "stdout"
        and isinstance(node.value, ast.Name)
        and node.value.id == "sys"
    )


def _writes_stdout(call: ast.Call) -> bool:
    """stdout에 쓰는 호출: `print(...)` 또는 stdout을 받은 객체의 `write`·`writelines`."""
    if isinstance(call.func, ast.Name) and call.func.id == "print":
        return True
    return (
        isinstance(call.func, ast.Attribute)
        and call.func.attr in {"write", "writelines"}
        and any(_is_sys_stdout(node) for node in ast.walk(call.func.value))
    )


def _stdout_writers(tree: ast.AST) -> set[str]:
    """stdout에 쓰는 호출이 든 가장 안쪽 함수의 이름. 함수 밖(모듈 최상위)이면 빈 문자열."""
    writers: set[str] = set()

    def visit(node: ast.AST, owner: str) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            owner = node.name
        if isinstance(node, ast.Call) and _writes_stdout(node):
            writers.add(owner)
        for child in ast.iter_child_nodes(node):
            visit(child, owner)

    visit(tree, "")
    return writers


def test_stdout_is_written_in_exactly_one_function() -> None:
    """행 5: stdout 쓰기는 release_flow.py의 출력 함수 한 곳에서만 합니다. 모듈
    최상위에 있거나 둘 이상의 함수에 나뉘면 안 됩니다(디버그 print도 여기 걸립니다)."""
    writers = _stdout_writers(ast.parse(SCRIPT.read_text(encoding="utf-8")))
    assert len(writers) == 1, writers
    assert "" not in writers


# ── 사용법 오류는 2 (행 5, C15) ──


@pytest.mark.parametrize(
    "args",
    [
        pytest.param(("frobnicate",), id="unknown-subcommand"),
        pytest.param((), id="no-subcommand"),
        pytest.param(("scan", "--bogus"), id="unknown-option"),
        pytest.param(("plan", "--repo"), id="option-without-value"),
        pytest.param(("render",), id="missing-required-option"),
    ],
)
def test_unknown_subcommand_and_argparse_errors_exit_2(
    args: tuple[str, ...], tmp_path: Path
) -> None:
    """행 5·C15: 알 수 없는 서브커맨드 → 2. argparse 오류도 2입니다."""
    assert _run(*args, cwd=tmp_path).returncode == 2


@pytest.mark.parametrize(
    "args",
    [
        pytest.param(("scan", "--repo", MISSING), id="scan-repo"),
        pytest.param(("plan", "--repo", MISSING), id="plan-repo"),
        pytest.param(("plan", "--spec", MISSING), id="plan-spec"),
        pytest.param(("plan", "--levels", MISSING), id="plan-levels"),
        pytest.param(("validate", "--spec", MISSING), id="validate-spec"),
        pytest.param(("render", "--plan", MISSING), id="render-plan"),
    ],
)
def test_missing_file_or_directory_exits_2(args: tuple[str, ...], tmp_path: Path) -> None:
    """행 5·C15: `--spec 없는파일` → 2. 없는 디렉터리·파일은 모두 2입니다."""
    result = _run(*args, cwd=tmp_path)
    assert result.returncode == 2


# ── scan (C15): 0 질문 없음 / 1 warn 질문 / 3 단위 없음 ──


def test_scan_exits_0_and_prints_inferred_spec_as_toml(clean_repo: Repo, tmp_path: Path) -> None:
    """C15: scan은 `to_toml(infer_spec)`을 stdout에 쓰고, 질문이 없으면 0입니다."""
    result = _run("scan", "--repo", str(clean_repo.path), cwd=tmp_path)
    assert result.returncode == 0
    assert result.stdout.startswith("schema = 1")
    units = tomllib.loads(result.stdout)["units"]
    assert isinstance(units, list)
    assert {(unit["id"], unit["path"]) for unit in units} == {
        ("shared", "shared"),
        ("work-standards", "developer"),
    }


def test_scan_exits_1_when_a_manifest_has_no_version_key(clean_repo: Repo, tmp_path: Path) -> None:
    """C15: warn 질문(version-key-missing)이 하나라도 있으면 1. stdout은 여전히 명세입니다."""
    clean_repo.write("c/pyproject.toml", '[project]\nname = "c"\ndynamic = ["version"]\n')
    result = _run("scan", "--repo", str(clean_repo.path), cwd=tmp_path)
    assert result.returncode == 1
    assert result.stdout.startswith("schema = 1")
    units = tomllib.loads(result.stdout)["units"]
    assert isinstance(units, list)
    assert {unit["path"] for unit in units} == {"shared", "developer"}


def test_scan_exits_3_and_prints_nothing_when_no_unit_is_found(tmp_path: Path) -> None:
    """C15: 단위가 없으면 stdout을 비우고 3입니다."""
    empty = tmp_path / "empty"
    empty.mkdir()
    result = _run("scan", "--repo", str(empty), cwd=tmp_path)
    assert (result.returncode, result.stdout) == (3, "")


def test_repo_defaults_to_the_working_directory(clean_repo: Repo, tmp_path: Path) -> None:
    """C15: `--repo`의 기본값은 `.`입니다. 옵션을 생략하면 현재 디렉터리를 봅니다."""
    explicit = _run("scan", "--repo", str(clean_repo.path), cwd=tmp_path)
    implicit = _run("scan", cwd=clean_repo.path)
    assert (implicit.returncode, implicit.stdout) == (0, explicit.stdout)
    empty = tmp_path / "empty"
    empty.mkdir()
    elsewhere = _run("scan", cwd=empty)
    assert (elsewhere.returncode, elsewhere.stdout) == (3, "")


# ── validate (C15, C13 run_validate): 0 / 1 / 2 / 4 ──


def test_validate_exits_0_and_prints_errors_and_warnings_as_indented_json(
    tmp_path: Path,
) -> None:
    """C15: 정상 명세는 0. stdout은 `{"errors": [...], "warnings": [...]}`(indent 2)입니다."""
    result = _validate(tmp_path, VALID_SPEC)
    assert result.returncode == 0
    document = _json_object(result.stdout)
    assert document == {"errors": [], "warnings": []}
    assert result.stdout.rstrip("\n") == json.dumps(document, indent=2)


def test_validate_exits_1_when_only_warnings(tmp_path: Path) -> None:
    """C13 run_validate: `undecided`(warning)만 있으면 1입니다."""
    result = _validate(tmp_path, UNDECIDED_SPEC)
    assert result.returncode == 1
    document = _json_object(result.stdout)
    assert document["errors"] == []
    assert _codes(document, "warnings") == ["undecided"]


def test_validate_exits_2_on_duplicate_id(tmp_path: Path) -> None:
    """C13 run_validate: cycle 밖의 error(duplicate-id)가 있으면 2입니다."""
    result = _validate(tmp_path, DUPLICATE_ID_SPEC)
    assert result.returncode == 2
    document = _json_object(result.stdout)
    assert set(_codes(document, "errors")) == {"duplicate-id"}
    assert document["warnings"] == []


def test_validate_exits_4_on_cycle_only(tmp_path: Path) -> None:
    """행 5·C13 run_validate: 순환만 있으면 4이고 error의 code는 `cycle`, loc은 `units`입니다."""
    result = _validate(tmp_path, CYCLE_SPEC)
    assert result.returncode == 4
    document = _json_object(result.stdout)
    errors = _tables(document, "errors")
    assert [issue["code"] for issue in errors] == ["cycle"]
    assert errors[0]["loc"] == "units"
    assert document["warnings"] == []


@pytest.mark.parametrize(
    ("spec_text", "expected"),
    [
        pytest.param(VALID_SPEC, 0, id="valid"),
        pytest.param(DUPLICATE_ID_SPEC, 2, id="duplicate-id"),
    ],
)
def test_validate_reads_spec_from_stdin_with_dash(
    spec_text: str, expected: int, tmp_path: Path
) -> None:
    """행 5·C15: `validate --spec -`가 stdin을 읽습니다(입력에 따라 결과가 달라집니다)."""
    result = _run("validate", "--spec", "-", cwd=tmp_path, stdin=spec_text)
    assert result.returncode == expected


# ── plan (C15, C13): 0 / 1 / 2 / 3 / 4 ──


def test_plan_exits_0_when_nothing_changed_since_tags(clean_repo: Repo, tmp_path: Path) -> None:
    """C15·C13: 판정 pass → 0. 태그 뒤 변경이 없으면 행이 없습니다."""
    # 명세가 없으면 no-spec 질문(warn)이 나므로, 명세를 줘서 변경 없음만 남깁니다.
    spec = _spec_file(tmp_path, _spec(_unit("shared", "shared")))
    result = _run("plan", "--repo", str(clean_repo.path), "--spec", spec, cwd=tmp_path)
    assert result.returncode == 0
    document = _json_object(result.stdout)
    assert document["verdict"] == "pass"
    assert document["rows"] == []
    assert _HEAD_SHA.fullmatch(str(document["head"])) is not None


def test_plan_exits_1_and_keeps_stdout_json_when_a_change_has_no_level(
    changed_repo: Repo, tmp_path: Path
) -> None:
    """행 5·C15: 판정 warn → 1. stdout은 json.loads 가능하고 stderr에는 로그만 있습니다
    (기본 WARNING이라 처리 중 로그가 없으면 비어 있습니다). 스캔 추정 저장소의
    변경 행은 수준이 비어 있습니다(I1 첫 단계와 같은 꼴)."""
    result = _run("plan", "--repo", str(changed_repo.path), cwd=tmp_path)
    assert result.returncode == 1
    assert result.stderr == ""
    document = _json_object(result.stdout)
    assert document["verdict"] == "warn"
    rows = _tables(document, "rows")
    assert [(row["id"], row["kind"]) for row in rows] == [("shared", "변경")]
    assert _object(rows[0]["level"])["value"] is None


def test_plan_exits_2_and_prints_nothing_for_invalid_spec(
    changed_repo: Repo, tmp_path: Path
) -> None:
    """행 5·C15: SpecError이면 2이고 stdout은 비움."""
    spec = _spec_file(tmp_path, DUPLICATE_ID_SPEC)
    result = _run("plan", "--repo", str(changed_repo.path), "--spec", spec, cwd=tmp_path)
    assert (result.returncode, result.stdout) == (2, "")


@pytest.mark.parametrize(
    "levels_text",
    [
        pytest.param(BROKEN_LEVELS, id="broken-json"),
        pytest.param(STRAY_LEVELS, id="unknown-id"),
    ],
)
def test_plan_exits_2_and_prints_nothing_for_invalid_levels(
    changed_repo: Repo, tmp_path: Path, levels_text: str
) -> None:
    """행 5·C15: 깨진 JSON이나 없는 id(LevelsError)이면 2이고 stdout은 비움.
    없는 파일은 C15의 '없는 파일 → 2'로 따로 봅니다."""
    levels = tmp_path / "levels.json"
    levels.write_text(levels_text, encoding="utf-8")
    result = _run("plan", "--repo", str(changed_repo.path), "--levels", str(levels), cwd=tmp_path)
    assert (result.returncode, result.stdout) == (2, "")


def test_plan_exits_3_when_git_is_unavailable(changed_repo: Repo, tmp_path: Path) -> None:
    """C15·C13: `open_git` 실패는 `build_plan`에 `git=None`으로 넘어가고, git-unavailable
    질문(unverified)으로 종료 3입니다. 프로세스는 죽지 않고 `head`는 null입니다."""
    copy = tmp_path / "no-git"
    shutil.copytree(changed_repo.path, copy, ignore=shutil.ignore_patterns(".git"))
    result = _run("plan", "--repo", str(copy), cwd=tmp_path)
    assert result.returncode == 3
    document = _json_object(result.stdout)
    assert document["head"] is None
    assert "git-unavailable" in _codes(document, "open_questions")


def test_plan_exits_3_in_new_mode(tmp_path: Path) -> None:
    """C13 규칙 1·C15: 명세도 매니페스트도 없으면 신규 모드입니다. new-mode 질문
    (unverified)으로 종료 3이고 행은 없습니다."""
    empty = tmp_path / "empty"
    empty.mkdir()
    result = _run("plan", "--repo", str(empty), cwd=tmp_path)
    assert result.returncode == 3
    document = _json_object(result.stdout)
    assert document["mode"] == "new"
    assert document["rows"] == []
    assert "new-mode" in _codes(document, "open_questions")


def test_plan_exits_3_when_a_spec_unit_manifest_is_unreadable(
    authored_repo: Repo, tmp_path: Path
) -> None:
    """C8·C13: 명세 단위의 버전 파일이 깨진 JSON이면 manifest-unreadable(unverified) → 3."""
    authored_repo.write("shared/.claude-plugin/plugin.json", '{"name": "shared", "version": ')
    authored_repo.commit("c4")
    result = _run("plan", "--repo", str(authored_repo.path), cwd=tmp_path)
    assert result.returncode == 3
    document = _json_object(result.stdout)
    assert "manifest-unreadable" in _codes(document, "open_questions")


def test_plan_exits_4_and_prints_no_rows_on_cycle(clean_repo: Repo, tmp_path: Path) -> None:
    """C13 규칙 4·C15: 순환이면 provider-first가 block → 4. rows는 빈 목록입니다."""
    spec = _spec_file(tmp_path, CYCLE_SPEC)
    result = _run("plan", "--repo", str(clean_repo.path), "--spec", spec, cwd=tmp_path)
    assert result.returncode == 4
    document = _json_object(result.stdout)
    assert document["verdict"] == "block"
    assert document["rows"] == []
    blocking = [check for check in _tables(document, "checks") if check["result"] == "block"]
    assert [check["name"] for check in blocking] == ["provider-first"]
    assert (blocking[0]["target"], blocking[0]["detail"]) == (
        "shared, work-standards",
        "shared → work-standards → shared",
    )


def test_plan_uses_release_flow_toml_only_when_it_exists(
    changed_repo: Repo, tmp_path: Path
) -> None:
    """C15: `--spec`을 주지 않으면 `<repo>/release-flow.toml`이 있을 때만 그 파일을 씁니다.
    있으면 계약이 반영되어 모델에게 묻고(level-needs-estimate), 없으면 스캔 추정
    (no-spec)입니다."""
    changed_repo.write("release-flow.toml", SPEC_WITH_CONTRACT)
    with_spec = _json_object(_run("plan", "--repo", str(changed_repo.path), cwd=tmp_path).stdout)
    changed_repo.delete("release-flow.toml")
    without_spec = _json_object(_run("plan", "--repo", str(changed_repo.path), cwd=tmp_path).stdout)
    assert "level-needs-estimate" in _codes(with_spec, "open_questions")
    assert "no-spec" not in _codes(with_spec, "open_questions")
    assert "no-spec" in _codes(without_spec, "open_questions")


def test_plan_applies_levels_file(authored_repo: Repo, tmp_path: Path) -> None:
    """C12·C15: `plan --levels`가 수준을 적용합니다. shared는 0.2.2 → 0.3.0(minor, 추정)로
    올라갑니다. 종료는 변경 후 버전이 그대로인 경고(warn)로 1입니다."""
    levels = str(authored_repo.path / "levels.json")
    result = _run("plan", "--repo", str(authored_repo.path), "--levels", levels, cwd=tmp_path)
    assert result.returncode == 1
    rows = _tables(_json_object(result.stdout), "rows")
    assert len(rows) == 1
    row = rows[0]
    cells = (row["id"], row["kind"], row["from"], row["to"], row["tag"], row["changelog"])
    assert cells == ("shared", "변경", "0.2.2", "0.3.0", "shared-v0.3.0", "shared/CHANGELOG.md")
    level = _object(row["level"])
    assert (level["value"], level["basis"]) == ("minor", "estimate")


def test_plan_reads_spec_from_stdin_with_dash(tmp_path: Path) -> None:
    """C15: `plan --spec -`가 stdin을 읽습니다. 주어진 명세의 planned 단위가 신규 행이고
    판정이 pass이므로 0입니다."""
    empty = tmp_path / "empty"
    empty.mkdir()
    result = _run("plan", "--repo", str(empty), "--spec", "-", cwd=tmp_path, stdin=NEW_MODE_SPEC)
    assert result.returncode == 0
    document = _json_object(result.stdout)
    assert document["mode"] == "new"
    rows = _tables(document, "rows")
    assert [(row["id"], row["kind"], row["from"], row["to"]) for row in rows] == [
        ("alpha", "신규", None, "0.1.0")
    ]


# ── render (C15): 0 / 2 ──


@pytest.mark.parametrize("source", ["file", "stdin"])
def test_render_exits_0_and_prints_the_rendered_plan(tmp_path: Path, source: str) -> None:
    """행 5·C15: render는 `render(load_plan(...))`을 stdout에 쓰고 0입니다.
    `--plan -`는 stdin을 읽습니다."""
    text = PLAN_FIXTURE.read_text(encoding="utf-8")
    if source == "file":
        result = _run("render", "--plan", str(PLAN_FIXTURE), cwd=tmp_path)
    else:
        result = _run("render", "--plan", "-", cwd=tmp_path, stdin=text)
    assert result.returncode == 0
    assert result.stdout == render(load_plan(text))


@pytest.mark.parametrize(
    "plan_text",
    [
        pytest.param(BROKEN_PLAN, id="broken-json"),
        pytest.param(WRONG_SCHEMA_PLAN, id="wrong-schema"),
    ],
)
def test_render_exits_2_when_plan_json_is_invalid(plan_text: str, tmp_path: Path) -> None:
    """행 5·C15: `render --plan`에 깨진 JSON이 오면 2입니다. plan.json 형식이 아니어도 2입니다."""
    plan = tmp_path / "plan.json"
    plan.write_text(plan_text, encoding="utf-8")
    result = _run("render", "--plan", str(plan), cwd=tmp_path)
    assert result.returncode == 2


# ── 실행 환경 (C1) ──


def test_run_without_site_packages_exits_3_and_mentions_uv_run_script(tmp_path: Path) -> None:
    """행 5·C1: `[sys.executable, "-I", "-S", SCRIPT, "plan"]`(site-packages 없음)은
    종료 3이고 stderr에 `uv run --script`가 있습니다."""
    result = _run_python(("-I", "-S"), "plan", cwd=tmp_path)
    assert result.returncode == 3
    assert "uv run --script" in result.stderr
    assert "의존성이 없습니다. uv run --script로 실행하세요" in result.stderr


def test_script_puts_its_own_directory_first_on_sys_path(
    changed_repo: Repo, tmp_path: Path
) -> None:
    """C1: 스크립트는 다른 import보다 먼저 자기 디렉터리를 `sys.path[0]`에 넣습니다.
    `-I`는 인터프리터가 스크립트 디렉터리를 경로에 넣지 않게 하므로, 형제 패키지 `rf`는
    스크립트가 직접 넣은 경로로만 import됩니다."""
    result = _run_python(("-I",), "plan", "--repo", str(changed_repo.path), cwd=tmp_path)
    assert result.returncode == 1
    assert _json_object(result.stdout)["verdict"] == "warn"


def test_uncaught_exception_exits_3_with_traceback(changed_repo: Repo, tmp_path: Path) -> None:
    """C15: 잡지 못한 예외는 트레이스백을 stderr에 쓰고 3으로 끝냅니다. 파이썬 기본값
    1(경고)로 끝나면 안 됩니다."""
    result = _run_with_plan_failure("plan", "--repo", str(changed_repo.path), cwd=tmp_path)
    assert result.returncode == 3
    assert "Traceback (most recent call last)" in result.stderr
    assert _INJECTED_FAILURE in result.stderr


# ── 로깅 (C15) ──


def test_verbose_logs_to_stderr_without_changing_stdout_or_exit_code(
    changed_repo: Repo, tmp_path: Path
) -> None:
    """C15: 로그는 stderr에 씁니다. 기본 WARNING이라 INFO 로그는 보이지 않고, `-v`면
    보입니다. stdout과 종료 코드는 `-v`와 무관합니다."""
    repo = str(changed_repo.path)
    quiet = _run("plan", "--repo", repo, cwd=tmp_path)
    verbose = _run("-v", "plan", "--repo", repo, cwd=tmp_path)
    assert quiet.stderr == ""
    assert verbose.stderr != ""
    assert verbose.returncode == quiet.returncode
    assert verbose.stdout == quiet.stdout


# ── 읽기 전용 (C15) ──

_READ_ONLY_COMMANDS = [
    pytest.param(("scan",), 0, id="scan"),
    pytest.param(("plan",), 1, id="plan"),
    pytest.param(("plan", "--spec", "release-flow.toml"), 1, id="plan-spec"),
    pytest.param(("plan", "--levels", "levels.json"), 1, id="plan-levels"),
    pytest.param(("-v", "plan"), 1, id="verbose-plan"),
    pytest.param(("render", "--plan", "plan.json"), 0, id="render"),
    pytest.param(("validate", "--spec", "release-flow.toml"), 0, id="validate"),
    pytest.param(("frobnicate",), 2, id="unknown-subcommand"),
    pytest.param(("plan", "--levels", "broken.json"), 2, id="plan-broken-levels"),
    pytest.param(("render", "--plan", "broken.json"), 2, id="render-broken-plan"),
    pytest.param(("scan", "--repo", "empty"), 3, id="scan-no-unit"),
]


def _tree(root: Path) -> dict[str, bytes]:
    """`.git` 안쪽을 뺀 root 아래 모든 파일(숨김 파일과 git이 무시하는 파일 포함)의 내용."""
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and ".git" not in path.relative_to(root).parts
    }


@pytest.mark.parametrize(("args", "expected"), _READ_ONLY_COMMANDS)
def test_no_command_writes_files(args: tuple[str, ...], expected: int, readonly_repo: Repo) -> None:
    """C15: 어떤 명령도 파일을 쓰지 않습니다. 성공·실패·`-v` 경로 모두 실행 뒤 저장소
    트리가 실행 전과 같고 작업 트리가 깨끗합니다. 입력 파일도 그대로입니다."""
    before = _tree(readonly_repo.path)
    assert readonly_repo.status_porcelain() == ""
    result = _run(*args, cwd=readonly_repo.path)
    assert result.returncode == expected
    if expected <= 1:  # 종료 0·1인 명령은 C15 표대로 결과를 stdout에 냈습니다.
        assert result.stdout != ""
    assert readonly_repo.status_porcelain() == ""
    assert _tree(readonly_repo.path) == before
