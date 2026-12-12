"""baseline 추정 결과의 plan.json·판정·렌더·미저장·결정성 인수 테스트 (설계서 A43·A44·A49, 행 11).

- A43·A49: `BaselineInference` 모델(`rf.planmodel` 정의, `rf.plan` 재export),
  `Plan.baseline_inferences`, 추정이 있을 때 `verdict` 최소 warn(종료 1) 및 더 높은 사유 우선,
  스키마 1 왕복·기존 키 순서 유지, `render`의 `- 판정:` 줄(경고 수에 추정 개수 합산)과
  계획표 아래 마크다운 표 `## 추정한 baseline`(열 `단위 | baseline | 근거`)·이스케이프·빈 목록 생략.
- A44: `to_toml`에 추정한 baseline 없음, 같은 입력 두 번 돌린 `dump_plan` 바이트 동일(결정성).

추정 규칙·ScanResult(A39~A41·A45·A48·A50)는 `tests/test_baseline_inference.py`에,
`SubprocessGit`과 CLI 시나리오(A42·A47)는 `tests/test_baseline_git.py`에 있습니다.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Literal, Protocol, runtime_checkable

import pytest
from rf import plan as plan_module
from rf import planmodel
from rf.errors import ReleaseFlowError
from rf.gitq import Git
from rf.plan import Plan, build_plan, dump_plan, exit_code, load_plan
from rf.render import render
from rf.scan import infer_spec, to_toml

HEAD_SHA = "f" * 40
_BASE_PLAN_KEYS = (
    "schema",
    "mode",
    "spec_source",
    "head",
    "verdict",
    "rows",
    "checks",
    "mismatches",
    "unchanged",
    "open_questions",
    "structure",
)
_MINIMAL_PLAN_DOC: dict[str, object] = {
    "schema": 1,
    "mode": "existing",
    "spec_source": "release-flow.toml",
    "head": HEAD_SHA,
    "verdict": "warn",
    "rows": [],
    "checks": [],
    "mismatches": [],
    "unchanged": [],
    "open_questions": [],
    "structure": None,
}
_INFERENCE_TAG: dict[str, object] = {
    "unit": "shared",
    "baseline": "shared-v0.2.2",
    "source": "tag",
    "evidence": "태그 shared-v0.2.2 (가장 높은 버전)",
}
_INFERENCE_COMMIT: dict[str, object] = {
    "unit": "app",
    "baseline": "a" * 40,
    "source": "version-commit",
    "evidence": f"버전 키를 0.2.0으로 정한 커밋 {'a' * 7}",
}


@runtime_checkable
class _InferenceLike(Protocol):
    unit: str
    baseline: str
    source: Literal["tag", "version-commit"]
    evidence: str


@runtime_checkable
class _PlanWithInferences(Protocol):
    baseline_inferences: Sequence[_InferenceLike]


class FakeGit:
    """A42를 포함한 최소 가짜 Git."""

    def __init__(
        self,
        *,
        tags: Sequence[str] = (),
        existing_revs: Sequence[str] | None = None,
        blobs: Mapping[tuple[str, str], str] | None = None,
        commits: Mapping[str, Sequence[str]] | None = None,
    ) -> None:
        self._tags = sorted(tags)
        self._explicit_revs = None if existing_revs is None else set(existing_revs)
        self._blobs = dict(blobs or {})
        self._commits = {path: list(shas) for path, shas in (commits or {}).items()}

    def head(self) -> str:
        return HEAD_SHA

    def tags(self) -> list[str]:
        return list(self._tags)

    def rev_exists(self, rev: str) -> bool:
        if self._explicit_revs is not None:
            return rev == "HEAD" or rev in self._explicit_revs
        known = {"HEAD", *self._tags}
        known.update(r for r, _ in self._blobs)
        for shas in self._commits.values():
            known.update(shas)
        return rev in known

    def changed_files(self, base: str, path: str) -> list[str]:
        return []

    def show(self, rev: str, file: str) -> str | None:
        return self._blobs.get((rev, file))

    def has_path(self, rev: str, path: str) -> bool:
        return True

    def file_commits(self, path: str, limit: int) -> list[str]:
        return self._commits.get(path, [])[:limit]

    def is_shallow(self) -> bool:
        return False


def _git(fake: FakeGit) -> Git:
    git: Git = fake
    return git


def _sha(n: int) -> str:
    return f"{n:040x}"


def _pkg(name: str, version: str) -> str:
    return json.dumps({"name": name, "version": version}, indent=2) + "\n"


def _repo(root: Path, files: Mapping[str, str]) -> Path:
    repo = root / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    for rel, text in files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return repo


def _unit_toml(unit_id: str, *, baseline: str | None = None, depends_on: Sequence[str] = ()) -> str:
    lines = ["\n[[units]]", f'id = "{unit_id}"', f'path = "{unit_id}"']
    lines += ["  [units.version]", '  file = "package.json"']
    if baseline is not None:
        lines.append(f'  baseline = "{baseline}"')
    for provider in depends_on:
        lines.append(f'  [[units.depends_on]]\n  unit = "{provider}"\n  via = "implicit"')
    return "\n".join(lines)


def _spec_toml(*units: str) -> str:
    return 'schema = 1\n\n[project]\nname = "repo"\n' + "\n".join(units) + "\n"


def _inferences(plan: Plan) -> list[_InferenceLike]:
    assert isinstance(plan, _PlanWithInferences), "Plan에 baseline_inferences 필드가 없습니다"
    return list(plan.baseline_inferences)


def _single_inferred_plan(tmp_path: Path) -> Plan:
    """단위 a 하나가 버전 커밋(c2)으로 baseline을 추정하고 변경은 없는 저장소의 계획."""
    c1, c2 = _sha(1), _sha(2)
    fake = FakeGit(
        commits={"a/package.json": [c2, c1]},
        blobs={
            (c2, "a/package.json"): _pkg("a", "0.2.0"),
            (c1, "a/package.json"): _pkg("a", "0.1.0"),
        },
    )
    repo = _repo(tmp_path, {"a/package.json": _pkg("a", "0.2.0")})
    return build_plan(repo, _spec_toml(_unit_toml("a")), "release-flow.toml", None, _git(fake))


# ── A43. 모델·판정·직렬화·렌더 ──


def test_a43_baseline_inference_model_is_exported_from_planmodel_and_plan() -> None:
    """A43·A12: `BaselineInference`는 `rf.planmodel`에 정의되고 `rf.plan`이 다시 내보냅니다."""
    model_cls = getattr(planmodel, "BaselineInference", None)
    reexported = getattr(plan_module, "BaselineInference", None)
    assert model_cls is not None, "rf.planmodel에 BaselineInference가 없습니다"
    assert reexported is model_cls, "rf.plan이 BaselineInference를 다시 내보내지 않습니다"


def test_a43_inference_makes_verdict_at_least_warn_without_other_issues(tmp_path: Path) -> None:
    """A43: 추정이 있으면 다른 경고·변경·질문이 전혀 없어도 verdict가 warn(종료 1)입니다.
    추정만으로 unverified나 block이 되지는 않습니다."""
    plan = _single_inferred_plan(tmp_path)

    assert (plan.verdict, exit_code(plan)) == ("warn", 1)
    assert len(_inferences(plan)) == 1
    assert (plan.rows, plan.mismatches, plan.open_questions) == ([], [], [])
    assert all(check.result == "pass" for check in plan.checks)


@pytest.mark.parametrize(
    ("extra_unit", "expected_verdict", "expected_code"),
    [
        (_unit_toml("b", baseline="no-such-rev"), "unverified", 3),
        (_unit_toml("b", depends_on=["a"]), "block", 4),
    ],
    ids=["unverified-wins", "block-wins"],
)
def test_a43_higher_verdict_wins_over_inference_warn(
    tmp_path: Path, extra_unit: str, expected_verdict: str, expected_code: int
) -> None:
    """A43: 다른 더 높은 사유(unverified·block)가 있으면 그 사유가 우선합니다."""
    is_cycle = expected_verdict == "block"
    a_unit = _unit_toml("a", depends_on=["b"] if is_cycle else ())
    spec = _spec_toml(a_unit, extra_unit)
    repo = _repo(
        tmp_path, {"a/package.json": _pkg("a", "0.2.0"), "b/package.json": _pkg("b", "1.0.0")}
    )
    fake = FakeGit(
        tags=["a-v0.1.0", "b-v1.0.0"] if is_cycle else ["a-v0.1.0"],
        existing_revs=["a-v0.1.0", "b-v1.0.0"] if is_cycle else ["a-v0.1.0"],
        blobs={
            ("a-v0.1.0", "a/package.json"): _pkg("a", "0.1.0"),
            ("b-v1.0.0", "b/package.json"): _pkg("b", "1.0.0"),
        },
    )

    plan = build_plan(repo, spec, "release-flow.toml", None, _git(fake))

    assert (plan.verdict, exit_code(plan)) == (expected_verdict, expected_code)
    assert [inf.unit for inf in _inferences(plan)] == ["a"]


def test_a43_plan_without_inferences_keeps_schema_1_key_order_and_empty_list(
    tmp_path: Path,
) -> None:
    """A43: 추정이 없는 plan은 필드가 빈 목록이고, 직렬화한 plan.json의 기존 키·순서는
    그대로이며 새 키 `baseline_inferences`만 추가됩니다. 스키마 1로 다시 읽힙니다."""
    fake = FakeGit(tags=["a-v0.2.0"], blobs={("a-v0.2.0", "a/package.json"): _pkg("a", "0.2.0")})
    repo = _repo(tmp_path, {"a/package.json": _pkg("a", "0.2.0")})
    plan = build_plan(repo, _spec_toml(_unit_toml("a")), "release-flow.toml", None, _git(fake))

    text = dump_plan(plan)
    document = json.loads(text)

    assert document["schema"] == 1
    assert "baseline_inferences" in document, f"baseline_inferences 키 없음: {list(document)}"
    assert document["baseline_inferences"] == []
    keys = list(document)
    assert [k for k in keys if k in _BASE_PLAN_KEYS] == list(_BASE_PLAN_KEYS)
    assert set(keys) == {*_BASE_PLAN_KEYS, "baseline_inferences"}
    assert load_plan(text) == plan


def test_a43_plan_with_inferences_round_trips_and_validates_schema_1(tmp_path: Path) -> None:
    """A43: 추정이 든 plan.json이 스키마 1로 왕복하고, 잘못된 source나 알 수 없는 키는 거절합니다."""
    plan = _single_inferred_plan(tmp_path)
    assert len(_inferences(plan)) == 1

    text = dump_plan(plan)
    assert json.loads(text)["schema"] == 1
    assert load_plan(text) == plan

    for bad_item in (
        {**_INFERENCE_TAG, "source": "guess"},
        {**_INFERENCE_TAG, "extra": 1},
    ):
        with pytest.raises(ReleaseFlowError):
            load_plan(json.dumps({**_MINIMAL_PLAN_DOC, "baseline_inferences": [bad_item]}))


def test_a43_load_plan_defaults_missing_baseline_inferences_to_empty_list() -> None:
    """A43: `baseline_inferences` 키가 없는 기존 스키마 1 plan.json도 읽히고 빈 목록입니다."""
    plan = load_plan(json.dumps(_MINIMAL_PLAN_DOC))

    assert _inferences(plan) == []


@pytest.mark.parametrize(
    ("inferences", "expected_line"),
    [
        ([_INFERENCE_TAG], "- 판정: 경고 1"),
        ([_INFERENCE_TAG, _INFERENCE_COMMIT], "- 판정: 경고 2"),
    ],
    ids=["one-inference", "two-inferences"],
)
def test_a49_render_verdict_line_counts_baseline_inferences_alone(
    inferences: list[dict[str, object]], expected_line: str
) -> None:
    """A49: `baseline_inferences`만 있고 다른 경고가 없는 plan을 `render`하면
    `- 판정:` 줄이 `경고 N`이고 `verdict == "warn"`과 일치합니다."""
    plan = load_plan(json.dumps({**_MINIMAL_PLAN_DOC, "baseline_inferences": inferences}))

    assert plan.verdict == "warn"
    assert expected_line in render(plan).splitlines()


def test_a49_render_verdict_line_adds_inferences_to_existing_warnings() -> None:
    """A49: `- 판정:` 줄의 경고 수는 추정 개수 + 기존 경고 수(warn check + mismatch + warn 질문)입니다."""
    doc: dict[str, object] = {
        **_MINIMAL_PLAN_DOC,
        "verdict": "block",
        "checks": [
            {"name": "provider-first", "result": "block", "target": "a, b", "detail": "a → b → a"},
            {"name": "one-commit-one-unit", "result": "warn", "target": None, "detail": "포함"},
        ],
        "mismatches": [
            {"unit": "shared", "field": "version.current", "authored": "0.0.9", "scanned": "0.2.2"}
        ],
        "open_questions": [
            {"code": "no-baseline", "unit": "nob", "message": "없음"},
            {"code": "no-spec", "unit": None, "message": "명세 없음"},
        ],
        "baseline_inferences": [_INFERENCE_TAG, _INFERENCE_COMMIT],
    }
    plan = load_plan(json.dumps(doc))

    # 차단 1 · 확인 못 함 1(no-baseline) · 경고 5(warn check 1 + mismatch 1 + no-spec 1 + 추정 2)
    assert "- 판정: 차단 1 · 확인 못 함 1 · 경고 5" in render(plan).splitlines()


def test_a49_render_verdict_line_matches_build_plan_warn_verdict(tmp_path: Path) -> None:
    """A49: `build_plan`이 추정 1건만으로 `verdict == "warn"`을 만든 plan을 `render`하면
    `- 판정: 경고 1`이 나옵니다."""
    plan = _single_inferred_plan(tmp_path)

    assert plan.verdict == "warn"
    assert len(_inferences(plan)) == 1
    assert "- 판정: 경고 1" in render(plan).splitlines()


def test_a43_render_shows_inferred_baseline_section_below_tables() -> None:
    """A43·A49: `render`는 계획표 아래 마크다운 표 `## 추정한 baseline`(열 `단위 | baseline | 근거`)을
    냅니다."""
    plan = load_plan(
        json.dumps(
            {**_MINIMAL_PLAN_DOC, "baseline_inferences": [_INFERENCE_TAG, _INFERENCE_COMMIT]}
        )
    )

    output = render(plan)
    lines = output.splitlines()

    assert "## 추정한 baseline" in lines
    section_idx = lines.index("## 추정한 baseline")
    for table_heading in ("## 작업 분해", "## 버전", "## 정합성 검사"):
        assert lines.index(table_heading) < section_idx
    assert lines[section_idx + 1 : section_idx + 5] == [
        "| 단위 | baseline | 근거 |",
        "|---|---|---|",
        f"| {_INFERENCE_TAG['unit']} | {_INFERENCE_TAG['baseline']} | {_INFERENCE_TAG['evidence']} |",
        f"| {_INFERENCE_COMMIT['unit']} | {_INFERENCE_COMMIT['baseline']} | {_INFERENCE_COMMIT['evidence']} |",
    ]
    assert "- 판정: 경고 2" in lines
    assert output.endswith("\n") and not output.endswith("\n\n")


def test_a43_render_escapes_pipe_and_newline_in_inference_evidence() -> None:
    """A43·A49·C14: 추정한 baseline 표 값의 `|`는 `\\|`로, 개행은 공백으로 이스케이프합니다."""
    tricky = {
        **_INFERENCE_TAG,
        "baseline": "tag|v1\nline",
        "evidence": "태그 a|b\n둘째 줄",
    }
    plan = load_plan(json.dumps({**_MINIMAL_PLAN_DOC, "baseline_inferences": [tricky]}))

    lines = render(plan).splitlines()
    section_idx = lines.index("## 추정한 baseline")

    assert lines[section_idx + 1 : section_idx + 4] == [
        "| 단위 | baseline | 근거 |",
        "|---|---|---|",
        "| shared | tag\\|v1 line | 태그 a\\|b 둘째 줄 |",
    ]


def test_a43_render_omits_inferred_baseline_section_when_empty() -> None:
    """A43·A49 대조: 추정이 없는 plan의 render 출력에는 「추정한 baseline」 절이 없고
    `- 판정: 통과`입니다."""
    plan = load_plan(json.dumps({**_MINIMAL_PLAN_DOC, "verdict": "pass"}))

    output = render(plan)
    assert "추정한 baseline" not in output
    assert "| 단위 | baseline | 근거 |" not in output
    assert "- 판정: 통과" in output.splitlines()


# ── A44. 저장하지 않음과 결정성 ──


def test_a44_to_toml_of_inferred_spec_never_contains_inferred_baseline(tmp_path: Path) -> None:
    """A44 대조: `infer_spec` + `to_toml` 출력에는 baseline이 들어가지 않습니다."""
    repo = _repo(tmp_path, {"a/package.json": _pkg("a", "0.2.0")})
    spec, _ = infer_spec(repo)
    assert spec is not None

    assert "baseline" not in to_toml(spec)


def test_a44_dump_plan_with_inferred_baselines_is_byte_identical_across_runs(
    tmp_path: Path,
) -> None:
    """A44 결정성: 태그 추정 단위와 커밋 추정 단위가 함께 있는 입력을 두 번 돌려도
    `dump_plan` 출력이 바이트 단위로 같습니다."""
    repo = _repo(
        tmp_path,
        {"z/package.json": _pkg("z", "0.3.0"), "a/package.json": _pkg("a", "0.2.0")},
    )
    spec = _spec_toml(_unit_toml("z"), _unit_toml("a"))
    c1, c2 = _sha(1), _sha(2)
    fake = FakeGit(
        tags=["z-v0.2.0"],
        commits={"a/package.json": [c2, c1]},
        blobs={
            ("z-v0.2.0", "z/package.json"): _pkg("z", "0.2.0"),
            (c2, "a/package.json"): _pkg("a", "0.2.0"),
            (c1, "a/package.json"): _pkg("a", "0.1.0"),
        },
    )

    first_plan = build_plan(repo, spec, "release-flow.toml", None, _git(fake))
    second_plan = build_plan(repo, spec, "release-flow.toml", None, _git(fake))

    assert len(_inferences(first_plan)) == 2
    assert dump_plan(first_plan) == dump_plan(second_plan)
