"""baseline 추정 우선순위·태그·커밋 이력·실패 이유·ScanResult 인수 테스트
(설계서 A39~A41·A45·A48·A50, 행 11).

가짜 `Git`(Protocol 구현)을 주입해 공개 계약(`build_plan`, `merge_scan`, `exit_code`)으로
A39·A40·A41·A45·A48·A50을 검증합니다. `Plan.baseline_inferences` 직렬화·`verdict`·`render`·
`to_toml`·결정성(A43·A44·A49)은 `tests/test_baseline_plan_render.py`에, `SubprocessGit`과
CLI 시나리오(A42·A47)는 `tests/test_baseline_git.py`에 있습니다.

구현 전(RED)에도 `mypy --strict`가 통과하도록 아직 모델에 없는 `baseline_inferences`·
`inferred_baselines`는 `@runtime_checkable` 프로토콜로 좁혀 읽습니다. 구현 뒤에는 수정 없이
그대로 통과합니다.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Literal, Protocol, runtime_checkable

import pytest
from rf.gitq import Git
from rf.plan import Plan, build_plan, exit_code
from rf.scan import ScanResult, merge_scan
from rf.spec import Project, Spec, Unit, VersionSpec

HEAD_SHA = "f" * 40
_LIMIT = 100
_NO_BASELINE_PREFIX_FMT = (
    "{unit}에 baseline이 없어 변경을 비교할 수 없습니다 "
    "(태그가 없고 버전을 정한 커밋도 찾지 못했습니다: "
)


@runtime_checkable
class _InferenceLike(Protocol):
    unit: str
    baseline: str
    source: Literal["tag", "version-commit"]
    evidence: str


@runtime_checkable
class _PlanWithInferences(Protocol):
    baseline_inferences: Sequence[_InferenceLike]


@runtime_checkable
class _ScanResultWithInferences(Protocol):
    inferred_baselines: Sequence[_InferenceLike]


class FakeGit:
    """A42를 포함한 Git 프로토콜 가짜 구현. 호출 내역(`commit_queries`)을 기록합니다."""

    def __init__(
        self,
        *,
        tags: Sequence[str] = (),
        existing_revs: Sequence[str] | None = None,
        changes: Mapping[str, Sequence[str]] | None = None,
        blobs: Mapping[tuple[str, str], str] | None = None,
        commits: Mapping[str, Sequence[str]] | None = None,
        shallow: bool = False,
    ) -> None:
        self._tags = sorted(tags)
        self._explicit_revs = None if existing_revs is None else set(existing_revs)
        self._changes = {base: sorted(files) for base, files in (changes or {}).items()}
        self._blobs = dict(blobs or {})
        self._commits = {path: list(shas) for path, shas in (commits or {}).items()}
        self._shallow = shallow
        self.commit_queries: list[tuple[str, int]] = []

    def head(self) -> str:
        return HEAD_SHA

    def tags(self) -> list[str]:
        return list(self._tags)

    def rev_exists(self, rev: str) -> bool:
        if self._explicit_revs is not None:
            return rev == "HEAD" or rev in self._explicit_revs
        known = {"HEAD", *self._tags, *self._changes}
        known.update(r for r, _ in self._blobs)
        for shas in self._commits.values():
            known.update(shas)
        return rev in known

    def changed_files(self, base: str, path: str) -> list[str]:
        files = self._changes.get(base, [])
        if path == ".":
            return list(files)
        prefix = path.rstrip("/") + "/"
        return [file for file in files if file.startswith(prefix)]

    def show(self, rev: str, file: str) -> str | None:
        return self._blobs.get((rev, file))

    def has_path(self, rev: str, path: str) -> bool:
        return True

    def file_commits(self, path: str, limit: int) -> list[str]:
        self.commit_queries.append((path, limit))
        return self._commits.get(path, [])[:limit]

    def is_shallow(self) -> bool:
        return self._shallow


def _git(fake: FakeGit) -> Git:
    git: Git = fake
    return git


# ── 입력·단언 도우미 ──


def _sha(n: int) -> str:
    """결정적인 40자 16진 커밋 sha."""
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


def _unit_toml(
    unit_id: str,
    path: str | None = None,
    *,
    file: str = "package.json",
    baseline: str | None = None,
) -> str:
    unit_path = unit_id if path is None else path
    lines = ["\n[[units]]", f'id = "{unit_id}"', f'path = "{unit_path}"']
    lines += ["  [units.version]", f'  file = "{file}"']
    if baseline is not None:
        lines.append(f'  baseline = "{baseline}"')
    return "\n".join(lines)


def _spec_toml(*units: str, tag_format: str | None = None) -> str:
    head = 'schema = 1\n\n[project]\nname = "repo"\n'
    if tag_format is not None:
        head += f'\n[conventions]\ntag_format = "{tag_format}"\n'
    return head + "\n".join(units) + "\n"


def _inferences(plan: Plan) -> list[_InferenceLike]:
    """`Plan.baseline_inferences` 필드가 있는지 확인하고 항목 목록을 돌려줍니다."""
    assert isinstance(plan, _PlanWithInferences), "Plan에 baseline_inferences 필드가 없습니다"
    return list(plan.baseline_inferences)


def _scan_inferences(result: ScanResult) -> list[_InferenceLike]:
    """`ScanResult.inferred_baselines` 필드가 있는지 확인하고 항목 목록을 돌려줍니다."""
    assert isinstance(result, _ScanResultWithInferences), (
        "ScanResult에 inferred_baselines 필드가 없습니다"
    )
    return list(result.inferred_baselines)


def _no_baseline_message(plan: Plan, unit_id: str) -> str:
    found = [
        q.message for q in plan.open_questions if q.code == "no-baseline" and q.unit == unit_id
    ]
    assert len(found) == 1, (
        f"{unit_id}의 no-baseline 질문이 1건이어야 합니다: {plan.open_questions}"
    )
    return found[0]


def _extract_a45_reason(message: str, unit_id: str) -> str:
    """A45 메시지 틀을 검증하고 `{이유}` 부분을 돌려줍니다."""
    prefix = _NO_BASELINE_PREFIX_FMT.format(unit=unit_id)
    assert message.startswith(prefix), message
    assert message.endswith(")"), message
    reason = message.removeprefix(prefix).removesuffix(")")
    assert reason.strip() != "", message
    return reason


def _build_single(
    tmp_path: Path,
    *,
    unit_id: str = "a",
    path: str | None = None,
    current: str = "0.3.0",
    baseline: str | None = None,
    tag_format: str | None = None,
    git: FakeGit | None = None,
) -> Plan:
    unit_path = unit_id if path is None else path
    rel_manifest = "package.json" if unit_path == "." else f"{unit_path}/package.json"
    repo = _repo(tmp_path, {rel_manifest: _pkg(unit_id, current)})
    spec = _spec_toml(_unit_toml(unit_id, unit_path, baseline=baseline), tag_format=tag_format)
    return build_plan(repo, spec, "release-flow.toml", None, None if git is None else _git(git))


def _history_git(
    versions_oldest_first: Sequence[str | None],
    *,
    manifest_path: str = "a/package.json",
    changes: Mapping[str, Sequence[str]] | None = None,
    shallow: bool = False,
) -> tuple[FakeGit, list[str]]:
    """오래된 것부터 버전(또는 raw JSON / None) 이력을 가진 FakeGit과 sha 목록(오래된 것부터)."""
    shas = [_sha(index + 1) for index in range(len(versions_oldest_first))]
    blobs: dict[tuple[str, str], str] = {}
    for sha, ver in zip(shas, versions_oldest_first, strict=True):
        if ver is None:
            continue
        blobs[(sha, manifest_path)] = ver if ver.startswith("{") else _pkg("a", ver)
    fake = FakeGit(
        commits={manifest_path: list(reversed(shas))},
        blobs=blobs,
        changes=changes,
        shallow=shallow,
    )
    return fake, shas


# ── A39. 우선순위: 현재 버전 태그 > 존재하는 저작 baseline > 추정 ──


def test_a39_current_version_tag_does_not_infer(tmp_path: Path) -> None:
    """A39 ①: 현재 버전 태그가 있으면 추정하지 않고(`baseline_inferences` 빈 목록) 통과합니다."""
    c1, c2 = _sha(1), _sha(2)
    fake = FakeGit(
        tags=["a-v0.1.0", "a-v0.2.0"],
        commits={"a/package.json": [c2, c1]},
        blobs={
            ("a-v0.2.0", "a/package.json"): _pkg("a", "0.2.0"),
            (c2, "a/package.json"): _pkg("a", "0.2.0"),
            (c1, "a/package.json"): _pkg("a", "0.1.0"),
        },
    )

    plan = _build_single(tmp_path, current="0.2.0", git=fake)

    assert fake.commit_queries == []
    assert (plan.verdict, exit_code(plan)) == ("pass", 0)
    assert _inferences(plan) == []


def test_a39_existing_authored_baseline_takes_precedence_over_inference(tmp_path: Path) -> None:
    """A39 ②: 저작 baseline이 있고 rev가 존재하면 이전 태그·커밋 이력보다 우선하고 추정하지 않습니다."""
    authored = _sha(1)
    fake = FakeGit(
        tags=["a-v0.2.0"],
        existing_revs=[authored, "a-v0.2.0"],
        commits={"a/package.json": [_sha(2), authored]},
        blobs={(authored, "a/package.json"): _pkg("a", "0.1.0")},
        changes={authored: ["a/index.js"]},
    )

    plan = _build_single(tmp_path, current="0.3.0", baseline=authored, git=fake)

    assert fake.commit_queries == []
    assert [(row.id, row.from_version, row.to_version) for row in plan.rows] == [
        ("a", "0.1.0", "0.3.0")
    ]
    assert _inferences(plan) == []


def test_a39_missing_authored_baseline_rev_does_not_fall_back_to_inference(tmp_path: Path) -> None:
    """A39: 저작 baseline이 적혀 있는데 rev가 없으면 태그·이력이 있어도 추정하지 않고 no-baseline입니다."""
    c1, c2 = _sha(1), _sha(2)
    fake = FakeGit(
        tags=["a-v0.2.0"],
        existing_revs=["a-v0.2.0", c1, c2],
        commits={"a/package.json": [c2, c1]},
        blobs={
            (c2, "a/package.json"): _pkg("a", "0.3.0"),
            (c1, "a/package.json"): _pkg("a", "0.2.0"),
        },
    )

    plan = _build_single(tmp_path, current="0.3.0", baseline="missing-rev", git=fake)

    assert fake.commit_queries == []
    assert [(q.code, q.unit) for q in plan.open_questions] == [("no-baseline", "a")]
    assert (plan.verdict, exit_code(plan)) == ("unverified", 3)
    assert _inferences(plan) == []


def test_a39_git_none_does_not_infer(tmp_path: Path) -> None:
    """A39: `git`이 None이면 추정하지 않습니다. `merge_scan(..., git=None)`은 저작 baseline을 유지합니다."""
    plan = _build_single(tmp_path, current="0.3.0", git=None)
    assert "git-unavailable" in {q.code for q in plan.open_questions}

    repo = _repo(tmp_path / "m", {"a/package.json": _pkg("a", "0.3.0")})
    spec = Spec(
        project=Project(name="repo"),
        units=[Unit(id="a", path="a", version=VersionSpec(file="package.json", baseline="keep"))],
    )
    assert merge_scan(spec, repo, None).spec.units[0].version.baseline == "keep"
    assert _inferences(plan) == []


# ── A40. 추정 ③a: 가장 최근 태그 ──


@pytest.mark.parametrize(
    ("current", "expected_tag"),
    [("0.3.0", "a-v0.2.0"), ("0.1.5", "a-v0.1.0")],
    ids=["below-0.3.0", "between-0.1.0-and-0.2.0"],
)
def test_a40_picks_highest_tag_at_or_below_current_version(
    tmp_path: Path, current: str, expected_tag: str
) -> None:
    """A40: 태그 a-v0.1.0·a-v0.2.0에서 현재 0.3.0 → a-v0.2.0, 현재 0.1.5 → a-v0.1.0."""
    fake = FakeGit(
        tags=["a-v0.1.0", "a-v0.2.0"],
        blobs={
            ("a-v0.1.0", "a/package.json"): _pkg("a", "0.1.0"),
            ("a-v0.2.0", "a/package.json"): _pkg("a", "0.2.0"),
        },
        changes={expected_tag: ["a/src.js"]},
    )

    plan = _build_single(tmp_path, current=current, git=fake)

    (inf,) = _inferences(plan)
    assert (inf.unit, inf.baseline, inf.source) == ("a", expected_tag, "tag")
    assert expected_tag in inf.evidence
    assert [row.id for row in plan.rows] == ["a"]
    assert plan.rows[0].changed_files == ["src.js"]


@pytest.mark.parametrize(
    ("tags", "current", "expected"),
    [
        (["a-v0.2.0", "a-v0.10.0"], "0.11.0", "a-v0.10.0"),
        (["a-v0.2.0rc1", "a-v0.2.0"], "0.3.0", "a-v0.2.0"),
        (["a-v0.1.0", "a-v0.2.0rc1"], "0.2.0", "a-v0.2.0rc1"),
    ],
    ids=["minor-10-over-2", "final-over-rc", "rc-below-final"],
)
def test_a40_compares_tag_versions_by_pep440_not_lexicographic_order(
    tmp_path: Path, tags: list[str], current: str, expected: str
) -> None:
    """A40: 문자열 순서가 아니라 PEP 440 버전으로 가장 높은 태그를 고릅니다."""
    fake = FakeGit(tags=tags, blobs={(expected, "a/package.json"): _pkg("a", "0.1.0")})

    plan = _build_single(tmp_path, current=current, git=fake)

    (inf,) = _inferences(plan)
    assert (inf.baseline, inf.source) == (expected, "tag")


def test_a40_ignores_tags_above_current_and_non_pep440_tags(tmp_path: Path) -> None:
    """A40: 현재보다 높은 버전 태그와 PEP 440이 아닌 태그는 무시합니다."""
    fake = FakeGit(
        tags=["a-v0.1.0", "a-v0.9.0", "a-vnot-a-version", "a-vlatest"],
        blobs={("a-v0.1.0", "a/package.json"): _pkg("a", "0.1.0")},
    )
    plan = _build_single(tmp_path, current="0.3.0", git=fake)
    assert [(i.baseline, i.source) for i in _inferences(plan)] == [("a-v0.1.0", "tag")]

    only_invalid = FakeGit(tags=["a-v0.9.0", "a-vnot-a-version"])
    failed = _build_single(tmp_path / "only", current="0.3.0", git=only_invalid)
    _extract_a45_reason(_no_baseline_message(failed, "a"), "a")
    assert _inferences(failed) == []


def test_a40_supports_version_before_id_in_tag_format(tmp_path: Path) -> None:
    """A40: `tag_format`이 `v{version}-{id}`처럼 `{version}`이 앞에 와도 동작합니다."""
    fake = FakeGit(
        tags=["v0.1.0-a", "v0.2.0-a", "v0.2.5-b"],
        blobs={("v0.2.0-a", "a/package.json"): _pkg("a", "0.2.0")},
    )

    plan = _build_single(tmp_path, current="0.3.0", tag_format="v{version}-{id}", git=fake)

    (inf,) = _inferences(plan)
    assert (inf.unit, inf.baseline, inf.source) == ("a", "v0.2.0-a", "tag")


@pytest.mark.parametrize(
    ("tags", "current", "expected"),
    [
        (["a-v0.2", "a-v0.2.0"], "0.3.0", "a-v0.2.0"),
        (["a-v1.0", "a-v1.0.0"], "2.0.0", "a-v1.0.0"),
    ],
    ids=["two-vs-three-segment", "one-zero-vs-one-zero-zero"],
)
def test_a40_tie_breaks_equal_pep440_versions_by_last_tag_string_ascending(
    tmp_path: Path, tags: list[str], current: str, expected: str
) -> None:
    """A40: PEP 440 버전이 같은 태그가 둘이면 태그 문자열 오름차순 마지막을 고릅니다."""
    fake = FakeGit(tags=tags, blobs={(expected, "a/package.json"): _pkg("a", "0.2.0")})

    plan = _build_single(tmp_path, current=current, git=fake)

    (inf,) = _inferences(plan)
    assert (inf.baseline, inf.source) == (expected, "tag")


def test_a40_never_uses_other_units_tags(tmp_path: Path) -> None:
    """A40: 다른 단위의 태그는 쓰지 않습니다."""
    fake = FakeGit(tags=["b-v0.2.0", "aa-v0.2.0", "my-a-v0.2.0"])

    plan = _build_single(tmp_path, current="0.3.0", git=fake)

    _extract_a45_reason(_no_baseline_message(plan, "a"), "a")
    assert _inferences(plan) == []


@pytest.mark.parametrize(
    ("unit_id", "tag_format", "tags", "expected"),
    [
        ("a.b", "{id}-v{version}", ["axb-v0.2.0", "a.b-v0.1.0"], "a.b-v0.1.0"),
        ("a", "{id}+[v{version}]", ["aa[v0.2.0]", "a+[v0.1.0]"], "a+[v0.1.0]"),
    ],
    ids=["dot-in-id", "brackets-and-plus-in-format"],
)
def test_a40_treats_regex_metacharacters_in_id_and_tag_format_literally(
    tmp_path: Path, unit_id: str, tag_format: str, tags: list[str], expected: str
) -> None:
    """A40: 정규식 메타문자(`.·+·[·]`)가 든 id·tag_format도 리터럴로 비교해 안전합니다."""
    manifest = f"{unit_id}/package.json"
    fake = FakeGit(tags=tags, blobs={(expected, manifest): _pkg(unit_id, "0.1.0")})

    plan = _build_single(
        tmp_path, unit_id=unit_id, current="0.3.0", tag_format=tag_format, git=fake
    )

    (inf,) = _inferences(plan)
    assert (inf.baseline, inf.source) == (expected, "tag")


def test_a40_tag_inference_does_not_consult_file_commits(tmp_path: Path) -> None:
    """A41: ③a(태그)가 값을 내면 ③b(`file_commits`)는 보지 않습니다."""
    c1, c2 = _sha(1), _sha(2)
    fake = FakeGit(
        tags=["a-v0.1.0"],
        commits={"a/package.json": [c2, c1]},
        blobs={
            ("a-v0.1.0", "a/package.json"): _pkg("a", "0.1.0"),
            (c2, "a/package.json"): _pkg("a", "0.2.0"),
            (c1, "a/package.json"): _pkg("a", "0.1.0"),
        },
    )

    plan = _build_single(tmp_path, current="0.2.0", git=fake)

    (inf,) = _inferences(plan)
    assert (inf.baseline, inf.source) == ("a-v0.1.0", "tag")
    assert fake.commit_queries == []


# ── A41 & A45. 추정 ③b: 버전을 정한 커밋과 실패 이유 ──


def test_a41_picks_commit_where_current_version_was_set(tmp_path: Path) -> None:
    """A41: 이력 0.1.0(c1) → 0.2.0(c2) → 같은 0.2.0으로 c3·c4이면 baseline은 c2입니다."""
    fake, shas = _history_git(["0.1.0", "0.2.0", "0.2.0", "0.2.0"])
    c2 = shas[1]
    fake._changes[c2] = ["a/app.js"]

    plan = _build_single(tmp_path, current="0.2.0", git=fake)

    (inf,) = _inferences(plan)
    assert (inf.unit, inf.baseline, inf.source) == ("a", c2, "version-commit")
    assert "0.2.0" in inf.evidence and c2[:7] in inf.evidence
    assert [(row.id, row.changed_files) for row in plan.rows] == [("a", ["app.js"])]


@pytest.mark.parametrize("count", [1, 3, 99], ids=["one", "three", "ninety-nine"])
def test_a41_picks_oldest_commit_when_all_history_under_limit_matches(
    tmp_path: Path, count: int
) -> None:
    """A41·A48: 이력이 모두 같은 버전이고 99개 이하(limit 100 미만)이면 가장 오래된 커밋입니다."""
    fake, shas = _history_git(["0.2.0"] * count)

    plan = _build_single(tmp_path, current="0.2.0", git=fake)

    (inf,) = _inferences(plan)
    assert (inf.baseline, inf.source) == (shas[0], "version-commit")
    assert fake.commit_queries == [("a/package.json", _LIMIT)]


def test_a41_succeeds_when_100th_commit_changes_version(tmp_path: Path) -> None:
    """A41·A48 경계: 100번째 커밋에서 버전이 달라지면 직전(99번째) 커밋이 baseline입니다."""
    fake, shas = _history_git(["0.1.0", *(["0.2.0"] * 99)])

    plan = _build_single(tmp_path, current="0.2.0", git=fake)

    (inf,) = _inferences(plan)
    assert (inf.baseline, inf.source) == (shas[1], "version-commit")
    assert fake.commit_queries == [("a/package.json", _LIMIT)]


@pytest.mark.parametrize(
    ("unit_id", "path", "manifest_path", "count"),
    [
        ("a", "a", "a/package.json", 1),
        ("a", "a", "a/package.json", 99),
        ("a", "a", "a/package.json", 100),
        ("root", ".", "package.json", 1),
    ],
    ids=["sub-1", "sub-99", "sub-100", "root-1"],
)
def test_a48_passes_limit_100_to_fake_git_file_commits(
    tmp_path: Path, unit_id: str, path: str, manifest_path: str, count: int
) -> None:
    """A48: 커밋 이력 추정 시 가짜 `Git.file_commits`에 항상 `(manifest_path, 100)`을 넘깁니다."""
    fake, _ = _history_git(["0.2.0"] * count, manifest_path=manifest_path)

    _build_single(tmp_path, unit_id=unit_id, path=path, current="0.2.0", git=fake)

    assert fake.commit_queries == [(manifest_path, _LIMIT)]


def test_a41_normalizes_pep440_versions_across_commits(tmp_path: Path) -> None:
    """A41·A24: `v0.2.0`과 `0.2.0`은 PEP 440으로 같은 버전이므로 `v0.2.0` 커밋(c2)이 baseline입니다."""
    fake, shas = _history_git(["0.1.0", "v0.2.0", "0.2.0"])

    plan = _build_single(tmp_path, current="0.2.0", git=fake)

    (inf,) = _inferences(plan)
    assert (inf.baseline, inf.source) == (shas[1], "version-commit")


def test_a41_stops_before_unreadable_older_commit_once_version_differs(tmp_path: Path) -> None:
    """A41 경계 대조: 버전이 달라진 커밋(c2)보다 더 오래된 c1이 깨져 있어도 c3이 baseline입니다."""
    fake, shas = _history_git(["{ broken", "0.1.0", "0.2.0"])

    plan = _build_single(tmp_path, current="0.2.0", git=fake)

    (inf,) = _inferences(plan)
    assert (inf.baseline, inf.source) == (shas[2], "version-commit")


def test_a41_queries_root_unit_manifest_without_dot_prefix(tmp_path: Path) -> None:
    """A41: 루트 단위(`path="."`)는 `package.json`으로 이력을 조회합니다(`./package.json` 아님)."""
    fake, shas = _history_git(["0.1.0", "0.2.0"], manifest_path="package.json")

    plan = _build_single(tmp_path, unit_id="root", path=".", current="0.2.0", git=fake)

    (inf,) = _inferences(plan)
    assert (inf.unit, inf.baseline, inf.source) == ("root", shas[1], "version-commit")
    assert [path for path, _ in fake.commit_queries] == ["package.json"]


def test_a41_succeeds_in_shallow_repo_when_version_changed_before_history_end(
    tmp_path: Path,
) -> None:
    """A41 경계 대조: 얕은 저장소라도 이력 끝에 닿기 전에 버전이 달라지면 추정합니다."""
    fake, shas = _history_git(["0.1.0", "0.2.0", "0.2.0"], shallow=True)

    plan = _build_single(tmp_path, current="0.2.0", git=fake)

    (inf,) = _inferences(plan)
    assert (inf.baseline, inf.source) == (shas[1], "version-commit")


def test_a41_a45_fails_with_reason_when_newest_commit_differs_from_current(tmp_path: Path) -> None:
    """A41·A45: 가장 새 커밋의 버전이 현재와 다르면(미커밋 올림) 추정하지 않고 이유가 든 no-baseline."""
    fake, _ = _history_git(["0.1.0", "0.2.0"])

    plan = _build_single(tmp_path, current="0.3.0", git=fake)

    _extract_a45_reason(_no_baseline_message(plan, "a"), "a")
    assert (plan.verdict, exit_code(plan)) == ("unverified", 3)
    assert _inferences(plan) == []


@pytest.mark.parametrize(
    "bad_commit",
    [
        pytest.param("{ broken", id="broken-json"),
        pytest.param('{"name": "a"}', id="missing-version-key"),
        pytest.param("not-a-version", id="non-pep440"),
        pytest.param(None, id="missing-blob"),
    ],
)
def test_a41_a45_fails_with_reason_on_unreadable_or_non_pep440_commit(
    tmp_path: Path, bad_commit: str | None
) -> None:
    """A41·A45: 읽지 못하거나 PEP 440이 아닌 커밋을 만나면 추정하지 않고 이유가 든 no-baseline."""
    fake, _ = _history_git([bad_commit, "0.2.0"])

    plan = _build_single(tmp_path, current="0.2.0", git=fake)

    _extract_a45_reason(_no_baseline_message(plan, "a"), "a")
    assert _inferences(plan) == []


@pytest.mark.parametrize("count", [100, 101], ids=["exact-100", "over-100"])
def test_a48_fails_with_over_100_reason_when_100_or_more_commits_match(
    tmp_path: Path, count: int
) -> None:
    """A41·A45·A48: 정확히 100개(또는 그 이상) 커밋이 모두 현재 버전과 같으면 이력 끝인지
    알 수 없으므로 추정하지 않고 이유에 '100개를 넘어'가 든 no-baseline입니다."""
    fake, _ = _history_git(["0.2.0"] * count)

    plan = _build_single(tmp_path, current="0.2.0", git=fake)

    reason = _extract_a45_reason(_no_baseline_message(plan, "a"), "a")
    assert "100개를 넘어" in reason, reason
    assert (plan.verdict, exit_code(plan)) == ("unverified", 3)
    assert _inferences(plan) == []
    assert fake.commit_queries == [("a/package.json", _LIMIT)]


def test_a41_a45_fails_with_reason_when_shallow_repo_reaches_history_end(tmp_path: Path) -> None:
    """A41·A45: 얕은 저장소에서 이력 끝까지 같은 버전이면 추정하지 않고 이유가 든 no-baseline."""
    fake, _ = _history_git(["0.2.0", "0.2.0"], shallow=True)

    plan = _build_single(tmp_path, current="0.2.0", git=fake)

    _extract_a45_reason(_no_baseline_message(plan, "a"), "a")
    assert _inferences(plan) == []


def test_a41_a45_fails_with_reason_when_manifest_has_no_commits(tmp_path: Path) -> None:
    """A41·A45: 태그도 커밋 이력도 없으면 이유가 든 no-baseline입니다."""
    plan = _build_single(tmp_path, current="0.2.0", git=FakeGit())

    _extract_a45_reason(_no_baseline_message(plan, "a"), "a")
    assert _inferences(plan) == []


def test_a45_failure_reasons_distinguish_each_a41_cause(tmp_path: Path) -> None:
    """A45·A48: A41의 네 가지 실패 원인(미커밋 올림·못 읽는 커밋·100개 한도·얕은 저장소 끝)마다
    고정 틀 안의 이유 문구가 비어 있지 않고 서로 구별됩니다."""
    cases: list[tuple[str, str, FakeGit]] = [
        ("uncommitted", "0.3.0", _history_git(["0.1.0", "0.2.0"])[0]),
        ("unreadable", "0.2.0", _history_git(["{ broken", "0.2.0"])[0]),
        ("limit", "0.2.0", _history_git(["0.2.0"] * 100)[0]),
        ("shallow", "0.2.0", _history_git(["0.2.0", "0.2.0"], shallow=True)[0]),
    ]
    reasons: dict[str, str] = {}
    for label, current, fake in cases:
        plan = _build_single(tmp_path / label, current=current, git=fake)
        reasons[label] = _extract_a45_reason(_no_baseline_message(plan, "a"), "a")

    assert "100개를 넘어" in reasons["limit"]
    assert len(set(reasons.values())) == len(cases), reasons


def test_a41_unreadable_current_manifest_does_not_infer(tmp_path: Path) -> None:
    """A41 경계 대조: 정본 매니페스트를 읽지 못해 current가 None이면 추정하지 않습니다."""
    repo = _repo(tmp_path, {"a/package.json": "{ broken"})
    fake = FakeGit(tags=["a-v0.1.0"])

    plan = build_plan(repo, _spec_toml(_unit_toml("a")), "release-flow.toml", None, _git(fake))

    assert ("manifest-unreadable", "a") in [(q.code, q.unit) for q in plan.open_questions]
    assert _inferences(plan) == []


# ── A50. merge_scan의 spec.version.baseline과 ScanResult.inferred_baselines ──


def _spec_of(*unit_ids: str) -> Spec:
    return Spec(
        project=Project(name="repo"),
        units=[
            Unit(id=uid, path=uid, version=VersionSpec(file="package.json")) for uid in unit_ids
        ],
    )


def test_a50_merge_scan_populates_spec_baseline_and_inferred_baselines_for_tag(
    tmp_path: Path,
) -> None:
    """A50: 태그 추정 시 `merge_scan`의 `spec`에 `version.baseline`이 채워지고
    `ScanResult.inferred_baselines`에 같은 단위·baseline·source·evidence가 있습니다."""
    repo = _repo(tmp_path, {"a/package.json": _pkg("a", "0.3.0")})
    fake = FakeGit(
        tags=["a-v0.1.0", "a-v0.2.0"],
        blobs={("a-v0.2.0", "a/package.json"): _pkg("a", "0.2.0")},
    )

    result = merge_scan(_spec_of("a"), repo, _git(fake))

    assert result.spec.units[0].version.baseline == "a-v0.2.0"
    (inf,) = _scan_inferences(result)
    assert (inf.unit, inf.baseline, inf.source) == ("a", "a-v0.2.0", "tag")
    assert "a-v0.2.0" in inf.evidence


def test_a50_merge_scan_populates_spec_baseline_and_inferred_baselines_for_commit(
    tmp_path: Path,
) -> None:
    """A50: 버전 커밋 추정 시 `merge_scan`의 `spec`과 `ScanResult.inferred_baselines`가 일치합니다."""
    repo = _repo(tmp_path, {"a/package.json": _pkg("a", "0.2.0")})
    fake, shas = _history_git(["0.1.0", "0.2.0", "0.2.0"])

    result = merge_scan(_spec_of("a"), repo, _git(fake))

    assert result.spec.units[0].version.baseline == shas[1]
    (inf,) = _scan_inferences(result)
    assert (inf.unit, inf.baseline, inf.source) == ("a", shas[1], "version-commit")
    assert "0.2.0" in inf.evidence and shas[1][:7] in inf.evidence


def test_a50_merge_scan_inferred_baselines_matches_plan_and_excludes_non_inferred(
    tmp_path: Path,
) -> None:
    """A50: 여러 단위 중 추정한 단위만 `ScanResult.inferred_baselines`에 들어가고,
    `build_plan`은 그 내용을 그대로 `Plan.baseline_inferences`로 옮깁니다."""
    ids = ("exact", "by-tag", "by-commit", "missing")
    versions = {"exact": "0.2.0", "by-tag": "0.3.0", "by-commit": "0.2.0", "missing": "0.2.0"}
    repo = _repo(tmp_path, {f"{u}/package.json": _pkg(u, v) for u, v in versions.items()})
    c1, c2 = _sha(1), _sha(2)
    fake = FakeGit(
        tags=["exact-v0.2.0", "by-tag-v0.1.0"],
        commits={"by-commit/package.json": [c2, c1]},
        blobs={
            ("exact-v0.2.0", "exact/package.json"): _pkg("exact", "0.2.0"),
            ("by-tag-v0.1.0", "by-tag/package.json"): _pkg("by-tag", "0.1.0"),
            (c2, "by-commit/package.json"): _pkg("by-commit", "0.2.0"),
            (c1, "by-commit/package.json"): _pkg("by-commit", "0.1.0"),
        },
    )

    scanned = merge_scan(_spec_of(*ids), repo, _git(fake))
    plan = build_plan(
        repo, _spec_toml(*(_unit_toml(u) for u in ids)), "release-flow.toml", None, _git(fake)
    )

    assert {u.id: u.version.baseline for u in scanned.spec.units} == {
        "exact": "exact-v0.2.0",
        "by-tag": "by-tag-v0.1.0",
        "by-commit": c2,
        "missing": None,
    }
    scan_rows = [(i.unit, i.baseline, i.source, i.evidence) for i in _scan_inferences(scanned)]
    plan_rows = [(i.unit, i.baseline, i.source, i.evidence) for i in _inferences(plan)]
    assert {(u, b, s) for u, b, s, _ in scan_rows} == {
        ("by-tag", "by-tag-v0.1.0", "tag"),
        ("by-commit", c2, "version-commit"),
    }
    assert sorted(scan_rows) == sorted(plan_rows)


def test_a50_merge_scan_inferred_baselines_is_empty_without_inference(tmp_path: Path) -> None:
    """A50 대조: 현재 버전 태그·저작 baseline·git=None에서는 `inferred_baselines`가 비어 있습니다."""
    repo = _repo(tmp_path, {"a/package.json": _pkg("a", "0.2.0")})
    authored_spec = Spec(
        project=Project(name="repo"),
        units=[Unit(id="a", path="a", version=VersionSpec(file="package.json", baseline=_sha(9)))],
    )

    by_exact_tag = merge_scan(_spec_of("a"), repo, _git(FakeGit(tags=["a-v0.2.0"])))
    by_authored = merge_scan(authored_spec, repo, _git(FakeGit(existing_revs=[_sha(9)])))
    without_git = merge_scan(authored_spec, repo, None)

    assert _scan_inferences(by_exact_tag) == []
    assert _scan_inferences(by_authored) == []
    assert _scan_inferences(without_git) == []
