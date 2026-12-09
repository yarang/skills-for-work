"""그래프 (설계서 C9). 층과 순환은 graphlib.TopologicalSorter로 계산합니다.

간선은 (제공자, 소비자)이고 제공자가 소비자보다 먼저 층에 들어갑니다. 층 안은 id
정렬이고, 노드와 간선을 정렬해서 넣으므로 결과는 입력 순서와 무관합니다. 순환
노드는 `CycleError.args[1]`(끝이 닫힌 목록)에서 마지막 중복을 빼고 가장 작은
id부터 회전한 튜플입니다. 두 함수가 같은 계산을 쓰므로 `CycleFoundError.nodes`와
`find_cycle`의 결과는 늘 같은 꼴입니다.
"""

from __future__ import annotations

from collections.abc import Iterable
from graphlib import CycleError, TopologicalSorter

from rf.errors import CycleFoundError


def topo_layers(nodes: Iterable[str], edges: Iterable[tuple[str, str]]) -> list[list[str]]:
    """제공자가 소비자보다 먼저 오도록 노드를 층으로 나눕니다.

    간선에 없는 노드는 0층에 들어갑니다. 간선의 노드가 `nodes`에 없으면 ValueError,
    순환이 있으면 `CycleFoundError`를 냅니다.
    """
    sorter = _sorter(nodes, edges)
    cycle = _prepare(sorter)
    if cycle is not None:
        raise CycleFoundError(cycle, f"순환이 있습니다: {' → '.join((*cycle, cycle[0]))}")
    layers: list[list[str]] = []
    while sorter.is_active():
        layer = sorted(sorter.get_ready())
        layers.append(layer)
        sorter.done(*layer)
    return layers


def find_cycle(nodes: Iterable[str], edges: Iterable[tuple[str, str]]) -> tuple[str, ...] | None:
    """순환이 있으면 그 노드, 없으면 None을 돌려줍니다.

    노드는 간선 방향(제공자 → 소비자)을 따르고 가장 작은 id부터 시작하며 끝을
    닫지 않습니다. 간선의 노드가 `nodes`에 없으면 ValueError입니다.
    """
    return _prepare(_sorter(nodes, edges))


def _sorter(nodes: Iterable[str], edges: Iterable[tuple[str, str]]) -> TopologicalSorter[str]:
    """입력을 한 번만 읽어 정렬된 순서로 그래프를 만듭니다.

    간선의 노드가 `nodes`에 없으면 ValueError입니다. graphlib는 모르는 노드를
    자동으로 추가하므로 그 전에 거절합니다.
    """
    node_set = frozenset(nodes)
    pairs = sorted(set(edges))
    outside = sorted({node for pair in pairs for node in pair} - node_set)
    if outside:
        raise ValueError(f"간선의 노드가 nodes에 없습니다: {', '.join(outside)}")
    sorter: TopologicalSorter[str] = TopologicalSorter()
    for node in sorted(node_set):
        sorter.add(node)
    for provider, consumer in pairs:
        sorter.add(consumer, provider)
    return sorter


def _prepare(sorter: TopologicalSorter[str]) -> tuple[str, ...] | None:
    """`prepare()` 뒤 순환이 있으면 그 노드를, 없으면 None을 돌려줍니다."""
    try:
        sorter.prepare()
    except CycleError as e:
        return _cycle_nodes(e)
    return None


def _cycle_nodes(error: CycleError) -> tuple[str, ...]:
    """끝이 닫힌 순환(`CycleError.args[1]`)을 가장 작은 id부터 회전한 튜플로 바꿉니다."""
    # args[1]은 graphlib가 만든 list[str]이지만 타입은 Any로 열려 있습니다.
    closed: list[str] = error.args[1]
    cycle = closed[:-1]
    start = cycle.index(min(cycle))
    return tuple(cycle[start:] + cycle[:start])
