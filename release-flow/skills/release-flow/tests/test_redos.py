"""implicit_rules 정규식 ReDoS 결함의 재현(회귀) 테스트 (보안 리뷰 HIGH, bugfix).

계약은 설계서 「ReDoS 방어」 A19~A22입니다. `implicit_rules[].pattern`은 신뢰하지 않는
입력인데(A18) 실행 시간 상한이 없어, 명세의 `pattern = '(?P<unit>(a|aa)+$)'`과 `a`가 많은
`.md` 파일 하나로 `merge_scan`(그리고 `plan`)이 사실상 멈춥니다. 표준 `re`로는 a 40개에
약 36초 걸립니다(2026-12-10, Apple M3 Pro 실측).

재현하는 결함과 대조는 아래와 같습니다. 기대 동작은 A20·A21·A22, C5·C8·C13·C15에서
가져왔습니다.

1. `merge_scan`: 위험 규칙이 시간을 넘기면 끝까지 끝나고, 그 단위에 `rule-timeout` 질문
   (unit=그 규칙이 적용된 단위, message에 규칙 이름과 파일)을 남깁니다. 다른 규칙·단위는
   계속 처리합니다.
2. 규칙당 최대 한 번의 대기: 위험한 파일이 3개여도 첫 시간 초과 뒤에는 그 규칙을 남은
   파일에 적용하지 않습니다.
3. 대조: 정상 패턴 규칙은 동작이 그대로이고 `rule-timeout`이 없습니다.
4. CLI `plan`: 제한 시간 안에 끝나고 종료 코드 3, 트레이스백 없음.
5. 대조: `validate_spec`은 구문 오류·`unit` 그룹 없음을 기존대로 `invalid-pattern`으로
   냅니다. `regex.error`는 `re.error`의 하위 클래스가 아니어서 놓치면 예외로 새어 나갑니다.
6. `rf.report`: `rule-timeout`이 `QuestionCode`·`SEVERITY`에 있고 수준은 unverified입니다.

1·2·4번은 수정 전 코드에서 멈추므로, `pytest-timeout` 없는 하네스에서도 끝나도록 별도
자식 프로세스(`sys.executable -c`)로 돌리고 제한 시간이 지나면 실패합니다. 시간 초과 시
`subprocess.run`이 자식을 죽이고 거두므로 위험 패턴을 돌린 프로세스는 남지 않습니다.
자식은 `merge_scan` 결과를 JSON으로 stdout에 씁니다. 2번은 자식 안에서
`rf.scan.RULE_TIMEOUT_SECONDS`를 0.2로 덮어쓴 뒤(호출 시점에 읽히는 모듈 상수라는 뜻)
걸린 시간을 셉니다. 4번의 a 개수는 60초 한도 안에 확실히 멈추도록 1·2번보다 많습니다.

`rule-timeout`은 아직 `QuestionCode`에 없으므로 이 파일은 코드를 `str`로 두고 문자열로
비교합니다. 임시 저장소는 tests/gitrepo.py 도우미로 만들고, 이 파일이 `gitrepo`를
import하지 않는 이유는 tests/test_gitq.py·tests/test_cli.py 머리말과 같습니다.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Protocol, get_args

import pytest
from rf import report
from rf.scan import ScanResult, merge_scan
from rf.spec import ImplicitRule, Spec, parse_spec, validate_spec

pytest_plugins = ["gitrepo"]

PROJECT_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PROJECT_DIR / "scripts"
SCRIPT = SCRIPTS_DIR / "release_flow.py"
PLUGIN_JSON = ".claude-plugin/plugin.json"
# 계약 A22의 질문 코드. 아직 QuestionCode에 없어 str로 두고 문자열로 비교합니다.
RULE_TIMEOUT: str = "rule-timeout"
SLOW_RULE = "slow-rule"
SLOW_PATTERN = r"(?P<unit>(a|aa)+$)"
FAST_RULE = ImplicitRule(
    name="skill-ref",
    files=["**/*.md"],
    pattern=r"(?P<unit>[a-z-]+):[a-z-]+",
)
MARKER = "shared:review-packet\n"
SLOW_FILE = "docs/slow.md"
THREE_SLOW_FILES = ("docs/slow-1.md", "docs/slow-2.md", "docs/slow-3.md")
SLOW_COUNT = 40  # 1·2번: a 40개 + "!" 한 파일
CLI_SLOW_COUNT = 48  # 4번: 40개는 약 36초라 60초 한도로는 멈추지 않습니다
SHORT_TIMEOUT = 0.2  # 2번에서 rf.scan.RULE_TIMEOUT_SECONDS에 넣는 값
MERGE_LIMIT_SECONDS = 20.0
WAIT_LIMIT_SECONDS = 10.0
CLI_LIMIT_SECONDS = 60.0
Files = Mapping[str, str]


class Repo(Protocol):
    """gitrepo.GitRepo 중 이 파일이 쓰는 멤버만."""

    path: Path

    def write(self, rel: str, content: str) -> Path: ...

    def commit(self, message: str = "commit") -> str: ...

    def tag(self, name: str) -> None: ...


MakeRepo = Callable[..., Repo]
"""`make_repo()` → 격리된 빈 저장소. `git init`만 한 상태입니다(커밋 없음)."""


@pytest.fixture(autouse=True)
def _isolated_git(git_env: Mapping[str, str]) -> None:
    """CLI 자식 프로세스가 gitrepo의 격리 환경(HOME, 전역 git 설정 무시)을 상속하게 합니다."""


# ── 입력 만들기 ──


def _unit_toml(unit_id: str) -> str:
    """`[[units]]` 표 조각. 버전 파일은 plugin.json 하나입니다."""
    return (
        "\n[[units]]\n"
        f'id = "{unit_id}"\n'
        f'path = "{unit_id}"\n'
        "\n  [units.version]\n"
        f'  file = "{PLUGIN_JSON}"\n'
    )


def _rule_toml(name: str, pattern: str) -> str:
    """`[[implicit_rules]]` 표 조각. files는 `**/*.md` 하나입니다."""
    return f'\n[[implicit_rules]]\nname = "{name}"\nfiles = ["**/*.md"]\npattern = \'{pattern}\'\n'


# 단위는 shared(제공자)·ws(소비자)·other 순서입니다. 위험 규칙이 먼저 와서, 시간 초과 뒤에
# 정상 규칙과 뒤따르는 단위가 계속 처리되는지 함께 봅니다.
SPEC_TOML = (
    'schema = 1\n\n[project]\nname = "repo"\n'
    + "".join(_unit_toml(unit_id) for unit_id in ("shared", "ws", "other"))
    + _rule_toml(SLOW_RULE, SLOW_PATTERN)
    + _rule_toml(FAST_RULE.name, FAST_RULE.pattern)
)


def _manifest(name: str, version: str) -> str:
    return json.dumps({"name": name, "version": version}, indent=2) + "\n"


MANIFESTS: Files = {
    "shared/.claude-plugin/plugin.json": _manifest("shared", "0.2.2"),
    "ws/.claude-plugin/plugin.json": _manifest("ws", "0.6.0"),
    "other/.claude-plugin/plugin.json": _manifest("other", "1.0.0"),
}


def _slow_text(count: int) -> str:
    """위험한 파일 내용: a count개 + "!". `(a|aa)+$`는 끝의 "!" 때문에 되돌림 경로를 전부 시도합니다."""
    return "a" * count + "!"


def _redos_repo(make_repo: MakeRepo, ws_files: Files) -> Repo:
    """shared·ws·other 저장소. ws 아래에 ws_files를 두고, other/README.md는 정상 참조입니다."""
    repo = make_repo("redos")
    files: dict[str, str] = {**MANIFESTS, "other/README.md": MARKER}
    files.update({f"ws/{rel}": text for rel, text in ws_files.items()})
    for rel, content in files.items():
        repo.write(rel, content)
    return repo


def _spec_with_rule(pattern: str) -> Spec:
    """SPEC_TOML에서 규칙을 pattern 하나로 바꾼 명세."""
    rule = ImplicitRule(name="r", files=["**/*.md"], pattern=pattern)
    return parse_spec(SPEC_TOML).model_copy(update={"implicit_rules": [rule]})


def _spec_file(tmp_path: Path) -> str:
    """SPEC_TOML을 저장소 밖(tmp_path)에 쓰고 경로를 돌려줍니다."""
    path = tmp_path / "release-flow.toml"
    path.write_text(SPEC_TOML, encoding="utf-8")
    return str(path)


# ── 자식 프로세스 ──

# 자식이 돌리는 코드. 인자는 (저장소, 명세 파일, RULE_TIMEOUT_SECONDS에 덮어쓸 값; 0이면 덮어쓰지 않음).
_CHILD = "\n".join(
    [
        "import json, sys, time",
        "from pathlib import Path",
        f"sys.path.insert(0, {str(SCRIPTS_DIR)!r})",
        "import rf.scan as scan",
        "from rf.spec import parse_spec",
        "repo, spec_file, override = sys.argv[1], Path(sys.argv[2]), float(sys.argv[3])",
        "if override > 0:",
        "    scan.RULE_TIMEOUT_SECONDS = override",
        "spec = parse_spec(spec_file.read_text(encoding='utf-8'))",
        "started = time.perf_counter()",
        "result = scan.merge_scan(spec, Path(repo), None)",
        "elapsed = time.perf_counter() - started",
        "units = {unit.id: {'current': unit.version.current,",
        "    'depends_on': [dep.model_dump() for dep in unit.depends_on]}",
        "    for unit in result.spec.units}",
        "print(json.dumps({'elapsed': elapsed,",
        "    'questions': [question.model_dump() for question in result.questions],",
        "    'units': units,",
        "    'mismatches': [mismatch.model_dump() for mismatch in result.mismatches]},",
        "    ensure_ascii=False))",
    ]
)


def _run_child(
    args: list[str], *, what: str, limit: float, cwd: Path
) -> subprocess.CompletedProcess[str]:
    """자식 프로세스를 limit 초 안에 돌립니다. 시간이 지나면 실패합니다(결함 1·2·4의 증상).

    시간 초과 시 `subprocess.run`이 자식을 죽이고 기다리므로 프로세스가 남지 않습니다.
    """
    try:
        result: subprocess.CompletedProcess[str] | None = subprocess.run(
            args,
            cwd=cwd,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=limit,
        )
    except subprocess.TimeoutExpired:
        result = None
    if result is None:
        # except 블록 밖에서 실패시켜 TimeoutExpired 연쇄(자식 코드 전문)가 증상을 묻지 않게 합니다.
        pytest.fail(
            f"{what}이(가) {limit:g}초 안에 끝나지 않았습니다. "
            "위험 패턴에 실행 시간 상한이 없다는 결함입니다(A18).",
            pytrace=False,
        )
    return result


def _merge_scan_in_child(
    repo: Path, spec_file: str, *, timeout: float | None, limit: float, cwd: Path
) -> dict[str, object]:
    """저장소·명세 파일으로 자식 프로세스에서 `merge_scan(spec, repo, None)`을 돌립니다.

    timeout이 None이 아니면 자식이 `rf.scan.RULE_TIMEOUT_SECONDS`를 그 값으로 덮어쓴 뒤
    돌립니다(monkeypatch와 같은 효과). 결과는 elapsed·questions·units·mismatches입니다.
    """
    args = [sys.executable, "-c", _CHILD, str(repo), spec_file, str(timeout or 0)]
    result = _run_child(args, what="merge_scan", limit=limit, cwd=cwd)
    assert result.returncode == 0, f"자식 프로세스가 실패했습니다: {result.stderr[-500:]!r}"
    return _json_object(result.stdout)


def _run_cli(*args: str, limit: float, cwd: Path) -> subprocess.CompletedProcess[str]:
    """`[sys.executable, SCRIPT, *args]`를 limit 초 안에 돌립니다."""
    return _run_child([sys.executable, str(SCRIPT), *args], what="plan", limit=limit, cwd=cwd)


def _symptom(result: subprocess.CompletedProcess[str]) -> str:
    """실패 메시지에 싣는 실제 결과 요약: 종료 코드, stdout 길이, stderr의 끝부분."""
    return (
        f"종료 {result.returncode}, stdout {len(result.stdout)}자, stderr: {result.stderr[-300:]!r}"
    )


# ── 출력 읽기 ──


def _json_object(text: str) -> dict[str, object]:
    """JSON을 개체로 읽습니다. 읽히지 않으면 그대로 실패합니다."""
    document = json.loads(text)
    assert isinstance(document, dict), text
    return document


def _tables(value: object) -> list[dict[str, object]]:
    """개체의 목록 칸을 표 목록으로."""
    assert isinstance(value, list), value
    assert all(isinstance(item, dict) for item in value), value
    return value


def _number(value: object) -> float:
    assert isinstance(value, float), value
    return value


def _asked(questions: object) -> list[tuple[object, object]]:
    """질문 목록의 (code, unit)."""
    return [(question["code"], question["unit"]) for question in _tables(questions)]


def _messages(questions: object) -> list[str]:
    return [str(question["message"]) for question in _tables(questions)]


def _unit(document: Mapping[str, object], unit_id: str) -> Mapping[str, object]:
    units = document["units"]
    assert isinstance(units, dict), units
    unit = units[unit_id]
    assert isinstance(unit, dict), unit
    return unit


def _dependencies(unit: Mapping[str, object]) -> list[tuple[object, object, object]]:
    """단위의 의존 항목 (unit, via, range)."""
    return [
        (dependency["unit"], dependency["via"], dependency["range"])
        for dependency in _tables(unit["depends_on"])
    ]


def _notes(unit: Mapping[str, object]) -> list[str]:
    """단위의 의존 항목 note. <파일> 형식은 계약에 없어 앞부분만 비교합니다."""
    return [str(dependency["note"]) for dependency in _tables(unit["depends_on"])]


def _currents(document: Mapping[str, object]) -> dict[str, object]:
    units = document["units"]
    assert isinstance(units, dict), units
    return {str(unit_id): _unit(document, str(unit_id))["current"] for unit_id in units}


def _deps_of(result: ScanResult, unit_id: str) -> list[tuple[str, str, str | None]]:
    unit = next(unit for unit in result.spec.units if unit.id == unit_id)
    return [(dependency.unit, dependency.via, dependency.range) for dependency in unit.depends_on]


# ── 1. 위험 규칙에 시간 상한이 있고 rule-timeout 질문을 남깁니다 (A21) ──


def test_merge_scan_bounds_dangerous_rule_and_asks_rule_timeout(
    make_repo: MakeRepo, tmp_path: Path
) -> None:
    """결함 1·A21: ws/docs/slow.md(a 40개 + "!")에서 slow-rule이 시간을 넘기면 `merge_scan`은
    20초 안에 끝나고, 질문은 ws의 `rule-timeout` 하나(unit=ws, message에 규칙 이름과 파일)입니다.
    뒤따르는 정상 규칙(skill-ref)과 다른 단위는 계속 처리됩니다."""
    ws_files = {SLOW_FILE: _slow_text(SLOW_COUNT), "docs/x.md": MARKER}
    repo = _redos_repo(make_repo, ws_files)

    result = _merge_scan_in_child(
        repo.path,
        _spec_file(tmp_path),
        timeout=None,
        limit=MERGE_LIMIT_SECONDS,
        cwd=tmp_path,
    )

    assert _asked(result["questions"]) == [(RULE_TIMEOUT, "ws")]
    (message,) = _messages(result["questions"])
    assert SLOW_RULE in message, message
    # 단위 기준·저장소 기준·절대 경로 어느 형식이든 이 부분 문자열을 풉니다.
    assert SLOW_FILE in message, message
    assert _dependencies(_unit(result, "ws")) == [("shared", "implicit", None)]
    assert [note.startswith(f"rule:{FAST_RULE.name}") for note in _notes(_unit(result, "ws"))] == [
        True
    ]
    assert _dependencies(_unit(result, "other")) == [("shared", "implicit", None)]
    assert _dependencies(_unit(result, "shared")) == []
    assert _currents(result) == {"shared": "0.2.2", "ws": "0.6.0", "other": "1.0.0"}
    assert result["mismatches"] == []


# ── 2. 규칙당 최대 한 번의 대기 (A21) ──


def test_merge_scan_waits_at_most_once_for_a_rule_in_a_unit(
    make_repo: MakeRepo, tmp_path: Path
) -> None:
    """결함 2·A21: 위험한 파일이 3개여도 그 규칙은 첫 시간 초과 뒤 남은 파일에 적용하지
    않습니다. `RULE_TIMEOUT_SECONDS`를 0.2로 낮추면 총 소요는 세 번 기다린 약 0.6초가
    아니라 약 0.2초이고, 그 규칙·단위의 `rule-timeout` 질문은 하나입니다."""
    repo = _redos_repo(make_repo, {rel: _slow_text(SLOW_COUNT) for rel in THREE_SLOW_FILES})

    result = _merge_scan_in_child(
        repo.path,
        _spec_file(tmp_path),
        timeout=SHORT_TIMEOUT,
        limit=WAIT_LIMIT_SECONDS,
        cwd=tmp_path,
    )

    elapsed = _number(result["elapsed"])
    assert SHORT_TIMEOUT <= elapsed < 2 * SHORT_TIMEOUT, (
        f"한 번만 기다리면 약 {SHORT_TIMEOUT}초, 세 번 기다리면 약 {3 * SHORT_TIMEOUT}초입니다"
        f"(실측 {elapsed:.3f}초)"
    )
    assert _asked(result["questions"]) == [(RULE_TIMEOUT, "ws")]
    (message,) = _messages(result["questions"])
    assert SLOW_RULE in message, message
    assert any(rel in message for rel in THREE_SLOW_FILES), message


# ── 3. 대조: 정상 패턴은 그대로입니다 ──


def test_merge_scan_with_normal_rule_still_finds_dependency_without_rule_timeout(
    make_repo: MakeRepo,
) -> None:
    """대조(3번)·C8: 정상 패턴 규칙만 있으면 같은 저장소(위험한 파일 포함)에서 질문이
    없고 의존을 그대로 찾습니다."""
    ws_files = {SLOW_FILE: _slow_text(SLOW_COUNT), "docs/x.md": MARKER}
    repo = _redos_repo(make_repo, ws_files)
    spec = parse_spec(SPEC_TOML).model_copy(update={"implicit_rules": [FAST_RULE]})

    result = merge_scan(spec, repo.path, None)

    asked = [question.code for question in result.questions]
    assert RULE_TIMEOUT not in asked
    assert asked == []
    assert _deps_of(result, "ws") == [("shared", "implicit", None)]
    assert _deps_of(result, "other") == [("shared", "implicit", None)]
    assert _deps_of(result, "shared") == []


# ── 4. CLI plan도 제한 시간 안에 끝나고 종료 3입니다 (A21, C13 판정, C15) ──


def test_plan_cli_bounds_dangerous_rule_and_exits_3(make_repo: MakeRepo, tmp_path: Path) -> None:
    """결함 4·A21·C15: `plan --repo --spec`이 위험 규칙을 만나도 기본 상한 안에 끝나고,
    `rule-timeout`(unverified) 질문이 있으므로 종료 코드 3입니다. 트레이스백은 없습니다.
    태그를 달아 다른 질문(no-baseline)이 없게 했으므로 열린 질문은 이것 하나입니다."""
    ws_files = {SLOW_FILE: _slow_text(CLI_SLOW_COUNT), "docs/x.md": MARKER}
    repo = _redos_repo(make_repo, ws_files)
    repo.commit("c1")
    for unit_id, version in (("shared", "0.2.2"), ("ws", "0.6.0"), ("other", "1.0.0")):
        repo.tag(f"{unit_id}-v{version}")

    result = _run_cli(
        "plan",
        "--repo",
        str(repo.path),
        "--spec",
        _spec_file(tmp_path),
        limit=CLI_LIMIT_SECONDS,
        cwd=tmp_path,
    )

    assert "Traceback" not in result.stderr, _symptom(result)
    assert result.returncode == 3, _symptom(result)
    document = _json_object(result.stdout)
    assert document["verdict"] == "unverified"
    assert _asked(document["open_questions"]) == [(RULE_TIMEOUT, "ws")]


# ── 5. 대조: validate_spec의 invalid-pattern은 기존대로입니다 (A20, C5) ──


@pytest.mark.parametrize(
    "pattern",
    [r"(?P<unit>", r"[a-z-]+:[a-z-]+"],
    ids=["unclosed-group", "no-unit-group"],
)
def test_validate_spec_still_reports_invalid_pattern_for_broken_patterns(pattern: str) -> None:
    """대조(5번)·A20: 구문 오류 패턴과 `unit` 그룹이 없는 패턴은 기존대로 `invalid-pattern`
    error 하나입니다."""
    spec = _spec_with_rule(pattern)

    issues = [(issue.code, issue.severity) for issue in validate_spec(spec)]

    assert issues == [("invalid-pattern", "error")]


def test_validate_spec_accepts_dangerous_pattern_as_valid() -> None:
    """대조(5번)·A20: 위험 패턴은 문법도 맞고 `unit` 그룹도 있으므로 검증을 통과합니다.
    그래서 4번의 `plan`은 종료 2가 아니라 3이어야 합니다."""
    assert validate_spec(_spec_with_rule(SLOW_PATTERN)) == []


# ── 6. rule-timeout은 unverified 질문 코드입니다 (A22) ──


def test_rule_timeout_is_an_unverified_question_code() -> None:
    """결함 6·A22: `rule-timeout`이 `QuestionCode`와 `SEVERITY`에 있고 수준은 unverified입니다."""
    severity = {str(code): value for code, value in report.SEVERITY.items()}

    assert RULE_TIMEOUT in get_args(report.QuestionCode)
    assert severity.get(RULE_TIMEOUT) == "unverified"
