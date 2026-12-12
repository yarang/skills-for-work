"""중첩 매니페스트를 미러로 접기 (설계서 「실사용 시험 반영 설계」 A28).

`rf.discover.discover_spec`이 모은 단위 후보 가운데, 다른 후보의 path 아래에 있고 정본이
plugin.json이 아니며 버전 값이 같은 후보는 단위가 아니라 그 단위의 미러입니다. 플러그인과
그 안의 패키지가 같은 버전으로 함께 검나는 경우가 많아서, 둘을 단위로 두면
`one-commit-one-unit` 경고가 납니다.

"버전이 같으면 미러"는 추정입니다. 서로 무관한 중첩 패키지가 우연히 같은 버전일 수 있어
plugin.json은 합치지 않고, 합친 사실은 정보 로그로 남깁니다. 후보를 모으는 일은
`rf.discover`가 하고 여기서는 모은 후보를 나누기만 하므로 저장소를 읽지 않습니다.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath

from rf.manifests import MANIFEST_KINDS, ManifestKind
from rf.spec import FileKey

logger = logging.getLogger(__name__)

# 정본이 plugin.json인 후보는 합치지 않습니다(A28 ①). 플러그인은 따로 배포·설치하는 단위이고
# 그 안의 패키지와 버전이 우연히 같을 수 있습니다. MANIFEST_KINDS의 첫 번째가 plugin.json입니다(C6).
_PLUGIN_JSON = MANIFEST_KINDS[0].file


@dataclass(frozen=True, slots=True)
class Candidate:
    """단위 후보 하나: 버전을 읽은 디렉터리. A28의 상위 후보 A와 하위 후보 B 둘 다입니다."""

    path: str
    source: ManifestKind  # 정본
    version: str
    name: str | None  # 정본의 이름


@dataclass(frozen=True, slots=True)
class Placement:
    """후보를 단위와 중첩 미러로 나눈 결과. 둘 다 입력한 순서(계약 보완 A10)입니다."""

    units: list[Candidate]
    mirrors: dict[str, list[FileKey]]  # 단위 path → 그 단위의 중첩 미러


def place(candidates: Sequence[Candidate]) -> Placement:
    """후보들을 단위와 중첩 미러로 나눕니다.

    후보 B의 가장 가까운 상위 후보가 있고, B의 정본이 plugin.json이 아니며, B의 버전이 그
    상위 후보가 속한 단위의 버전과 같으면 B는 그 단위의 미러입니다. 미러로 접힌 후보 아래의
    후보는 같은 단위에 이어 붙으므로, 3단 중첩은 가장 가까운 상위 후보가 속한 단위의
    미러입니다. 버전이 다르거나 정본이 plugin.json인 후보, 상위 후보가 없는 후보(상위
    디렉터리가 버전을 읽지 못해 후보가 아닌 경우 포함)는 단위로 남습니다.
    """
    by_path = {candidate.path: candidate for candidate in candidates}
    hosts = _hosts(candidates, by_path)
    units: list[Candidate] = []
    mirrors: dict[str, list[FileKey]] = {}
    for candidate in candidates:
        host = hosts[candidate.path]
        if host == candidate.path:
            units.append(candidate)
        else:
            mirrors.setdefault(host, []).append(_mirror_key(by_path[host], candidate))
    return Placement(units, mirrors)


def _hosts(candidates: Sequence[Candidate], by_path: Mapping[str, Candidate]) -> dict[str, str]:
    """후보 path → 후보가 속하는 단위의 path. 단위로 남으면 자기 path, 미러로 접히면 붙는 단위의 path.

    얕은 후보부터 봅니다. 그래야 어떤 후보를 볼 때 그 상위 후보가 단위로 남았는지 미러로
    접혔는지 이미 알고, 접혔다면 그 단위에 이어 붙일 수 있습니다.
    """
    hosts: dict[str, str] = {}
    for candidate in sorted(candidates, key=_depth):
        unit = _ancestor_unit(candidate, by_path, hosts)
        if unit is not None and _folds(candidate, unit):
            hosts[candidate.path] = unit.path
            logger.info(
                "%s 단위와 버전이 같은 중첩 매니페스트 %s/%s을(를) 단위로 두지 않고 "
                "미러로 둡니다 (버전 %s)",
                unit.path,
                candidate.path,
                candidate.source.file,
                candidate.version,
            )
        else:
            hosts[candidate.path] = candidate.path
    return hosts


def _depth(candidate: Candidate) -> int:
    return len(PurePosixPath(candidate.path).parts)


def _ancestor_unit(
    candidate: Candidate, by_path: Mapping[str, Candidate], hosts: Mapping[str, str]
) -> Candidate | None:
    """candidate의 가장 가까운 상위 후보가 속한 단위. 상위 후보가 없으면 None.

    가까운 쪽부터 위로 올라가며 후보인 디렉터리를 찾습니다. 버전을 읽지 못한 디렉터리는
    후보가 아니므로 지나쳐 그 위의 후보를 봅니다.
    """
    for parent in PurePosixPath(candidate.path).parents:
        if parent.as_posix() in by_path:
            return by_path[hosts[parent.as_posix()]]
    return None


def _folds(candidate: Candidate, unit: Candidate) -> bool:
    """candidate가 unit의 미러로 접히는지(A28 ①③).

    ② "둘 다 버전을 읽을 수 있다"는 둘 다 후보라는 것으로 이미 확인했습니다. 버전 값은
    표기까지 포함해 같아야 합니다. `single-source`가 미러 값을 정본과 표기 그대로
    비교하므로(C11), 표기만 다른 버전을 합치면 곧바로 막힙니다.
    """
    return candidate.source.file != _PLUGIN_JSON and candidate.version == unit.version


def _mirror_key(unit: Candidate, candidate: Candidate) -> FileKey:
    """candidate의 정본을 unit 기준 상대 경로로 나타낸 미러 키(예: "sub/pyproject.toml")."""
    relative = PurePosixPath(candidate.path).relative_to(unit.path)
    return FileKey(file=(relative / candidate.source.file).as_posix(), key=candidate.source.key)
