"""명세 모델과 파싱·검증 (설계서 C5).

모델 선언은 계약(스키마 문서 §3) 그대로이고, 모든 모델이 extra="forbid"입니다.
`parse_spec`이 TOML을 모델로 바꾸고 `validate_spec`이 뜻대로인지 검사합니다. 순환은
여기서 보지 않고 `rf.graph`가 봅니다.
"""

from __future__ import annotations

import re
import tomllib
from collections import Counter
from collections.abc import Iterable
from pathlib import PurePosixPath
from string import Formatter
from typing import Literal

import regex  # type: ignore[import-untyped]  # py.typed 없이 배포됨
from pydantic import BaseModel, ConfigDict, ValidationError

from rf.errors import RangeSyntaxError, SpecError, VersionFormatError
from rf.manifests import default_key
from rf.report import ValidationIssue
from rf.versions import canonical, check_range_syntax

_DEFAULT_INITIAL = "0.1.0"
_SUPPORTED_ROOT = "."
# C5: id는 ^[a-z0-9][a-z0-9._-]*$ 입니다. fullmatch라 개행으로 끝나는 id도 거릅니다.
_ID = re.compile(r"[a-z0-9][a-z0-9._-]*")
_TAG_FIELDS = frozenset({"id", "version"})
_SCOPE_FIELDS = frozenset({"id"})


class Project(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    root: str = "."


class Conventions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_scheme: Literal["semver"] = "semver"
    pre_1_0_breaking: Literal["minor", "major"] = "minor"
    tag_format: str = "{id}-v{version}"
    changelog: str = "CHANGELOG.md"
    commit_scope: str = "{id}"


class FileKey(BaseModel):
    model_config = ConfigDict(extra="forbid")

    file: str
    key: str


class VersionSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    file: str | None = None
    key: str | None = None
    initial: str | None = None
    current: str | None = None
    baseline: str | None = None
    mirrors: list[FileKey] = []


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")

    public: list[str]


class Check(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verify: str | None = None


class Dependency(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unit: str
    range: str | None = None
    via: Literal["declared", "implicit"]
    note: str | None = None


class Unit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    path: str
    kind: str | None = None
    status: Literal["existing", "planned"] = "existing"
    why: str | None = None
    version: VersionSpec
    contract: Contract | None = None
    check: Check | None = None
    depends_on: list[Dependency] = []


class External(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    ref: str


class ImplicitRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    files: list[str]
    pattern: str


class Spec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project: Project
    conventions: Conventions = Conventions()
    units: list[Unit]
    externals: list[External] = []
    implicit_rules: list[ImplicitRule] = []


def parse_spec(text: str) -> Spec:
    """tomllib 실패 → SpecError[toml-syntax]. schema 확인 뒤 Spec.model_validate."""
    document = _load_toml(text)
    raw_schema = document.get("schema")
    if not _is_schema_one(raw_schema):
        raise SpecError(
            [_issue("schema-version", "", f"schema는 정수 1이어야 합니다: {raw_schema!r}")]
        )
    fields = {key: value for key, value in document.items() if key != "schema"}
    try:
        return Spec.model_validate(fields)
    except ValidationError as e:
        raise SpecError(_schema_issues(e)) from e


def validate_spec(spec: Spec) -> list[ValidationIssue]:
    """의미 검사. 순환은 여기서 보지 않습니다(graph가 봄).

    id는 units와 externals가 한 이름공간을 씁니다(C5 unknown-unit). 형식과 중복 검사가
    둘 다에 같은 규칙으로 적용되고, 한쪽의 id가 다른 쪽과 같아도 중복입니다.
    """
    issues: list[ValidationIssue] = []
    if spec.project.root != _SUPPORTED_ROOT:
        root = spec.project.root
        issues.append(
            _issue("unsupported-root", "project.root", f'root는 "."만 지원합니다: {root!r}')
        )
    all_ids = [unit.id for unit in spec.units] + [external.id for external in spec.externals]
    known_ids = set(all_ids)
    repeated_ids = _repeated(all_ids)
    repeated_paths = _repeated(_normalize_path(unit.path) for unit in spec.units)
    for index, unit in enumerate(spec.units):
        issues.extend(
            _unit_issues(f"units[{index}]", unit, known_ids, repeated_ids, repeated_paths)
        )
    for index, external in enumerate(spec.externals):
        issues.extend(_id_issues(f"externals[{index}]", external.id, repeated_ids))
    issues.extend(_conventions_issues(spec.conventions))
    issues.extend(_rule_issues(spec.implicit_rules))
    return issues


def effective_key(unit: Unit) -> str | None:
    """key가 있으면 key, 없으면 manifests.default_key(file)."""
    if unit.version.key is not None:
        return unit.version.key
    if unit.version.file is None:
        return None
    return default_key(unit.version.file)


def effective_initial(unit: Unit) -> str:
    """planned 단위: initial 또는 "0.1.0"."""
    if unit.version.initial is not None:
        return unit.version.initial
    return _DEFAULT_INITIAL


# ── parse_spec 보조 ──


def _load_toml(text: str) -> dict[str, object]:
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise SpecError([_issue("toml-syntax", "", f"TOML을 읽을 수 없습니다: {e}")]) from e


def _is_schema_one(raw: object) -> bool:
    """schema는 정수 1이어야 합니다. TOML의 true는 Python에서 1과 같으므로 따로 거릅니다."""
    return isinstance(raw, int) and not isinstance(raw, bool) and raw == 1


def _schema_issues(exc: ValidationError) -> list[ValidationIssue]:
    return [_issue("schema", _format_loc(error["loc"]), error["msg"]) for error in exc.errors()]


def _format_loc(loc: tuple[str | int, ...]) -> str:
    """pydantic의 loc를 "units[2].depends_on[0].range" 꼴로 바꿉니다."""
    parts: list[str] = []
    for item in loc:
        if isinstance(item, str):
            parts.append(f".{item}" if parts else item)
        else:
            parts.append(f"[{item}]")
    return "".join(parts)


def _issue(
    code: str, loc: str, message: str, severity: Literal["error", "warning"] = "error"
) -> ValidationIssue:
    return ValidationIssue(code=code, loc=loc, message=message, severity=severity)


# ── validate_spec 보조: 단위 ──


def _unit_issues(
    prefix: str,
    unit: Unit,
    known_ids: set[str],
    repeated_ids: set[str],
    repeated_paths: set[str],
) -> list[ValidationIssue]:
    issues = _identity_issues(prefix, unit, repeated_ids, repeated_paths)
    issues.extend(_version_issues(prefix, unit))
    issues.extend(_dependency_issues(prefix, unit, known_ids))
    return issues


def _identity_issues(
    prefix: str, unit: Unit, repeated_ids: set[str], repeated_paths: set[str]
) -> list[ValidationIssue]:
    """id 형식과 중복, path의 중복과 안전성."""
    issues = _id_issues(prefix, unit.id, repeated_ids)
    if _normalize_path(unit.path) in repeated_paths:
        issues.append(
            _issue(
                "duplicate-path", f"{prefix}.path", f"같은 path가 둘 이상 있습니다: {unit.path!r}"
            )
        )
    issues.extend(_unsafe_path_issues(f"{prefix}.path", unit.path))
    return issues


def _id_issues(prefix: str, entity_id: str, repeated_ids: set[str]) -> list[ValidationIssue]:
    """id의 형식과 중복. units와 externals가 같은 규칙을 쓰므로 loc의 앞부분(prefix)만 다릅니다."""
    issues: list[ValidationIssue] = []
    if _ID.fullmatch(entity_id) is None:
        issues.append(_issue("invalid-id", f"{prefix}.id", f"id 형식이 아닙니다: {entity_id!r}"))
    if entity_id in repeated_ids:
        issues.append(
            _issue("duplicate-id", f"{prefix}.id", f"같은 id가 둘 이상 있습니다: {entity_id!r}")
        )
    return issues


def _version_issues(prefix: str, unit: Unit) -> list[ValidationIssue]:
    """버전 파일·키(상태별), 경로의 안전성, initial·current 형식. baseline은 태그·커밋도
    되므로 보지 않습니다.

    미러의 file도 단위 디렉터리 밖으로 나가면 안 되므로 version.file과 같은 규칙으로
    봅니다. 중첩 미러(A29)는 file에 "/"가 들어가지만 ".."·절대 경로는 아닙니다.
    """
    issues = _version_file_issues(prefix, unit)
    if unit.version.file is not None:
        issues.extend(_unsafe_path_issues(f"{prefix}.version.file", unit.version.file))
    for index, mirror in enumerate(unit.version.mirrors):
        issues.extend(_unsafe_path_issues(f"{prefix}.version.mirrors[{index}].file", mirror.file))
    issues.extend(_version_format_issues(f"{prefix}.version.initial", unit.version.initial))
    issues.extend(_version_format_issues(f"{prefix}.version.current", unit.version.current))
    return issues


def _version_file_issues(prefix: str, unit: Unit) -> list[ValidationIssue]:
    """existing 단위는 version.file과 키가 있어야 합니다. planned 단위는 없으면 undecided(warning)."""
    file_loc = f"{prefix}.version.file"
    if unit.version.file is None:
        if unit.status == "planned":
            message = "planned 단위의 version.file이 정해지지 않았습니다"
            return [_issue("undecided", file_loc, message, "warning")]
        return [
            _issue("missing-version-file", file_loc, "existing 단위에는 version.file이 필요합니다")
        ]
    if unit.status == "existing" and effective_key(unit) is None:
        message = f"버전 키를 정할 수 없습니다. key가 없고 {unit.version.file!r}은(는) 알려진 매니페스트가 아닙니다."
        return [_issue("missing-version-file", f"{prefix}.version.key", message)]
    return []


def _version_format_issues(loc: str, raw: str | None) -> list[ValidationIssue]:
    if raw is None:
        return []
    try:
        canonical(raw)
    except VersionFormatError as e:
        return [_issue("invalid-version", loc, str(e))]
    return []


def _dependency_issues(prefix: str, unit: Unit, known_ids: set[str]) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    for index, dependency in enumerate(unit.depends_on):
        loc = f"{prefix}.depends_on[{index}]"
        if dependency.unit == unit.id:
            issues.append(
                _issue("self-dependency", f"{loc}.unit", f"자기 자신에 의존합니다: {unit.id!r}")
            )
        elif dependency.unit not in known_ids:
            issues.append(
                _issue("unknown-unit", f"{loc}.unit", f"알 수 없는 단위입니다: {dependency.unit!r}")
            )
        if dependency.range is not None:
            issues.extend(_range_issues(f"{loc}.range", dependency.range))
    return issues


def _range_issues(loc: str, range_text: str) -> list[ValidationIssue]:
    try:
        check_range_syntax(range_text)
    except RangeSyntaxError as e:
        return [_issue("invalid-range", loc, str(e))]
    return []


def _unsafe_path_issues(loc: str, path: str) -> list[ValidationIssue]:
    """절대 경로이거나 ".." 구성요소가 있으면 unsafe-path."""
    pure = PurePosixPath(path)
    if pure.is_absolute() or ".." in pure.parts:
        return [_issue("unsafe-path", loc, f'절대 경로이거나 ".."가 들어 있습니다: {path!r}')]
    return []


def _repeated(values: Iterable[str]) -> set[str]:
    """두 번 이상 나오는 값만 돌려줍니다."""
    counts = Counter(values)
    return {value for value, count in counts.items() if count > 1}


def _normalize_path(path: str) -> str:
    """중복 비교용 경로. posix 규칙이고 끝 "/"가 없습니다."""
    return str(PurePosixPath(path))


# ── validate_spec 보조: 관례와 암시 규칙 ──


def _conventions_issues(conventions: Conventions) -> list[ValidationIssue]:
    """tag_format은 {id}·{version}, commit_scope는 {id}만 자리 표시자로 쓸 수 있습니다.
    자리 표시자는 이름만 쓸 수 있고 서식 지정·변환 지정자는 쓸 수 없습니다."""
    issues = _template_issues("conventions.tag_format", conventions.tag_format, _TAG_FIELDS)
    issues.extend(
        _template_issues("conventions.commit_scope", conventions.commit_scope, _SCOPE_FIELDS)
    )
    return issues


def _template_issues(loc: str, template: str, allowed: frozenset[str]) -> list[ValidationIssue]:
    """허용된 이름의, 이름만 쓴 자리 표시자만 통과합니다.

    서식 지정(`{id:{x}}`, `{id:>6}`)이나 변환 지정자(`{id!r}`)가 붙으면 `{id}`·`{version}`
    밖의 자리 표시자로 봅니다. 검증이 통과시키면 `tag_format.format`이 `ValueError`·`KeyError`로
    끝나거나 다른 값을 만들므로, 여기서 invalid-template으로 막습니다.
    """
    try:
        fields = [
            (name, format_spec, conversion)
            for _, name, format_spec, conversion in Formatter().parse(template)
            if name is not None
        ]
    except ValueError as e:
        return [_issue("invalid-template", loc, f"템플릿을 읽을 수 없습니다: {e}")]
    outside = {name for name, _, _ in fields} - allowed
    if outside:
        return [
            _issue(
                "invalid-template",
                loc,
                f"쓸 수 있는 자리 표시자는 {sorted(allowed)}뿐입니다: {sorted(outside)}",
            )
        ]
    decorated = {name for name, format_spec, conversion in fields if format_spec or conversion}
    if decorated:
        return [
            _issue(
                "invalid-template",
                loc,
                f"자리 표시자는 이름만 쓸 수 있습니다(서식·변환 지정자 불가): {sorted(decorated)}",
            )
        ]
    return []


def _rule_issues(rules: list[ImplicitRule]) -> list[ValidationIssue]:
    """패턴을 `regex`로 컴파일해 보고 (A20) `unit` 이름 그룹이 있는지 봅니다.

    실행도 `regex`로 하므로(rf.scan) 검증도 같은 엔진으로 합니다. `regex.error`는 `re.error`의
    하위 클래스가 아니어서 따로 잡습니다.
    """
    issues: list[ValidationIssue] = []
    for index, rule in enumerate(rules):
        loc = f"implicit_rules[{index}].pattern"
        try:
            compiled = regex.compile(rule.pattern)
        except regex.error as e:
            issues.append(_issue("invalid-pattern", loc, f"정규식을 컴파일할 수 없습니다: {e}"))
            continue
        if "unit" not in compiled.groupindex:
            issues.append(_issue("invalid-pattern", loc, "이름 그룹 (?P<unit>...)이 없습니다"))
    return issues
