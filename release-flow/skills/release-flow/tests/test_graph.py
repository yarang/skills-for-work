"""rf.graph 인수 테스트 (설계서 C9, 인수 조건 행 3).

주석의 `a → b`는 간선 `("a", "b")`, 곧 a가 제공자이고 b가 소비자라는 뜻입니다.
제공자가 소비자보다 먼저 층에 들어가고 층 안은 id 정렬입니다. 순환은
CycleFoundError.nodes로만 드러나며, 그 값은 끝에 첫 노드를 반복하지 않는 튜플입니다.
기대값은 계약 절차("CycleError.args[1]의 마지막 중복을 빼고 가장 작은 id부터
회전")에서 손으로 도출한 리터럴입니다. 테스트가 graphlib를 직접 부르지 않는 것은
구현의 회전·정렬이 우연히 통과하지 않게 하려는 것입니다.
"""

from __future__ import annotations

import pytest
from rf.errors import CycleFoundError
from rf.graph import find_cycle, topo_layers

DIAMOND = [("a", "b"), ("a", "c"), ("b", "d"), ("c", "d")]

# ── topo_layers: 층 ──


def test_topo_layers_chain_one_node_per_layer() -> None:
    # a → b → c: 각 노드가 자기 층에 있고 제공자가 먼저입니다.
    assert topo_layers(["a", "b", "c"], [("a", "b"), ("b", "c")]) == [["a"], ["b"], ["c"]]


@pytest.mark.parametrize(
    ("nodes", "layer"),
    [
        (["c", "a", "b"], ["a", "b", "c"]),
        (["z", "y", "x"], ["x", "y", "z"]),
        (["only"], ["only"]),
    ],
    ids=["c-a-b", "z-y-x", "single"],
)
def test_topo_layers_without_edges_is_one_layer_sorted_by_id(
    nodes: list[str], layer: list[str]
) -> None:
    # 간선이 없으면 모두 0층이고, 들어온 순서가 아니라 id 정렬입니다.
    assert topo_layers(nodes, []) == [layer]


@pytest.mark.parametrize(
    ("nodes", "edges"),
    [
        (["a", "b", "c", "d"], DIAMOND),
        (["d", "c", "b", "a"], DIAMOND),
        (["d", "c", "b", "a"], [("a", "c"), ("b", "d"), ("a", "b"), ("c", "d")]),
    ],
    ids=["sorted-input", "reversed-nodes", "reversed-nodes-and-edges"],
)
def test_topo_layers_diamond_middle_layer_sorted_by_id(
    nodes: list[str], edges: list[tuple[str, str]]
) -> None:
    # a → b, a → c, b → d, c → d. b와 c는 한 층이고 노드·간선 입력 순서와 무관하게 정렬됩니다.
    assert topo_layers(nodes, edges) == [["a"], ["b", "c"], ["d"]]


def test_topo_layers_isolated_node_joins_first_layer() -> None:
    # 어느 간선에도 없는 z는 노드 목록에만 있어도 빠지지 않고 0층에 들어갑니다.
    assert topo_layers(["a", "b", "z"], [("a", "b")]) == [["a", "z"], ["b"]]


@pytest.mark.parametrize("repeat", [2, 3], ids=["twice", "three-times"])
def test_topo_layers_duplicate_edges_same_as_single_edge(repeat: int) -> None:
    # 같은 간선이 여러 번 와도 한 번과 같고 순환으로 보지 않습니다.
    edges = [("a", "b")] * repeat + [("b", "c")]
    assert topo_layers(["a", "b", "c"], edges) == [["a"], ["b"], ["c"]]


def test_topo_layers_empty_graph_has_no_layers() -> None:
    assert topo_layers([], []) == []


# ── topo_layers: 순환 ──


def test_topo_layers_two_node_cycle_raises_starting_from_smallest_id() -> None:
    # b ↔ a를 b, a 순서로 넣어도 nodes는 가장 작은 id부터입니다.
    # ("b", "a")도 아니고 끝을 닫는 ("a", "b", "a")도 아닙니다.
    with pytest.raises(CycleFoundError) as exc_info:
        topo_layers(["b", "a"], [("a", "b"), ("b", "a")])
    assert exc_info.value.nodes == ("a", "b")


@pytest.mark.parametrize(
    ("nodes", "edges", "cycle"),
    [
        (["c", "b", "a"], [("a", "b"), ("b", "c"), ("c", "a")], ("a", "b", "c")),
        (["a", "b", "c"], [("a", "c"), ("c", "b"), ("b", "a")], ("a", "c", "b")),
    ],
    ids=["a-b-c", "a-c-b"],
)
def test_topo_layers_cycle_follows_edge_direction_from_smallest_id(
    nodes: list[str], edges: list[tuple[str, str]], cycle: tuple[str, ...]
) -> None:
    # nodes[i]는 nodes[i+1]의 제공자입니다. 시작은 가장 작은 id이고
    # 길이는 순환 노드 수입니다(끝을 닫지 않음).
    with pytest.raises(CycleFoundError) as exc_info:
        topo_layers(nodes, edges)
    assert exc_info.value.nodes == cycle


@pytest.mark.parametrize(
    ("nodes", "edges"),
    [
        (["x", "a", "b"], [("x", "a"), ("a", "b"), ("b", "a")]),
        (["x", "a", "b", "y"], [("x", "a"), ("a", "b"), ("b", "a"), ("a", "y")]),
    ],
    ids=["node-before-cycle", "nodes-before-and-after-cycle"],
)
def test_topo_layers_cycle_nodes_exclude_nodes_outside_cycle(
    nodes: list[str], edges: list[tuple[str, str]]
) -> None:
    # x → a, a ↔ b, a → y: 순환에 없는 x, y는 nodes에 없습니다.
    with pytest.raises(CycleFoundError) as exc_info:
        topo_layers(nodes, edges)
    assert exc_info.value.nodes == ("a", "b")


def test_topo_layers_self_loop_is_cycle() -> None:
    # a → a는 노드 하나짜리 순환이고 ("a", "a")가 아닙니다.
    with pytest.raises(CycleFoundError) as exc_info:
        topo_layers(["a", "b"], [("a", "a"), ("a", "b")])
    assert exc_info.value.nodes == ("a",)


# ── topo_layers: nodes 밖 노드 ──


@pytest.mark.parametrize(
    ("nodes", "edges"),
    [
        (["a", "b"], [("z", "a")]),
        (["a", "b"], [("a", "z")]),
        (["a"], [("x", "y")]),
        (["a"], [("a", "z"), ("z", "a")]),
    ],
    ids=["provider-outside", "consumer-outside", "both-outside", "outside-node-closes-cycle"],
)
def test_topo_layers_edge_node_not_in_nodes_raises_value_error(
    nodes: list[str], edges: list[tuple[str, str]]
) -> None:
    # z는 노드가 아니므로 CycleFoundError가 아니라 ValueError입니다.
    with pytest.raises(ValueError):
        topo_layers(nodes, edges)


# ── Iterable 입력 ──


def test_topo_layers_accepts_single_pass_iterables() -> None:
    # 시그니처가 Iterable이므로 한 번만 순회할 수 있는 입력도 받습니다.
    assert topo_layers((n for n in ["c", "a", "b"]), (e for e in [("a", "b")])) == [
        ["a", "c"],
        ["b"],
    ]


# ── find_cycle ──


def test_find_cycle_self_loop() -> None:
    assert find_cycle(["a"], [("a", "a")]) == ("a",)


@pytest.mark.parametrize(
    ("nodes", "edges"),
    [
        ([], []),
        (["a", "b"], []),
        (["a", "b", "c"], [("a", "b"), ("b", "c")]),
        (["a", "b"], [("a", "b"), ("a", "b")]),
    ],
    ids=["empty", "no-edges", "chain", "duplicate-edges"],
)
def test_find_cycle_none_without_cycle(nodes: list[str], edges: list[tuple[str, str]]) -> None:
    assert find_cycle(nodes, edges) is None


def test_find_cycle_two_node_cycle_starts_from_smallest_id() -> None:
    # C11이 이 값으로 detail "a → b → a"를 만듭니다. CycleFoundError.nodes와 같은 꼴입니다.
    assert find_cycle(["b", "a"], [("a", "b"), ("b", "a")]) == ("a", "b")


def test_find_cycle_accepts_single_pass_iterables() -> None:
    assert find_cycle((n for n in ["a"]), (e for e in [("a", "a")])) == ("a",)
