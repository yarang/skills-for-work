"""스캔과 소유권 병합의 결과 모델 (설계서 C8).

스캔을 수행하는 `rf.scan`·`rf.discover`·`rf.mirrors`와 모델만 쓰는 쪽(`rf.checks`,
`rf.decide`, `rf.rows`)이 함께 쓰는 선언만 둡니다. 모델만 필요한 쪽이 계산 코드를
import하지 않아도 되도록 잎 모듈로 분리했습니다(`rf.planmodel`과 같은 방식).
`rf.scan`은 `MirrorValue`·`UnitFacts`·`ScanResult`를 그대로 다시 내보내므로
`from rf.scan import UnitFacts`도 계속 동작합니다.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TypeAlias

from rf.manifests import ManifestKind
from rf.planmodel import BaselineInference
from rf.report import Mismatch, OpenQuestion
from rf.spec import Spec, Unit

# (매니페스트 종류, 내용). 읽지 못한 파일은 내용이 None입니다.
Manifests: TypeAlias = "Sequence[tuple[ManifestKind, str | None]]"


@dataclass(frozen=True, slots=True)
class MirrorValue:
    file: str
    key: str
    value: str | None


@dataclass(frozen=True, slots=True)
class UnitFacts:
    current: str | None
    mirror_values: tuple[MirrorValue, ...]
    package_name: str | None


@dataclass(frozen=True, slots=True)
class ScanResult:
    spec: Spec  # 병합된 메모리 명세 (파일에 쓰지 않음)
    facts: dict[str, UnitFacts]  # existing 단위 id → 사실
    mismatches: list[Mismatch]
    questions: list[OpenQuestion]
    inferred_baselines: list[BaselineInference] = field(default_factory=list)
    baseline_failure_reasons: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class UnitScan:
    """한 단위의 병합 중간 결과. facts는 existing 단위에만 있습니다."""

    unit: Unit
    manifests: Manifests  # 단위 디렉터리의 4종 (있는 것만)
    facts: UnitFacts | None
    mismatches: tuple[Mismatch, ...] = ()
    questions: tuple[OpenQuestion, ...] = ()
    inferred_baseline: BaselineInference | None = None
    baseline_failure_reason: str | None = None
