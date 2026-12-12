"""rf.impact 인수 테스트 (설계서 C10, 인수 조건 행 4).

명세는 rf.spec 모델로 직접 짓고 git은 가짜 `Git`(Protocol 구현)을 주입합니다.
가짜는 계약 C7대로 답합니다. `changed_files(base, path)`는 base 이후 바뀐 저장소
기준 파일 중 path 아래만 정렬해서 돌려주고, `show(rev, file)`은 그 rev의 파일
내용을 돌려주며 없으면 None입니다.

기대값은 계약(C10 주석과 인수 조건 행 4)에서 손으로 도출한 리터럴입니다.
`a → b`는 a가 제공자이고 b가 소비자라는 뜻입니다.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Literal

import pytest
from rf.gitq import Git
from rf.graph import topo_layers
from rf.impact import Propagation, Transfer, UnitChange, propagate, unit_changes
from rf.spec import Contract, Dependency, External, Project, Spec, Unit, VersionSpec

HEAD_SHA = "b" * 40
PLUGIN_JSON = ".claude-plugin/plugin.json"
BASELINE = "shared-v0.2.2"
Status = Literal["existing", "planned"]
Pre1_0Breaking = Literal["minor", "major"]


class FakeGit:
    """계약 C7의 Git을 흉내 냅니다. 저장소 없이 메모리로 답합니다."""

    def __init__(
        self,
        *,
        changes: Mapping[str, Sequence[str]] | None = None,
        manifests: Mapping[tuple[str, str], str] | None = None,
    ) -> None:
        """changes는 base rev → 그 rev 이후 바뀐 저장소 기준 경로.

        manifests는 (단위 path, rev) → 그 rev의 `<path>/.claude-plugin/plugin.json`에
        적힌 version. path가 "."이면 `.claude-plugin/plugin.json`입니다.
        """
        self._changes = {base: sorted(files) for base, files in (changes or {}).items()}
        self._blobs = {
            (rev, _manifest_file(path)): _plugin_json("unit", version)
            for (path, rev), version in (manifests or {}).items()
        }
        self.shown: list[tuple[str, str]] = []  # show가 받은 (rev, file)

    def head(self) -> str:
        return HEAD_SHA

    def tags(self) -> list[str]:
        return []

    def rev_exists(self, rev: str) -> bool:
        return True

    def changed_files(self, base: str, path: str) -> list[str]:
        files = self._changes.get(base, [])
        if path == ".":
            return list(files)
        prefix = path.rstrip("/") + "/"
        return [file for file in files if file.startswith(prefix)]

    def show(self, rev: str, file: str) -> str | None:
        self.shown.append((rev, file))
        return self._blobs.get((rev, file))

    def has_path(self, rev: str, path: str) -> bool:
        """A30. 이 파일의 단위는 baseline 시점부터 있었으므로 언제나 True입니다(루트 "."도 True).
        baseline에 없던 path가 필요한 테스트는 그때 이 가짜에 추가합니다."""
        return True

    def file_commits(self, path: str, limit: int) -> list[str]:
        """A42. 기존 테스트 동작을 유지하기 위해 기본은 빈 목록입니다."""
        return []

    def is_shallow(self) -> bool:
        """A42. 기존 테스트 동작을 유지하기 위해 기본은 False입니다."""
        return False


def _git(fake: FakeGit) -> Git:
    """FakeGit이 Git Protocol을 만족하는지 mypy가 확인하도록 합니다."""
    git: Git = fake
    return git


def _manifest_file(path: str) -> str:
    """단위 path의 plugin.json 저장소 기준 경로. 루트(".")는 접두사가 없습니다(C10)."""
    return PLUGIN_JSON if path == "." else f"{path}/{PLUGIN_JSON}"


def _plugin_json(name: str, version: str) -> str:
    return f'{{\n  "name": "{name}",\n  "version": "{version}"\n}}\n'


def _unit(
    unit_id: str,
    *,
    path: str | None = None,
    file: str | None = PLUGIN_JSON,
    current: str | None = None,
    baseline: str | None = None,
    public: list[str] | None = None,
    status: Status = "existing",
    depends_on: list[Dependency] | None = None,
) -> Unit:
    """existing 단위는 plugin.json을 버전 파일로 둡니다. contract·depends_on은 준 것만 있습니다."""
    return Unit(
        id=unit_id,
        path=path if path is not None else unit_id,
        status=status,
        version=VersionSpec(file=file, current=current, baseline=baseline),
        contract=Contract(public=public) if public is not None else None,
        depends_on=depends_on or [],
    )


def _spec(*units: Unit, externals: list[External] | None = None) -> Spec:
    return Spec(project=Project(name="repo"), units=list(units), externals=externals or [])


def _dep(provider: str, range_text: str | None) -> Dependency:
    return Dependency(unit=provider, range=range_text, via="implicit")


def _git_with_skill_change() -> FakeGit:
    """shared/skills/x/SKILL.md와 shared/README.md가 baseline 뒤에 바뀐 저장소."""
    return FakeGit(
        changes={BASELINE: ["shared/skills/x/SKILL.md", "shared/README.md"]},
        manifests={("shared", BASELINE): "0.2.2"},
    )


# ── unit_changes: 변경 파일과 계약 일치 ──


def test_unit_changes_changed_files_are_unit_relative_and_contract_matched() -> None:
    # 인수 조건: shared/skills/x/SKILL.md, shared/README.md가 바뀌고
    # contract.public=["skills/*/SKILL.md"]이면 changed_files에서 "shared/"를 떼고
    # 정렬하며, 글롭에 맞는 파일이 계약 일치입니다(*는 /도 맞춥니다, 계약 보완 A8).
    spec = _spec(_unit("shared", baseline=BASELINE, public=["skills/*/SKILL.md"]))

    changes, _ = unit_changes(spec, _git(_git_with_skill_change()))

    assert changes["shared"].changed_files == ("README.md", "skills/x/SKILL.md")
    assert changes["shared"].contract_matched == ("skills/x/SKILL.md",)


def test_unit_changes_summary_lists_changed_files_then_contract_matches() -> None:
    # 인수 조건: 요약은 이 문자열 그대로입니다.
    spec = _spec(_unit("shared", baseline=BASELINE, public=["skills/*/SKILL.md"]))

    changes, _ = unit_changes(spec, _git(_git_with_skill_change()))

    assert changes["shared"].summary == (
        "변경 파일 2개: README.md, skills/x/SKILL.md / 계약 일치 1개: skills/x/SKILL.md"
    )


@pytest.mark.parametrize(
    ("count", "tail"),
    [(20, ""), (21, " 외 1개"), (25, " 외 5개")],
    ids=["twenty", "twenty-one", "twenty-five"],
)
def test_unit_changes_summary_lists_first_twenty_and_counts_the_rest(count: int, tail: str) -> None:
    # 인수 조건: 변경 파일이 25개이면 summary에 앞 20개와 " 외 5개"가 있습니다.
    # 20개까지는 전부 적고 21개부터 " 외 N개"가 붹니다.
    numbers = range(1, count + 1)
    git = FakeGit(
        changes={BASELINE: [f"shared/f{number:02d}.md" for number in numbers]},
        manifests={("shared", BASELINE): "0.2.2"},
    )
    spec = _spec(_unit("shared", baseline=BASELINE))

    changes, _ = unit_changes(spec, _git(git))

    first_twenty = ", ".join(f"f{number:02d}.md" for number in range(1, min(count, 20) + 1))
    assert changes["shared"].summary == f"변경 파일 {count}개: {first_twenty}{tail}"
    assert changes["shared"].changed_files == tuple(f"f{number:02d}.md" for number in numbers)


@pytest.mark.parametrize(
    "public",
    [None, [], ["docs/**/*.md"]],
    ids=["no-contract", "empty-contract", "no-match"],
)
def test_unit_changes_without_matching_contract_omits_contract_part(
    public: list[str] | None,
) -> None:
    # 계약 일치가 없으면 contract_matched가 비고 요약에 "/ 계약 일치" 절이 없습니다.
    git = FakeGit(
        changes={BASELINE: ["shared/README.md"]}, manifests={("shared", BASELINE): "0.2.2"}
    )
    spec = _spec(_unit("shared", baseline=BASELINE, public=public))

    changes, _ = unit_changes(spec, _git(git))

    assert changes["shared"].contract_matched == ()
    assert changes["shared"].summary == "변경 파일 1개: README.md"


# ── unit_changes: 다루는 단위 ──


def test_unit_changes_baseline_none_is_not_in_result_and_asks_no_baseline() -> None:
    # 인수 조건: baseline이 None인 단위는 결과에 없고 no-baseline 질문이 하나 납니다.
    spec = _spec(_unit("shared", baseline=BASELINE), _unit("nob"))

    changes, questions = unit_changes(spec, _git(_git_with_skill_change()))

    assert set(changes) == {"shared"}
    # unit은 C3("테스트는 code와 unit으로 대조")에 따라 그 단위의 id입니다.
    assert [(question.code, question.unit) for question in questions] == [("no-baseline", "nob")]


def test_unit_changes_asks_no_baseline_for_every_unit_without_baseline() -> None:
    # baseline이 없는 단위가 둘이면 질문도 둘입니다. 순서는 계약에 없어 집합으로 봅니다.
    spec = _spec(_unit("shared", baseline=BASELINE), _unit("x"), _unit("a"))

    changes, questions = unit_changes(spec, _git(_git_with_skill_change()))

    assert set(changes) == {"shared"}
    assert {(question.code, question.unit) for question in questions} == {
        ("no-baseline", "x"),
        ("no-baseline", "a"),
    }


@pytest.mark.parametrize("baseline", [None, "new-v0.1.0"], ids=["no-baseline", "has-baseline"])
def test_unit_changes_planned_unit_is_in_neither_result_nor_questions(
    baseline: str | None,
) -> None:
    # 인수 조건: planned 단위는 결과에도 질문에도 없습니다. baseline이 적혀 있어도 같습니다.
    git = FakeGit(
        changes={BASELINE: ["shared/README.md"], "new-v0.1.0": ["new/README.md"]},
        manifests={("shared", BASELINE): "0.2.2", ("new", "new-v0.1.0"): "0.1.0"},
    )
    spec = _spec(
        _unit("shared", baseline=BASELINE),
        _unit("new", file=None, baseline=baseline, status="planned"),
    )

    changes, questions = unit_changes(spec, _git(git))

    assert set(changes) == {"shared"}
    assert questions == []


# ── unit_changes: baseline_version ──


def test_unit_changes_fields_come_from_baseline_manifest() -> None:
    # 인수 조건: baseline_version은 show(baseline, "shared/.claude-plugin/plugin.json")의 version입니다.
    git = _git_with_skill_change()
    spec = _spec(_unit("shared", baseline=BASELINE))

    changes, questions = unit_changes(spec, _git(git))

    assert questions == []
    assert changes == {
        "shared": UnitChange(
            unit_id="shared",
            baseline=BASELINE,
            baseline_version="0.2.2",
            changed_files=("README.md", "skills/x/SKILL.md"),
            contract_matched=(),
            summary="변경 파일 2개: README.md, skills/x/SKILL.md",
        )
    }
    assert (BASELINE, "shared/.claude-plugin/plugin.json") in git.shown


def test_unit_changes_baseline_version_is_the_version_at_baseline_not_current() -> None:
    # baseline_version은 baseline 시점의 값입니다. 명세의 current(0.3.0)가 아니라
    # baseline에 있던 매니페스트의 version(0.2.2)입니다.
    git = FakeGit(
        changes={BASELINE: ["shared/README.md"]}, manifests={("shared", BASELINE): "0.2.2"}
    )
    spec = _spec(_unit("shared", current="0.3.0", baseline=BASELINE))

    changes, _ = unit_changes(spec, _git(git))

    assert changes["shared"].baseline_version == "0.2.2"


def test_unit_changes_root_unit_shows_file_without_path_prefix() -> None:
    # 인수 조건: path "."이면 show(baseline, ".claude-plugin/plugin.json")를 부릅니다.
    baseline = "root-v1.0.0"
    git = FakeGit(changes={baseline: ["README.md"]}, manifests={(".", baseline): "1.0.0"})
    spec = _spec(_unit("root", path=".", baseline=baseline))

    changes, _ = unit_changes(spec, _git(git))

    assert (baseline, ".claude-plugin/plugin.json") in git.shown
    assert changes["root"].baseline_version == "1.0.0"
    assert changes["root"].changed_files == ("README.md",)


def test_unit_changes_each_unit_reads_its_own_baseline_and_path() -> None:
    # 단위마다 자기 baseline으로 변경을 묻고, 다른 단위 path의 파일은 받지 않습니다.
    ws_baseline = "ws-v0.6.0"
    git = FakeGit(
        changes={
            BASELINE: ["shared/README.md", "ws/index.md"],
            ws_baseline: ["shared/README.md", "ws/index.md"],
        },
        manifests={("shared", BASELINE): "0.2.2", ("ws", ws_baseline): "0.6.0"},
    )
    spec = _spec(_unit("shared", baseline=BASELINE), _unit("ws", baseline=ws_baseline))

    changes, _ = unit_changes(spec, _git(git))

    assert changes == {
        "shared": UnitChange(
            unit_id="shared",
            baseline=BASELINE,
            baseline_version="0.2.2",
            changed_files=("README.md",),
            contract_matched=(),
            summary="변경 파일 1개: README.md",
        ),
        "ws": UnitChange(
            unit_id="ws",
            baseline=ws_baseline,
            baseline_version="0.6.0",
            changed_files=("index.md",),
            contract_matched=(),
            summary="변경 파일 1개: index.md",
        ),
    }


# ── propagate: 범위가 깨진 소비자 ──


def _provider_and_consumer(range_text: str | None) -> Spec:
    """shared(current 0.2.2)를 ws(current 0.6.0)가 range_text로 의존하는 명세."""
    return _spec(
        _unit("shared", current="0.2.2"),
        _unit("ws", current="0.6.0", depends_on=[_dep("shared", range_text)]),
    )


_PROVIDER_FIRST_LAYERS = (("shared",), ("ws",))  # topo_layers(["shared", "ws"], [("shared", "ws")])


def test_propagate_broken_range_moves_consumer_by_patch() -> None:
    # 인수 조건: proposed {shared: 0.3.0}, 소비자 ws(current 0.6.0, range ">=0.2.0 <0.3")
    result = propagate(
        _provider_and_consumer(">=0.2.0 <0.3"),
        {"shared": "0.2.2", "ws": "0.6.0"},
        {"shared": "0.3.0"},
        _PROVIDER_FIRST_LAYERS,
        "minor",
    )

    assert result == Propagation(
        proposed={"shared": "0.3.0", "ws": "0.6.1"},
        transfers=(Transfer("ws", "shared", ">=0.2.0 <0.3", "0.3.0", "0.6.1"),),
    )


@pytest.mark.parametrize(
    "range_text",
    [">=0.2.0 <0.4", None],
    ids=["range-covers-proposal", "no-range"],
)
def test_propagate_no_transfer_when_range_allows_or_is_absent(range_text: str | None) -> None:
    # 인수 조건: range가 ">=0.2.0 <0.4"이거나 None이면 Transfer가 없습니다.
    result = propagate(
        _provider_and_consumer(range_text),
        {"shared": "0.2.2", "ws": "0.6.0"},
        {"shared": "0.3.0"},
        _PROVIDER_FIRST_LAYERS,
        "minor",
    )

    assert result == Propagation(proposed={"shared": "0.3.0"}, transfers=())


def test_propagate_no_transfer_when_range_is_unreadable() -> None:
    # Transfer는 range가 있고 문법이 맞을 때만입니다(C10). 해석할 수 없는 범위는 지나갑니다.
    result = propagate(
        _provider_and_consumer("^0.2.0"),
        {"shared": "0.2.2", "ws": "0.6.0"},
        {"shared": "0.3.0"},
        _PROVIDER_FIRST_LAYERS,
        "minor",
    )

    assert result == Propagation(proposed={"shared": "0.3.0"}, transfers=())


def test_propagate_provider_without_proposal_leaves_consumer_alone() -> None:
    # 제공자가 proposed에 없으면(올라가지 않으면) 좁은 범위도 깨지 않습니다.
    result = propagate(
        _provider_and_consumer(">=0.2.0 <0.3"),
        {"shared": "0.2.2", "ws": "0.6.0"},
        {},
        _PROVIDER_FIRST_LAYERS,
        "minor",
    )

    assert result == Propagation(proposed={}, transfers=())


@pytest.mark.parametrize("pre_1_0_breaking", ["minor", "major"])
def test_propagate_consumer_patch_does_not_depend_on_pre_1_0_breaking(
    pre_1_0_breaking: Pre1_0Breaking,
) -> None:
    # 전이는 늘 patch입니다(C10: bump(current, "patch")). 0.x 소비자도 pre_1_0_breaking과 무관합니다.
    spec = _spec(
        _unit("shared", current="1.2.0"),
        _unit("ws", current="0.6.0", depends_on=[_dep("shared", ">=1.2.0 <1.3")]),
    )

    result = propagate(
        spec,
        {"shared": "1.2.0", "ws": "0.6.0"},
        {"shared": "1.3.0"},
        _PROVIDER_FIRST_LAYERS,
        pre_1_0_breaking,
    )

    assert result.proposed == {"shared": "1.3.0", "ws": "0.6.1"}


# ── propagate: 연쇄 전이 ──


def _chain_spec(consumer_range: str) -> Spec:
    """a → b → c. b는 a의 ">=0.2.0 <0.3"을, c는 b의 consumer_range를 요구합니다."""
    return _spec(
        _unit("a", current="0.2.2"),
        _unit("b", current="1.0.0", depends_on=[_dep("a", ">=0.2.0 <0.3")]),
        _unit("c", current="2.0.0", depends_on=[_dep("b", consumer_range)]),
    )


_CHAIN_LAYERS = (("a",), ("b",), ("c",))  # topo_layers(["a", "b", "c"], [("a", "b"), ("b", "c")])


def test_propagate_chain_moves_consumer_and_its_consumer() -> None:
    # 인수 조건: 연쇄 a→b→c에서 a가 범위를 깨고 b의 patch가 c의 범위를 깨면
    # Transfer가 두 개이고 c도 proposed에 들어갑니다.
    result = propagate(
        _chain_spec(">=1.0.0 <1.0.1"),
        {"a": "0.2.2", "b": "1.0.0", "c": "2.0.0"},
        {"a": "0.3.0"},
        topo_layers(["a", "b", "c"], [("a", "b"), ("b", "c")]),
        "minor",
    )

    assert result.proposed == {"a": "0.3.0", "b": "1.0.1", "c": "2.0.1"}
    assert set(result.transfers) == {
        Transfer("b", "a", ">=0.2.0 <0.3", "0.3.0", "1.0.1"),
        Transfer("c", "b", ">=1.0.0 <1.0.1", "1.0.1", "2.0.1"),
    }


def test_propagate_chain_stops_when_patched_consumer_still_fits() -> None:
    # b의 patch(1.0.1)가 c의 범위(>=1.0.0 <1.0.2) 안이면 c는 올라가지 않습니다.
    # 위 테스트와 이 테스트는 c의 범위 상한(1.0.1, 1.0.2)만 다릅니다. c의 판정을 b의
    # 원래 값(1.0.0)으로 했다면 둘 다 Transfer가 없었을 것입니다.
    result = propagate(
        _chain_spec(">=1.0.0 <1.0.2"),
        {"a": "0.2.2", "b": "1.0.0", "c": "2.0.0"},
        {"a": "0.3.0"},
        _CHAIN_LAYERS,
        "minor",
    )

    assert result == Propagation(
        proposed={"a": "0.3.0", "b": "1.0.1"},
        transfers=(Transfer("b", "a", ">=0.2.0 <0.3", "0.3.0", "1.0.1"),),
    )


# ── propagate: 올릴 수 없는 소비자 ──


@pytest.mark.parametrize(
    "consumer_current",
    ["1.0.0rc1", "1.0.0+b.1", "1.0.0dev1", None],
    ids=["pre", "local", "dev", "no-current"],
)
def test_propagate_consumer_that_cannot_be_bumped_gets_no_target_version(
    consumer_current: str | None,
) -> None:
    # 인수 조건: 소비자 current가 "1.0.0rc1"이면 consumer_to is None이고 proposed에 넣지 않습니다.
    # dev·local도 bump이 거절하고(C4), current가 None이어도 같습니다(C10).
    result = propagate(
        _provider_and_consumer(">=0.2.0 <0.3"),
        {"shared": "0.2.2", "ws": consumer_current},
        {"shared": "0.3.0"},
        _PROVIDER_FIRST_LAYERS,
        "minor",
    )

    assert result == Propagation(
        proposed={"shared": "0.3.0"},
        transfers=(Transfer("ws", "shared", ">=0.2.0 <0.3", "0.3.0", None),),
    )


def test_propagate_unbumpable_consumer_stops_the_chain() -> None:
    # 올릴 수 없는 소비자는 proposed에 없으므로 그에 의존하는 단위도 올라가지 않습니다.
    result = propagate(
        _chain_spec(">=1.0.0 <1.0.1"),
        {"a": "0.2.2", "b": "1.0.0rc1", "c": "2.0.0"},
        {"a": "0.3.0"},
        _CHAIN_LAYERS,
        "minor",
    )

    assert result == Propagation(
        proposed={"a": "0.3.0"},
        transfers=(Transfer("b", "a", ">=0.2.0 <0.3", "0.3.0", None),),
    )


# ── propagate: 여러 제공자·이미 제안값이 있는 소비자·externals ──


def test_propagate_bumps_consumer_once_for_two_providers() -> None:
    # 두 제공자가 같은 소비자의 범위를 깨도 소비자는 한 번만 patch됩니다(C10: 소비자가 proposed에 없으면).
    spec = _spec(
        _unit("p1", current="0.2.2"),
        _unit("p2", current="1.0.0"),
        _unit(
            "ws",
            current="0.6.0",
            depends_on=[_dep("p1", ">=0.2.0 <0.3"), _dep("p2", ">=1.0.0 <1.1")],
        ),
    )

    result = propagate(
        spec,
        {"p1": "0.2.2", "p2": "1.0.0", "ws": "0.6.0"},
        {"p1": "0.3.0", "p2": "1.1.0"},
        topo_layers(["p1", "p2", "ws"], [("p1", "ws"), ("p2", "ws")]),
        "minor",
    )

    assert result.proposed == {"p1": "0.3.0", "p2": "1.1.0", "ws": "0.6.1"}
    assert {(t.consumer, t.provider, t.provider_to) for t in result.transfers} == {
        ("ws", "p1", "0.3.0"),
        ("ws", "p2", "1.1.0"),
    }


def test_propagate_keeps_proposal_of_consumer_that_already_has_one() -> None:
    # 소비자가 이미 proposed에 있으면(변경 행) patch하지 않고 그 값을 그대로 둡니다.
    result = propagate(
        _provider_and_consumer(">=0.2.0 <0.3"),
        {"shared": "0.2.2", "ws": "0.6.0"},
        {"shared": "0.3.0", "ws": "0.7.0"},
        _PROVIDER_FIRST_LAYERS,
        "minor",
    )

    assert result.proposed == {"shared": "0.3.0", "ws": "0.7.0"}
    assert [(t.consumer, t.provider) for t in result.transfers] == [("ws", "shared")]


def test_propagate_ignores_dependency_on_external() -> None:
    # externals에 대한 의존 항목은 제공자가 units에 없으므로 보지 않습니다(C10).
    spec = _spec(
        _unit("a", current="0.2.2"),
        _unit(
            "ws",
            current="0.6.0",
            depends_on=[_dep("a", ">=0.2.0 <0.3"), _dep("ext", ">=0.2.0 <0.3")],
        ),
        externals=[External(id="ext", ref="acme/tool-v0.1.0")],
    )

    result = propagate(
        spec,
        {"a": "0.2.2", "ws": "0.6.0"},
        {"a": "0.3.0"},
        topo_layers(["a", "ext", "ws"], [("a", "ws"), ("ext", "ws")]),
        "minor",
    )

    assert result == Propagation(
        proposed={"a": "0.3.0", "ws": "0.6.1"},
        transfers=(Transfer("ws", "a", ">=0.2.0 <0.3", "0.3.0", "0.6.1"),),
    )
