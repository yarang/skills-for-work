"""levels.json·plan.json의 모델과 직렬화 (설계서 C12, C13).

계획을 만드는 `rf.plan`과 계획을 그리는 `rf.render`가 함께 쓰는 선언만 둡니다. 모델만
필요한 `rf.render`는 계산이 든 `rf.plan`을 import하지 않아도 됩니다. `rf.plan`은 여기의
이름을 그대로 다시 내보내므로 `from rf.plan import Plan`도 계속 동작합니다.
어느 모델이나 extra="forbid"입니다.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from rf.errors import ReleaseFlowError
from rf.report import CheckResult, Mismatch, OpenQuestion

# ── C12. levels.json (모델이 쓰는 유일한 입력) ──


class LevelEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: Literal["major", "minor", "patch"]
    basis: Literal["estimate", "user"]
    why: str = Field(min_length=1)  # 빈 문자열 불가


class LevelsFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    levels: dict[str, LevelEntry]  # "schema"는 직접 꺼내 ==1인지 확인


# ── C13. plan.json ──

RowKind = Literal["변경", "전이", "신규"]

# `Level.why`의 값 하나: baseline 커밋의 트리에 단위 path가 없었다는 사실(A30·A31). 영향 분석·
# 계획·불변식(`rf.impact`·`rf.decide`·`rf.checks`)이 쓰고 계획표(`rf.render`)가 읽습니다.
ABSENT_FROM_BASELINE = "baseline에 없던 단위입니다"


class Level(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: Literal["major", "minor", "patch", "initial"] | None
    basis: Literal["fact", "estimate", "user"]  # "user"는 Q1
    why: str


class RangeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str
    range: str
    provider_to: str


class Row(BaseModel):
    model_config = ConfigDict(extra="forbid")

    row: int
    id: str
    path: str
    kind: RowKind
    depends_on_rows: list[int]
    layer: int
    from_version: str | None = Field(alias="from")
    to_version: str | None = Field(alias="to")
    level: Level
    tag: str | None
    changelog: str
    verify: str | None
    changed_files: list[str]
    range_updates: list[RangeUpdate]


class Unchanged(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    reason: str


class StructureUnit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    path: str
    manifest: str | None
    initial: str
    why: str | None


class StructureDep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str
    consumer: str
    range: str | None
    via: Literal["declared", "implicit"]


class Structure(BaseModel):
    model_config = ConfigDict(extra="forbid")

    units: list[StructureUnit]
    dependencies: list[StructureDep]
    undecided: list[str]


class BaselineInference(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unit: str
    baseline: str
    source: Literal["tag", "version-commit"]
    evidence: str


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = Field(alias="schema")
    mode: Literal["existing", "new"]
    spec_source: str  # "release-flow.toml" | 명세 경로 | "stdin" | "inferred" | "none"
    head: str | None
    verdict: Literal["pass", "warn", "unverified", "block"]
    rows: list[Row]
    checks: list[CheckResult]
    mismatches: list[Mismatch]
    unchanged: list[Unchanged]
    open_questions: list[OpenQuestion]
    structure: Structure | None  # mode == "new"일 때만
    baseline_inferences: list[BaselineInference] = Field(default_factory=list)


# ── 직렬화 ──


def dump_plan(plan: Plan) -> str:
    """UTF-8 JSON, indent=2, ensure_ascii=False, 필드 선언 순서, 끝 개행 1개."""
    # pydantic 2.14의 by_alias 기본값은 None(필드 이름)이라 JSON 키 "schema"·"from"·"to"를
    # 쓰려면 별칭을 명시해야 합니다.
    return plan.model_dump_json(indent=2, ensure_ascii=False, by_alias=True) + "\n"


def load_plan(text: str) -> Plan:
    """실패 → ReleaseFlowError."""
    try:
        return Plan.model_validate_json(text)
    except ValidationError as e:
        raise ReleaseFlowError(f"plan.json 형식이 맞지 않습니다: {e}") from e
