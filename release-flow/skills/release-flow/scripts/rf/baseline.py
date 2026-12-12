"""baseline 추정 (설계서 A39~A41, A45, A48, A52~A53, A55).

저작 baseline과 현재 버전 태그가 모두 없을 때,
③a. 이 단위의 `tag_format`에 맞는 태그 중 현재 버전 이하의 가장 높은 PEP 440 정규형 버전 태그
③b. 정본 매니페스트 이력(최대 100개)에서 현재 버전을 정한 커밋
순서로 baseline을 추정합니다. git 호출은 주입받은 `Git`으로만 합니다.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath

from packaging.version import Version

from rf.errors import ManifestParseError, VersionFormatError
from rf.gitq import Git
from rf.manifests import read_value
from rf.planmodel import BaselineInference
from rf.spec import Unit, effective_key
from rf.versions import _parse_version, check_version_format

logger = logging.getLogger(__name__)

_HISTORY_LIMIT = 100
_MAX_MANIFEST_BYTES = 1024 * 1024
_VERSION_MARKER = "\0__RF_VERSION__\0"


@dataclass(frozen=True, slots=True)
class BaselineOutcome:
    """baseline 추정 결과. 성공하면 inference, 실패하면 failure_reason이 채워집니다."""

    inference: BaselineInference | None = None
    failure_reason: str | None = None


def baseline_version(unit: Unit, baseline: str, git: Git) -> str | None:
    """baseline 시점 매니페스트의 버전. 파일이 없거나 읽지 못하거나 쓸 수 없는 형식이면 None입니다.

    None은 `changed_same_version`이 unverified로 보고합니다(C11). 여기서는 별도
    질문을 내지 않고 원인은 로그에만 남깁니다. 본문이 1 MiB를 넘거나(A53),
    쓸 수 없는 형식(PEP 440이 아니거나 release가 네 자리 이상, A52)은 현재 버전을
    읽을 때(`rf.repofs`·`rf.scan`)와 같은 기준입니다.
    """
    file, key = unit.version.file, effective_key(unit)
    if file is None or key is None:
        return None
    text = git.show(baseline, str(PurePosixPath(unit.path) / file))
    if text is None:
        return None
    if _exceeds_max_bytes(text):
        logger.warning(
            "%s의 baseline %s 매니페스트가 크기 상한(%d바이트)을 넘었습니다",
            unit.id,
            baseline,
            _MAX_MANIFEST_BYTES,
        )
        return None
    try:
        value = read_value(text, file, key)
        if value is not None:
            check_version_format(value)
    except ManifestParseError as e:
        logger.warning("%s의 baseline %s 매니페스트를 읽을 수 없습니다: %s", unit.id, baseline, e)
        return None
    except VersionFormatError as e:
        logger.warning(
            "%s의 baseline %s 매니페스트 버전을 쓸 수 없습니다: %s", unit.id, baseline, e
        )
        return None
    return value


def infer_baseline(
    unit: Unit,
    current: str | None,
    tag_format: str,
    git: Git,
    tags: Sequence[str],
) -> BaselineOutcome:
    """③a(가장 높은 태그) → ③b(버전을 정한 커밋) 순서로 baseline을 추정합니다."""
    if current is None:
        return BaselineOutcome()
    current_ver = _parse_pep440(current)
    if current_ver is None:
        return BaselineOutcome()
    from_tag = _infer_from_tags(unit, current_ver, tag_format, tags)
    if from_tag is not None:
        return BaselineOutcome(inference=from_tag)
    return _infer_from_history(unit, current, current_ver, git)


def _infer_from_tags(
    unit: Unit, current_ver: Version, tag_format: str, tags: Sequence[str]
) -> BaselineInference | None:
    """A40·A55: `tag_format`에 맞는 태그 중 PEP 440 정규형 버전이 가장 높고 현재 이하인 것을 고릅니다."""
    template = tag_format.format(id=unit.id, version=_VERSION_MARKER)
    if _VERSION_MARKER not in template:
        return None
    prefix, suffix = template.split(_VERSION_MARKER, 1)
    candidates: list[tuple[Version, str]] = []
    for tag in tags:
        candidate = _extract_version(tag, prefix, suffix)
        if candidate is None:
            continue
        parsed = _parse_canonical_pep440(candidate)
        if parsed is not None and parsed <= current_ver:
            candidates.append((parsed, tag))
    if not candidates:
        return None
    _, best_tag = max(candidates, key=lambda pair: (pair[0], pair[1]))
    return BaselineInference(
        unit=unit.id,
        baseline=best_tag,
        source="tag",
        evidence=f"태그 {best_tag} (가장 높은 버전)",
    )


def _extract_version(tag: str, prefix: str, suffix: str) -> str | None:
    """정규식 없이 앞·뒤 문자열 비교로 태그에서 버전 후보를 뽑습니다 (A40)."""
    if len(tag) <= len(prefix) + len(suffix):
        return None
    if not tag.startswith(prefix):
        return None
    if suffix and not tag.endswith(suffix):
        return None
    end = len(tag) - len(suffix) if suffix else len(tag)
    return tag[len(prefix) : end]


def _infer_from_history(
    unit: Unit, current: str, current_ver: Version, git: Git
) -> BaselineOutcome:
    """A41·A48: 정본 매니페스트 이력에서 현재 버전을 정한 커밋을 찾습니다."""
    if unit.version.file is None:
        return BaselineOutcome(failure_reason="정본 매니페스트가 없습니다")
    manifest_path = str(PurePosixPath(unit.path) / unit.version.file)
    commits = git.file_commits(manifest_path, _HISTORY_LIMIT)
    if not commits:
        return BaselineOutcome(failure_reason="정본 매니페스트의 커밋 이력이 없습니다")
    last_matching: str | None = None
    for index, sha in enumerate(commits):
        ver_str = baseline_version(unit, sha, git)
        if ver_str is None:
            return BaselineOutcome(
                failure_reason=f"커밋 {sha[:7]}의 매니페스트 버전을 읽을 수 없습니다"
            )
        parsed = _parse_pep440(ver_str)
        if parsed is None:
            return BaselineOutcome(
                failure_reason=f"커밋 {sha[:7]}의 버전 {ver_str!r}이 PEP 440 형식이 아닙니다"
            )
        if parsed == current_ver:
            last_matching = sha
            continue
        if index == 0:
            return BaselineOutcome(
                failure_reason=(
                    f"가장 새 커밋 {sha[:7]}의 버전({ver_str})이 현재({current})와 다릅니다"
                )
            )
        assert last_matching is not None
        return _commit_outcome(unit.id, current, last_matching)
    if len(commits) >= _HISTORY_LIMIT:
        return BaselineOutcome(failure_reason=f"이력이 {_HISTORY_LIMIT}개를 넘어 이어집니다")
    if git.is_shallow():
        return BaselineOutcome(failure_reason="얕은 저장소여서 이력 끝까지 확인하지 못했습니다")
    assert last_matching is not None
    return _commit_outcome(unit.id, current, last_matching)


def _commit_outcome(unit_id: str, current: str, sha: str) -> BaselineOutcome:
    return BaselineOutcome(
        inference=BaselineInference(
            unit=unit_id,
            baseline=sha,
            source="version-commit",
            evidence=f"버전 키를 {current}으로 정한 커밋 {sha[:7]}",
        )
    )


def _exceeds_max_bytes(text: str) -> bool:
    """UTF-8 인코딩 크기가 1 MiB(1,048,576바이트)를 넘는지 확인합니다 (A53)."""
    if len(text) > _MAX_MANIFEST_BYTES:
        return True
    return len(text.encode("utf-8")) > _MAX_MANIFEST_BYTES


def _parse_pep440(value: str) -> Version | None:
    try:
        return _parse_version(value)
    except VersionFormatError:
        return None


def _parse_canonical_pep440(value: str) -> Version | None:
    """PEP 440으로 읽히고 정규형(`str(Version(v)) == v`)일 때만 Version을 돌려줍니다 (A55)."""
    parsed = _parse_pep440(value)
    if parsed is None or str(parsed) != value:
        return None
    return parsed
