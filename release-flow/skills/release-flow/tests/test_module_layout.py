"""rf/plan.py·rf/scan.py 분리를 지키는 모듈 구조 특성 테스트 (행 13, refactor).

구현을 동작 변경 없이 나누는 동안 반드시 유지해야 할 공개 계약과 모듈 경계를 고정합니다.
저장소를 읽기만 하며 시각·난수에 의존하지 않습니다.

1. 공개 이름 보존 (GREEN): rf.plan.__all__, rf.plan·rf.scan의 주요 공개 이름이 모두 풀립니다.
2. 재수출 동일성 (GREEN): rf.checks·rf.impact의 rf.scan 재수출과 rf.plan.Plan 객체 동일성.
3. 시간 상한은 호출 때 읽힘 (GREEN): RULE_TIMEOUT_SECONDS는 양의 float이고,
   이 이름을 읽는 함수 정의는 모두 rf/scan.py 안에 있습니다.
4. import 순환 없음 (GREEN): rf/*.py 사이의 rf.<모듈> import 그래프에 순환이 없습니다.
5. 파일 상한 (GREEN): rf/*.py 어느 것도 800줄을 넘지 않습니다.
6. 나눈 목표 (RED): rf/plan.py와 rf/scan.py는 각각 500줄 이하입니다.
"""

from __future__ import annotations

import ast
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import ModuleType

import pytest
import rf.checks as rf_checks
import rf.impact as rf_impact
import rf.plan as rf_plan
import rf.planmodel as rf_planmodel
import rf.scan as rf_scan

PROJECT_DIR = Path(__file__).resolve().parent.parent
RF_DIR = PROJECT_DIR / "scripts" / "rf"

_MAX_FILE_LINES = 800
_SPLIT_TARGET_LINES = 500
_SPLIT_TARGETS: tuple[str, ...] = ("plan.py", "scan.py")
_RULE_TIMEOUT_NAME = "RULE_TIMEOUT_SECONDS"
_MISSING = object()

_SCAN_PUBLIC_NAMES: tuple[str, ...] = (
    "MirrorValue",
    "UnitFacts",
    "ScanResult",
    "infer_spec",
    "merge_scan",
    "to_toml",
    "glob_match",
    "RULE_TIMEOUT_SECONDS",
)

_PLAN_PUBLIC_NAMES: tuple[str, ...] = (
    "parse_levels",
    "build_plan",
    "exit_code",
    "run_validate",
    "dump_plan",
    "load_plan",
    "Plan",
    "Row",
    "Level",
    "LevelEntry",
    "LevelsFile",
)


# ── 헬퍼 ──


def _rf_source_files() -> list[Path]:
    """rf 디렉터리의 파이썬 소스 파일 목록을 이름순으로 돌려줍니다."""
    return sorted(RF_DIR.glob("*.py"))


def _line_count(path: Path) -> int:
    """UTF-8 텍스트 파일의 줄 수를 셉니다."""
    return len(path.read_text(encoding="utf-8").splitlines())


def _parse_ast(path: Path) -> ast.Module:
    """UTF-8 파이썬 파일을 AST로 파싱합니다."""
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _resolve(module: ModuleType, name: str) -> object:
    """모듈에서 공개·재수출 이름을 꺼냅니다. 없으면 단언 실패합니다."""
    value: object = getattr(module, name, _MISSING)
    assert value is not _MISSING, f"{module.__name__}.{name}을(를) 찾을 수 없습니다"
    return value


def _walk_timeout_readers(node: ast.AST, scope: tuple[str, ...], readers: set[str]) -> None:
    """함수 정의 안에서 `RULE_TIMEOUT_SECONDS`를 읽는 참조를 모두 모읍니다."""
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        scope = (*scope, node.name)
    elif (
        isinstance(node, ast.Name)
        and node.id == _RULE_TIMEOUT_NAME
        and isinstance(node.ctx, ast.Load)
        and scope
    ):
        readers.add(".".join(scope))
    for child in ast.iter_child_nodes(node):
        _walk_timeout_readers(child, scope, readers)


def _timeout_reader_functions(path: Path) -> list[str]:
    """파일에서 `RULE_TIMEOUT_SECONDS` 이름을 읽는 함수 정의 이름을 정렬해 돌려줍니다."""
    readers: set[str] = set()
    _walk_timeout_readers(_parse_ast(path), (), readers)
    return sorted(readers)


def _targets_from_import(node: ast.Import) -> set[str]:
    """`import rf.x` 형태에서 대상 하위 모듈 이름을 뽑습니다."""
    targets: set[str] = set()
    for alias in node.names:
        if alias.name.startswith("rf."):
            targets.add(alias.name.split(".")[1])
    return targets


def _targets_from_import_from(node: ast.ImportFrom, known_modules: set[str]) -> set[str]:
    """`from rf.x import ...`, `from rf import x`, 상대 import에서 대상 모듈을 뽑습니다."""
    if node.level == 0:
        if node.module == "rf":
            return {alias.name for alias in node.names if alias.name in known_modules}
        if node.module is not None and node.module.startswith("rf."):
            return {node.module.split(".")[1]}
        return set()
    if node.level == 1:
        if node.module is not None:
            return {node.module.split(".")[0]}
        return {alias.name for alias in node.names if alias.name in known_modules}
    return set()


def _collect_rf_imports(path: Path, known_modules: set[str]) -> tuple[str, ...]:
    """파일의 모든 AST 노드(함수 안 포함)에서 `rf.<모듈>` import 대상을 정렬해 수집합니다."""
    targets: set[str] = set()
    for node in ast.walk(_parse_ast(path)):
        if isinstance(node, ast.Import):
            targets.update(_targets_from_import(node))
        elif isinstance(node, ast.ImportFrom):
            targets.update(_targets_from_import_from(node, known_modules))
    return tuple(sorted(targets))


def _build_import_graph(files: Sequence[Path]) -> dict[str, tuple[str, ...]]:
    """rf/*.py 전체의 `모듈 -> import 대상 모듈들` 그래프를 결정적 순서로 만듭니다."""
    known_modules = {path.stem for path in files}
    return {path.stem: _collect_rf_imports(path, known_modules) for path in files}


def _dfs_cycle(
    node: str,
    graph: Mapping[str, Sequence[str]],
    state: dict[str, int],
    path: list[str],
) -> list[str] | None:
    """3색 DFS로 첫 순환 경로(`['a', 'b', 'a']`)를 찾습니다."""
    state[node] = 1
    path.append(node)
    for nxt in graph.get(node, ()):
        nxt_state = state.get(nxt, 0)
        if nxt_state == 1:
            return [*path[path.index(nxt) :], nxt]
        if nxt_state == 2:
            continue
        cycle = _dfs_cycle(nxt, graph, state, path)
        if cycle is not None:
            return cycle
    path.pop()
    state[node] = 2
    return None


def _find_import_cycle(graph: Mapping[str, Sequence[str]]) -> list[str] | None:
    """방향 그래프에서 결정적 순서로 순환을 찾아 경로를 돌려줍니다."""
    state: dict[str, int] = {}
    for node in sorted(graph):
        if state.get(node, 0) != 0:
            continue
        cycle = _dfs_cycle(node, graph, state, [])
        if cycle is not None:
            return cycle
    return None


# ── 1. 공개 이름 보존 (GREEN) ──


def test_plan_dunder_all_names_resolve() -> None:
    """1. rf.plan.__all__에 선언된 모든 이름이 getattr(rf.plan, 이름)으로 풀립니다."""
    raw_all = _resolve(rf_plan, "__all__")
    assert isinstance(raw_all, (list, tuple)) and len(raw_all) > 0, (
        "rf.plan.__all__은 비어 있지 않은 list 또는 tuple이어야 합니다"
    )
    names = [name for name in raw_all if isinstance(name, str)]
    assert len(names) == len(raw_all), "rf.plan.__all__의 모든 원소는 str이어야 합니다"
    missing = [name for name in names if getattr(rf_plan, name, _MISSING) is _MISSING]
    assert missing == [], f"rf.plan.__all__ 중 풀리지 않는 이름: {', '.join(missing)}"


@pytest.mark.parametrize("name", _SCAN_PUBLIC_NAMES)
def test_scan_public_name_resolves(name: str) -> None:
    """1. rf.scan의 계약 공개 이름이 getattr(rf.scan, 이름)으로 풀립니다."""
    _resolve(rf_scan, name)


@pytest.mark.parametrize("name", _PLAN_PUBLIC_NAMES)
def test_plan_public_name_resolves(name: str) -> None:
    """1. rf.plan의 계약 공개 이름이 개별로 모두 풀립니다."""
    _resolve(rf_plan, name)


# ── 2. 재수출 동일성 (GREEN) ──


@pytest.mark.parametrize(
    ("consumer", "source", "name"),
    [
        pytest.param(rf_checks, rf_scan, "UnitFacts", id="checks-UnitFacts"),
        pytest.param(rf_impact, rf_scan, "glob_match", id="impact-glob_match"),
        pytest.param(rf_plan, rf_planmodel, "Plan", id="plan-Plan"),
    ],
)
def test_reexported_symbol_is_identical_object(
    consumer: ModuleType, source: ModuleType, name: str
) -> None:
    """2. 재수출·참조된 심볼이 원본 모듈의 객체와 동일합니다(`is`)."""
    assert _resolve(consumer, name) is _resolve(source, name), (
        f"{consumer.__name__}.{name}이(가) {source.__name__}.{name}과 같은 객체가 아닙니다"
    )


# ── 3. 시간 상한은 호출 때 읽힘 (GREEN) ──


def test_rule_timeout_seconds_is_positive_float() -> None:
    """3. rf.scan.RULE_TIMEOUT_SECONDS는 0보다 큰 float입니다."""
    value: object = rf_scan.RULE_TIMEOUT_SECONDS
    assert isinstance(value, float), f"float이어야 합니다: {type(value).__name__}"
    assert value > 0, f"0보다 커야 합니다: {value!r}"


def test_rule_timeout_seconds_readers_stay_in_scan_module() -> None:
    """3. RULE_TIMEOUT_SECONDS 이름을 읽는 함수 정의는 모두 rf/scan.py 안에 있어야 합니다."""
    files = _rf_source_files()
    assert files, f"{RF_DIR}에 파이썬 파일이 없습니다"
    readers_by_file = {
        path.name: readers for path in files if (readers := _timeout_reader_functions(path))
    }
    assert "scan.py" in readers_by_file, (
        "rf/scan.py 안에서 RULE_TIMEOUT_SECONDS를 읽는 함수를 찾지 못했습니다"
    )
    outside = [
        f"rf/{file_name}:{func_name}"
        for file_name, funcs in sorted(readers_by_file.items())
        if file_name != "scan.py"
        for func_name in funcs
    ]
    assert outside == [], (
        "RULE_TIMEOUT_SECONDS를 이름으로 읽는 함수가 rf/scan.py 밖에 있습니다: "
        + ", ".join(outside)
        + " — 다른 모듈로 옮기면 rf.scan.RULE_TIMEOUT_SECONDS에 대한 "
        "monkeypatch·덮어쓰기가 호출 시점에 반영되지 않을 위험이 있습니다."
    )


# ── 4. import 순환 없음 (GREEN) ──


def test_rf_modules_have_no_import_cycles() -> None:
    """4. rf/*.py의 rf.<모듈> import 그래프(함수 안 import 포함)에 순환이 없습니다."""
    files = _rf_source_files()
    assert files, f"{RF_DIR}에 파이썬 파일이 없습니다"
    graph = _build_import_graph(files)
    assert any(graph.values()), "rf 모듈 간 import 간선이 하나도 수집되지 않았습니다"
    cycle = _find_import_cycle(graph)
    assert cycle is None, "rf 모듈 간 import 순환 발견: " + " -> ".join(
        f"rf.{module}" for module in cycle
    )


# ── 5. 파일 상한 (GREEN) ──


def test_no_rf_module_exceeds_800_lines() -> None:
    """5. rf/*.py 어느 것도 800줄을 넘지 않습니다."""
    files = _rf_source_files()
    assert files, f"{RF_DIR}에 파이썬 파일이 없습니다"
    violations = [
        f"rf/{path.name}: {lines}줄"
        for path in files
        if (lines := _line_count(path)) > _MAX_FILE_LINES
    ]
    assert violations == [], f"파일 줄 수 상한({_MAX_FILE_LINES}줄) 초과: " + ", ".join(violations)


# ── 6. 나눈 목표 (RED) ──


def test_plan_and_scan_are_at_most_500_lines() -> None:
    """6. 나눈 목표(RED): 분리 뒤 rf/plan.py와 rf/scan.py는 각각 500줄 이하입니다."""
    violations: list[str] = []
    for name in _SPLIT_TARGETS:
        path = RF_DIR / name
        assert path.is_file(), f"{path} 파일이 없습니다"
        lines = _line_count(path)
        if lines > _SPLIT_TARGET_LINES:
            violations.append(f"rf/{name}: {lines}줄")
    assert violations == [], f"분리 목표({_SPLIT_TARGET_LINES}줄 이하) 초과: " + ", ".join(
        violations
    )
