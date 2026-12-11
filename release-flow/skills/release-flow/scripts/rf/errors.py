"""에러 계층 (설계서 C2).

`ReleaseFlowError` 하나를 기반으로 하고 CLI가 각 예외를 종료 코드로 바꿉니다 (C15).
`SpecError`는 `issues`에 검증 이슈를, `CycleFoundError`는 `nodes`에 순환 노드를 담습니다.
"""

from __future__ import annotations

from rf.report import ValidationIssue


class ReleaseFlowError(Exception):
    """기반."""


class SpecError(ReleaseFlowError):
    """명세 파싱·검증 실패 → 종료 2."""

    issues: list[ValidationIssue]

    def __init__(self, issues: list[ValidationIssue], message: str = "") -> None:
        super().__init__(message)
        self.issues = issues


class LevelsError(ReleaseFlowError):
    """levels.json 규칙 위반 → 종료 2."""


class VersionFormatError(ReleaseFlowError):
    """PEP 440으로 못 읽음."""


class RangeSyntaxError(ReleaseFlowError):
    """정규화 뒤에도 SpecifierSet이 못 읽음."""


class PrereleaseBumpError(ReleaseFlowError):
    """pre·dev·local 세그먼트가 있는 버전의 올림."""


class ManifestParseError(ReleaseFlowError):
    """JSON·TOML 파싱 실패, 지원하지 않는 형식."""


class GitError(ReleaseFlowError):
    """git 명령 실패, 잘못된 rev."""


class GitUnavailableError(GitError):
    """git 실행 파일 없음, 저장소 아님."""


class CycleFoundError(ReleaseFlowError):
    """닫지 않은 순환 노드. 가장 작은 id부터 회전."""

    nodes: tuple[str, ...]

    def __init__(self, nodes: tuple[str, ...], message: str = "") -> None:
        super().__init__(message)
        self.nodes = nodes
