"""보고 공용 모델 (설계서 C3). plan.json에 그대로 실리는 잎 모델입니다.

모델 선언은 계약(스키마 문서 §3) 그대로이고, 모든 모델이 extra="forbid"입니다.
SEVERITY는 OpenQuestion.code의 수준을 정한 고정 표입니다.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Literal

from pydantic import BaseModel, ConfigDict

Severity = Literal["warn", "unverified"]
QuestionCode = Literal[
    "level-needs-estimate",  # warn  변경 행, 계약 일치 있음, 수준 미정 → 모델이 levels.json으로
    "level-needs-user",  # warn  변경 행, 계약 없음 또는 일치 파일 없음 → 사람이 고름 (D8)
    "estimate-ignored",  # warn  계약 불일치 행에 basis=estimate가 와서 무시함 (D8)
    "provider-level-pending",  # warn  제공자 수준 미정이라 소비자 범위 판정 보류
    "prerelease-bump",  # warn  사전 릴리스·local 버전은 사람이 올림 수준을 정함
    "undecided",  # warn  planned 단위의 version.file 미정
    "no-spec",  # warn  명세 없음, 스캔 추정으로 계획함
    "version-key-missing",  # warn  발견한 매니페스트에 버전 키가 없어 단위로 보지 않음
    "external-version-unknown",  # warn  externals.ref에서 버전을 못 뽑음
    "no-baseline",  # unverified  baseline이 없거나 rev가 없음
    "manifest-unreadable",  # unverified  명세 단위의 버전 파일이 없거나, 파싱 실패이거나, 키가 없음
    "git-unavailable",  # unverified
    "new-mode",  # unverified  명세도 매니페스트도 없음
    "rule-timeout",  # unverified  implicit 규칙이 시간 상한을 넘겨 그 단위의 남은 파일에 적용하지 못함
]
# C3 주석대로 warn 9개, unverified 5개입니다(A22). 잘못된 키는 mypy가, 누락은 인수 테스트가 잡습니다.
SEVERITY: Mapping[QuestionCode, Severity] = MappingProxyType(
    {
        "level-needs-estimate": "warn",
        "level-needs-user": "warn",
        "estimate-ignored": "warn",
        "provider-level-pending": "warn",
        "prerelease-bump": "warn",
        "undecided": "warn",
        "no-spec": "warn",
        "version-key-missing": "warn",
        "external-version-unknown": "warn",
        "no-baseline": "unverified",
        "manifest-unreadable": "unverified",
        "git-unavailable": "unverified",
        "new-mode": "unverified",
        "rule-timeout": "unverified",
    }
)


class OpenQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: QuestionCode
    unit: str | None = None
    message: str  # 사람이 읽는 문장. 테스트는 code와 unit으로 대조


class Mismatch(BaseModel):
    """추정값 ≠ 저작값."""

    model_config = ConfigDict(extra="forbid")

    unit: str
    field: Literal["version.current", "version.baseline", "depends_on.range"]
    authored: str
    scanned: str


CheckName = Literal[
    "provider-first",
    "consumer-range",
    "single-source",
    "one-commit-one-unit",
    "changed-same-version",
]


class CheckResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: CheckName
    result: Literal["pass", "warn", "block", "unverified"]
    target: str | None = None  # 단위 id, "소비자→제공자", "a, b" 등
    detail: str


class ValidationIssue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str  # C5의 코드 목록
    loc: str  # 예: "units[2].depends_on[0].range"
    message: str
    severity: Literal["error", "warning"]
