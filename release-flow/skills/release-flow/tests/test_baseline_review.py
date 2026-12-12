"""행 11 리뷰 반영(A52~A55) 인수 테스트.

설계서 「행 11 리뷰 반영 (code·security, 2026-12-12)」의 A52~A55를 검증합니다.
- A52: 깊은 중첩(`'[' * 100000` 등)의 `RecursionError` → `ManifestParseError`,
  과다 자릿수 버전(`'1' * 5000`)의 `ValueError` → `VersionFormatError`,
  `baseline.baseline_version`의 None 반환 및 추정 실패(A41 「읽지 못함」 문구),
  `scan`의 현재 버전 `'1' * 5000` 처리(`manifest-unreadable` 질문).
- A53: 과거 커밋 매니페스트 크기 상한 1 MiB(1,048,576바이트) 경계 2종
  (정확히 1,048,576바이트는 읽고, 1,048,577바이트·멀티바이트 초과분은 None + 실패 이유 동일).
- A54: `SubprocessGit.file_commits`가 `--no-show-signature --no-color`를 전달하고,
  40·64자리 16진 sha가 아닌 줄(`gpg: ...` 등)이 섞이면 `GitError`.
- A55: 태그 후보 버전이 PEP 440 정규형(`str(Version(c)) == c`)일 때만 후보이며,
  `v1.0.0`·`1.0-1`·`1.0_dev1` 같은 비정규 태그는 무시하고 정규형 태그가 없으면 ③b(이력)로 넘어감.
"""

from __future__ import annotations

import json
import shlex
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import pytest
from rf.baseline import baseline_version
from rf.errors import GitError, GitUnavailableError, ManifestParseError, VersionFormatError
from rf.gitq import Git, SubprocessGit
from rf.manifests import declared_dependencies, read_package_name, read_value
from rf.plan import Plan, build_plan, exit_code
from rf.scan import merge_scan
from rf.spec import Project, Spec, Unit, VersionSpec
from rf.versions import bump, canonical, default_range, level_between, range_contains

HEAD_SHA = "f" * 40
MIB = 1_048_576
DEEP_JSON = "[" * 100_000
DEEP_TOML_BARE = "[" * 100_000
DEEP_TOML_ARRAY = "a = " + "[" * 100_000
HUGE_VERSION = "1" * 5_000
_LIMIT = 100
_NO_BASELINE_PREFIX_FMT = (
    "{unit}에 baseline이 없어 변경을 비교할 수 없습니다 "
    "(태그가 없고 버전을 정한 커밋도 찾지 못했습니다: "
)


class FakeGit:
    """Git 프로토콜 가짜 구현. 커밋 이력 조회 내역(`commit_queries`)을 기록합니다."""

    def __init__(
        self,
        *,
        tags: Sequence[str] = (),
        blobs: Mapping[tuple[str, str], str] | None = None,
        commits: Mapping[str, Sequence[str]] | None = None,
        changes: Mapping[str, Sequence[str]] | None = None,
        shallow: bool = False,
    ) -> None:
        self._tags = sorted(tags)
        self._blobs = dict(blobs or {})
        self._commits = {path: list(shas) for path, shas in (commits or {}).items()}
        self._changes = {base: sorted(files) for base, files in (changes or {}).items()}
        self._shallow = shallow
        self.commit_queries: list[tuple[str, int]] = []

    def head(self) -> str:
        return HEAD_SHA

    def tags(self) -> list[str]:
        return list(self._tags)

    def rev_exists(self, rev: str) -> bool:
        known = {"HEAD", *self._tags, *self._changes}
        known.update(r for r, _ in self._blobs)
        for shas in self._commits.values():
            known.update(shas)
        return rev in known

    def changed_files(self, base: str, path: str) -> list[str]:
        files = self._changes.get(base, [])
        if path == ".":
            return list(files)
        prefix = path.rstrip("/") + "/"
        return [file for file in files if file.startswith(prefix)]

    def show(self, rev: str, file: str) -> str | None:
        return self._blobs.get((rev, file))

    def has_path(self, rev: str, path: str) -> bool:
        return True

    def file_commits(self, path: str, limit: int) -> list[str]:
        self.commit_queries.append((path, limit))
        return self._commits.get(path, [])[:limit]

    def is_shallow(self) -> bool:
        return self._shallow


def _git(fake: FakeGit) -> Git:
    git: Git = fake
    return git


# ── 공통 도우미 ──


def _sha(n: int) -> str:
    return f"{n:040x}"


def _pkg(name: str, version: str) -> str:
    return json.dumps({"name": name, "version": version}, indent=2) + "\n"


def _pyproject(name: str, version: str) -> str:
    return f'[project]\nname = "{name}"\nversion = "{version}"\n'


def _padded_pkg(name: str, version: str, target_bytes: int) -> str:
    """UTF-8 인코딩 크기가 정확히 `target_bytes`인 유효한 package.json을 만듭니다."""
    prefix = f'{{"name": "{name}", "version": "{version}", "pad": "'
    suffix = '"}\n'
    pad_len = target_bytes - len(prefix.encode("utf-8")) - len(suffix.encode("utf-8"))
    assert pad_len >= 0
    text = prefix + ("x" * pad_len) + suffix
    assert len(text.encode("utf-8")) == target_bytes
    return text


def _padded_pyproject(name: str, version: str, target_bytes: int) -> str:
    """UTF-8 인코딩 크기가 정확히 `target_bytes`인 유효한 pyproject.toml을 만듭니다."""
    prefix = f'[project]\nname = "{name}"\nversion = "{version}"\ndescription = "'
    suffix = '"\n'
    pad_len = target_bytes - len(prefix.encode("utf-8")) - len(suffix.encode("utf-8"))
    assert pad_len >= 0
    text = prefix + ("x" * pad_len) + suffix
    assert len(text.encode("utf-8")) == target_bytes
    return text


def _multibyte_over_1mib_pkg(name: str, version: str) -> str:
    """문자 수는 1 MiB 미만이지만 UTF-8 바이트 수는 1 MiB를 넘는 유효한 package.json."""
    # '가'는 1문자 = 3바이트. 400,000문자 → 1,200,000바이트 (> 1,048,576).
    text = f'{{"name": "{name}", "version": "{version}", "pad": "' + ("가" * 400_000) + '"}\n'
    assert len(text) < MIB
    assert len(text.encode("utf-8")) > MIB
    return text


def _repo(root: Path, files: Mapping[str, str]) -> Path:
    repo = root / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    for rel, text in files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return repo


def _unit_toml(unit_id: str, file: str = "package.json") -> str:
    return (
        f'\n[[units]]\nid = "{unit_id}"\npath = "{unit_id}"\n  [units.version]\n  file = "{file}"\n'
    )


def _spec_toml(unit_toml: str, *, tag_format: str | None = None) -> str:
    head = 'schema = 1\n\n[project]\nname = "repo"\n'
    if tag_format is not None:
        head += f'\n[conventions]\ntag_format = "{tag_format}"\n'
    return head + unit_toml


def _unit_model(file: str = "package.json", key: str | None = None) -> Unit:
    return Unit(id="a", path="a", version=VersionSpec(file=file, key=key))


def _extract_a45_reason(plan: Plan, unit_id: str = "a") -> str:
    found = [
        q.message for q in plan.open_questions if q.code == "no-baseline" and q.unit == unit_id
    ]
    assert len(found) == 1, (
        f"{unit_id}의 no-baseline 질문이 1건이어야 합니다: {plan.open_questions}"
    )
    message = found[0]
    prefix = _NO_BASELINE_PREFIX_FMT.format(unit=unit_id)
    assert message.startswith(prefix), message
    assert message.endswith(")"), message
    reason = message.removeprefix(prefix).removesuffix(")")
    assert reason.strip() != "", message
    return reason


def _unreadable_reference_reason(tmp_path: Path) -> str:
    """기존 A41 「읽지 못하는 커밋」(`{ broken`)의 이유 문구를 기준값으로 얻습니다."""
    c1, c2 = _sha(1), _sha(2)
    repo = _repo(tmp_path / "ref", {"a/package.json": _pkg("a", "0.2.0")})
    fake = FakeGit(
        commits={"a/package.json": [c2, c1]},
        blobs={
            (c2, "a/package.json"): _pkg("a", "0.2.0"),
            (c1, "a/package.json"): "{ broken",
        },
    )
    plan = build_plan(repo, _spec_toml(_unit_toml("a")), "release-flow.toml", None, _git(fake))
    return _extract_a45_reason(plan)


def _fake_git_script(
    tmp_path: Path, stdout_text: str, *, name: str = "fake-git"
) -> tuple[str, Path]:
    """인자를 로그 파일에 기록하고 지정한 stdout을 출력하는 가짜 git 실행 파일."""
    log = tmp_path / f"{name}.args.log"
    out_file = tmp_path / f"{name}.stdout"
    out_file.write_text(stdout_text, encoding="utf-8")
    script = tmp_path / name
    script.write_text(
        "#!/bin/sh\n"
        '{ printf "%s\\n" "$@"; printf "\\n"; } >> ' + shlex.quote(str(log)) + "\n"
        "cat " + shlex.quote(str(out_file)) + "\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return str(script), log


def _recorded_calls(log: Path) -> list[list[str]]:
    return [block.split("\n") for block in log.read_text(encoding="utf-8").split("\n\n") if block]


# ── A52 ①: rf.manifests 깊은 중첩 → ManifestParseError (not RecursionError) ──


@pytest.mark.parametrize(
    ("file", "key", "text"),
    [
        pytest.param("package.json", "version", DEEP_JSON, id="json-deep-brackets"),
        pytest.param("pyproject.toml", "project.version", DEEP_TOML_BARE, id="toml-bare-brackets"),
        pytest.param("pyproject.toml", "project.version", DEEP_TOML_ARRAY, id="toml-deep-array"),
        pytest.param("Cargo.toml", "package.version", DEEP_TOML_ARRAY, id="cargo-deep-array"),
    ],
)
def test_a52_manifests_read_value_raises_manifest_parse_error_on_deeply_nested_input(
    file: str, key: str, text: str
) -> None:
    """A52 ①: 깊은 중첩 JSON·TOML에서 `RecursionError`가 아니라 `ManifestParseError`를 던집니다."""
    with pytest.raises(ManifestParseError):
        read_value(text, file, key)


@pytest.mark.parametrize(
    ("file", "text"),
    [
        pytest.param("package.json", DEEP_JSON, id="json-deep-brackets"),
        pytest.param("pyproject.toml", DEEP_TOML_ARRAY, id="toml-deep-array"),
    ],
)
def test_a52_manifests_name_and_deps_raise_manifest_parse_error_on_deeply_nested_input(
    file: str, text: str
) -> None:
    """A52 ①: `read_package_name`과 `declared_dependencies`도 깊은 중첩에서 `ManifestParseError`."""
    with pytest.raises(ManifestParseError):
        read_package_name(text, file)
    with pytest.raises(ManifestParseError):
        declared_dependencies(text, file)


def test_a52_manifests_normal_json_and_toml_still_parse() -> None:
    """A52 ① 정상 대조: 일반 JSON·TOML은 정상적으로 값을 읽습니다."""
    assert read_value(_pkg("a", "1.2.3"), "package.json", "version") == "1.2.3"
    assert read_value(_pyproject("a", "1.2.3"), "pyproject.toml", "project.version") == "1.2.3"


# ── A52 ②: rf.versions 과다 자릿수 버전 → VersionFormatError (not ValueError) ──


@pytest.mark.parametrize(
    "call",
    [
        pytest.param(lambda: canonical(HUGE_VERSION), id="canonical"),
        pytest.param(lambda: bump(HUGE_VERSION, "patch", "minor"), id="bump"),
        pytest.param(lambda: level_between(HUGE_VERSION, "1.0.0"), id="level_between-old"),
        pytest.param(lambda: level_between("1.0.0", HUGE_VERSION), id="level_between-new"),
        pytest.param(lambda: default_range(HUGE_VERSION), id="default_range"),
        pytest.param(lambda: range_contains(">=1.0.0", HUGE_VERSION), id="range_contains"),
    ],
)
def test_a52_versions_raises_version_format_error_on_5000_digit_version(
    call: Callable[[], object],
) -> None:
    """A52 ②: `'1' * 5000`에서 `ValueError`가 아니라 `VersionFormatError`를 던집니다."""
    with pytest.raises(VersionFormatError) as exc_info:
        call()
    assert not isinstance(exc_info.value, ValueError)


def test_a52_versions_accepts_normal_version() -> None:
    """A52 ② 정상 대조: 일반 버전 문자열은 정상 처리됩니다."""
    assert canonical("1.2.3") == "1.2.3"
    assert bump("1.2.3", "patch", "minor") == "1.2.4"


# ── A52 ③: baseline.baseline_version 및 추정 실패(A41 「읽지 못함」 문구) ──


@pytest.mark.parametrize(
    ("file", "key", "blob"),
    [
        pytest.param("package.json", "version", DEEP_JSON, id="json-deep-brackets"),
        pytest.param("pyproject.toml", "project.version", DEEP_TOML_ARRAY, id="toml-deep-array"),
        pytest.param("package.json", "version", _pkg("a", HUGE_VERSION), id="json-huge-version"),
        pytest.param(
            "pyproject.toml",
            "project.version",
            _pyproject("a", HUGE_VERSION),
            id="toml-huge-version",
        ),
    ],
)
def test_a52_baseline_version_returns_none_for_deep_nesting_or_huge_version(
    file: str, key: str, blob: str
) -> None:
    """A52 ③: 깊은 중첩·5000자리 버전 커밋에서 `baseline.baseline_version`이 예외 없이 None."""
    rev = _sha(1)
    unit = _unit_model(file=file, key=key)
    fake = FakeGit(blobs={(rev, f"a/{file}"): blob})

    assert baseline_version(unit, rev, _git(fake)) is None


@pytest.mark.parametrize(
    ("file", "key", "blob"),
    [
        pytest.param("package.json", "version", _pkg("a", "0.2.0"), id="json"),
        pytest.param("pyproject.toml", "project.version", _pyproject("a", "0.2.0"), id="toml"),
    ],
)
def test_a52_baseline_version_reads_normal_commit_version(file: str, key: str, blob: str) -> None:
    """A52 ③ 정상 대조: 일반 과거 커밋의 매니페스트에서는 정규화된 버전을 돌려줍니다."""
    rev = _sha(1)
    unit = _unit_model(file=file, key=key)
    fake = FakeGit(blobs={(rev, f"a/{file}"): blob})

    assert baseline_version(unit, rev, _git(fake)) == "0.2.0"


@pytest.mark.parametrize(
    ("file", "current_blob", "history_blobs"),
    [
        pytest.param(
            "package.json",
            _pkg("a", "0.2.0"),
            [DEEP_JSON, _pkg("a", "0.2.0")],
            id="older-json-deep",
        ),
        pytest.param(
            "pyproject.toml",
            _pyproject("a", "0.2.0"),
            [DEEP_TOML_ARRAY, _pyproject("a", "0.2.0")],
            id="older-toml-deep",
        ),
        pytest.param(
            "package.json",
            _pkg("a", "0.2.0"),
            [_pkg("a", HUGE_VERSION), _pkg("a", "0.2.0")],
            id="older-json-huge-version",
        ),
        pytest.param(
            "pyproject.toml",
            _pyproject("a", "0.2.0"),
            [_pyproject("a", HUGE_VERSION), _pyproject("a", "0.2.0")],
            id="older-toml-huge-version",
        ),
        pytest.param(
            "package.json",
            _pkg("a", "0.2.0"),
            [DEEP_JSON],
            id="newest-json-deep",
        ),
        pytest.param(
            "package.json",
            _pkg("a", "0.2.0"),
            [_pkg("a", HUGE_VERSION)],
            id="newest-json-huge-version",
        ),
    ],
)
def test_a52_inference_reports_unreadable_no_baseline_without_crashing(
    tmp_path: Path,
    file: str,
    current_blob: str,
    history_blobs: list[str],
) -> None:
    """A52 ③: 깊은 중첩·5000자리 버전 커밋을 만나면 죽지 않고 A41 「읽지 못함」 이유의 no-baseline."""
    expected_reason = _unreadable_reference_reason(tmp_path)
    shas = [_sha(i + 1) for i in range(len(history_blobs))]
    manifest_rel = f"a/{file}"
    blobs = {(sha, manifest_rel): blob for sha, blob in zip(shas, history_blobs, strict=True)}
    fake = FakeGit(commits={manifest_rel: list(reversed(shas))}, blobs=blobs)
    repo = _repo(tmp_path / "case", {manifest_rel: current_blob})

    plan = build_plan(
        repo, _spec_toml(_unit_toml("a", file=file)), "release-flow.toml", None, _git(fake)
    )

    assert plan.baseline_inferences == []
    assert (plan.verdict, exit_code(plan)) == ("unverified", 3)
    assert _extract_a45_reason(plan) == expected_reason


# ── A52 ④: scan의 현재 버전 '1'*5000 (및 깊은 중첩) 처리 ──


@pytest.mark.parametrize(
    ("file", "content"),
    [
        pytest.param("package.json", _pkg("a", HUGE_VERSION), id="json-huge-version"),
        pytest.param("pyproject.toml", _pyproject("a", HUGE_VERSION), id="toml-huge-version"),
        pytest.param("package.json", DEEP_JSON, id="json-deep-brackets"),
        pytest.param("pyproject.toml", DEEP_TOML_ARRAY, id="toml-deep-array"),
    ],
)
def test_a52_merge_scan_handles_huge_current_version_and_deep_nesting_with_question(
    tmp_path: Path, file: str, content: str
) -> None:
    """A52 ④: 현재 버전이 `'1' * 5000`이거나 깊게 중첩된 매니페스트여도 `merge_scan`이 죽지 않고
    기존 방식의 `manifest-unreadable` 질문과 `current is None`을 냅니다."""
    repo = _repo(tmp_path, {f"a/{file}": content})
    spec = Spec(project=Project(name="repo"), units=[_unit_model(file=file)])

    result = merge_scan(spec, repo, None)

    assert [(q.code, q.unit) for q in result.questions] == [("manifest-unreadable", "a")]
    assert result.facts["a"].current is None
    assert result.spec.units[0].version.current is None


def test_a52_build_plan_handles_huge_current_version_without_crashing(tmp_path: Path) -> None:
    """A52 ④: `build_plan`도 현재 버전 `'1' * 5000` 단위를 만나면 죽지 않고 기존 질문을 냅니다."""
    repo = _repo(tmp_path, {"a/package.json": _pkg("a", HUGE_VERSION)})
    fake = FakeGit(tags=["a-v0.1.0"])

    plan = build_plan(repo, _spec_toml(_unit_toml("a")), "release-flow.toml", None, _git(fake))

    assert ("manifest-unreadable", "a") in [(q.code, q.unit) for q in plan.open_questions]
    assert plan.baseline_inferences == []
    assert (plan.verdict, exit_code(plan)) == ("unverified", 3)


# ── A53: 과거 커밋 매니페스트 크기 상한 1 MiB (1,048,576바이트) ──


@pytest.mark.parametrize(
    ("file", "key", "builder"),
    [
        pytest.param("package.json", "version", _padded_pkg, id="json"),
        pytest.param("pyproject.toml", "project.version", _padded_pyproject, id="toml"),
    ],
)
def test_a53_baseline_version_reads_exact_1mib_and_rejects_1mib_plus_1(
    file: str,
    key: str,
    builder: Callable[[str, str, int], str],
) -> None:
    """A53 경계 2종: 정확히 1,048,576바이트는 읽고, 1,048,577바이트는 None입니다."""
    unit = _unit_model(file=file, key=key)
    rev_exact, rev_over = _sha(1), _sha(2)
    fake = FakeGit(
        blobs={
            (rev_exact, f"a/{file}"): builder("a", "0.2.0", MIB),
            (rev_over, f"a/{file}"): builder("a", "0.2.0", MIB + 1),
        }
    )

    assert baseline_version(unit, rev_exact, _git(fake)) == "0.2.0"
    assert baseline_version(unit, rev_over, _git(fake)) is None


def test_a53_baseline_version_counts_utf8_bytes_not_characters() -> None:
    """A53 경계: 문자 수는 1 MiB 미만이지만 UTF-8 바이트 수가 1 MiB를 넘으면 None입니다."""
    unit = _unit_model()
    rev = _sha(1)
    fake = FakeGit(blobs={(rev, "a/package.json"): _multibyte_over_1mib_pkg("a", "0.2.0")})

    assert baseline_version(unit, rev, _git(fake)) is None


def test_a53_inference_succeeds_at_exact_1mib_boundary(tmp_path: Path) -> None:
    """A53 경계(통과): 과거 커밋 매니페스트가 정확히 1,048,576바이트면 정상 추정합니다."""
    c1, c2 = _sha(1), _sha(2)
    repo = _repo(tmp_path, {"a/package.json": _pkg("a", "0.2.0")})
    fake = FakeGit(
        commits={"a/package.json": [c2, c1]},
        blobs={
            (c1, "a/package.json"): _padded_pkg("a", "0.1.0", MIB),
            (c2, "a/package.json"): _padded_pkg("a", "0.2.0", MIB),
        },
    )

    plan = build_plan(repo, _spec_toml(_unit_toml("a")), "release-flow.toml", None, _git(fake))

    assert [(i.unit, i.baseline, i.source) for i in plan.baseline_inferences] == [
        ("a", c2, "version-commit")
    ]


@pytest.mark.parametrize(
    ("c1_size", "c2_size"),
    [
        pytest.param(MIB + 1, MIB, id="older-commit-over-1mib"),
        pytest.param(MIB, MIB + 1, id="newest-commit-over-1mib"),
    ],
)
def test_a53_inference_fails_with_unreadable_reason_when_commit_exceeds_1mib(
    tmp_path: Path, c1_size: int, c2_size: int
) -> None:
    """A53 경계(초과): 1,048,576바이트를 넘는 커밋을 만나면 A41 「읽지 못함」 이유의 no-baseline."""
    expected_reason = _unreadable_reference_reason(tmp_path)
    c1, c2 = _sha(1), _sha(2)
    repo = _repo(tmp_path / "over", {"a/package.json": _pkg("a", "0.2.0")})
    fake = FakeGit(
        commits={"a/package.json": [c2, c1]},
        blobs={
            (c1, "a/package.json"): _padded_pkg("a", "0.1.0", c1_size),
            (c2, "a/package.json"): _padded_pkg("a", "0.2.0", c2_size),
        },
    )

    plan = build_plan(repo, _spec_toml(_unit_toml("a")), "release-flow.toml", None, _git(fake))

    assert plan.baseline_inferences == []
    assert (plan.verdict, exit_code(plan)) == ("unverified", 3)
    assert _extract_a45_reason(plan) == expected_reason


# ── A54: SubprocessGit.file_commits 출력 위생 ──


def test_a54_file_commits_passes_no_show_signature_and_no_color_flags(tmp_path: Path) -> None:
    """A54: `SubprocessGit.file_commits`가 `git log`에 `--no-show-signature`와 `--no-color`를
    `--` 경로 구분자 앞에 붙입니다."""
    sha1 = _sha(1)
    executable, log = _fake_git_script(tmp_path, f"{sha1}\n")
    repo = tmp_path / "repo"
    repo.mkdir()
    git = SubprocessGit(repo, executable=executable)

    assert git.file_commits("a/package.json", 10) == [sha1]

    (call,) = _recorded_calls(log)
    assert "--" in call
    before_sep = call[: call.index("--")]
    assert "--no-show-signature" in before_sep
    assert "--no-color" in before_sep


@pytest.mark.parametrize(
    ("stdout_text", "expected"),
    [
        pytest.param("", [], id="empty"),
        pytest.param(
            f"{'a' * 40}\n{'0123456789abcdef' * 2 + 'deadbeef'}\n",
            ["a" * 40, "0123456789abcdef" * 2 + "deadbeef"],
            id="sha1-40",
        ),
        pytest.param(f"{'b' * 64}\n{'c' * 64}\n", ["b" * 64, "c" * 64], id="sha256-64"),
    ],
)
def test_a54_file_commits_accepts_40_and_64_hex_shas_and_empty_output(
    tmp_path: Path, stdout_text: str, expected: list[str]
) -> None:
    """A54 정상 대조: 빈 출력과 40·64자리 16진 sha 줄은 정상적으로 돌려줍니다."""
    executable, _ = _fake_git_script(tmp_path, stdout_text)
    repo = tmp_path / "repo"
    repo.mkdir()
    git = SubprocessGit(repo, executable=executable)

    assert git.file_commits("a/package.json", 10) == expected


@pytest.mark.parametrize(
    "stdout_text",
    [
        pytest.param(
            f"gpg: Signature made Mon Jan 01 00:00:00 2026 UTC\n{'a' * 40}\n",
            id="gpg-header-mixed-in",
        ),
        pytest.param(
            f'{"a" * 40}\ngpg: Good signature from "Test <t@example.com>"\n{"b" * 40}\n',
            id="gpg-between-shas",
        ),
        pytest.param(f"\x1b[33m{'a' * 40}\x1b[m\n", id="ansi-color-escape"),
        pytest.param("abc1234\n", id="short-7-hex"),
        pytest.param(f"{'a' * 39}\n", id="len-39"),
        pytest.param(f"{'a' * 41}\n", id="len-41"),
        pytest.param(f"{'a' * 63}\n", id="len-63"),
        pytest.param(f"{'a' * 65}\n", id="len-65"),
        pytest.param(f"{'g' * 40}\n", id="non-hex-40"),
    ],
)
def test_a54_file_commits_raises_git_error_when_output_contains_non_sha_line(
    tmp_path: Path, stdout_text: str
) -> None:
    """A54: 출력에 40·64자리 16진 sha가 아닌 줄(`gpg: ...` 등)이 섞이면 `GitError`입니다."""
    executable, _ = _fake_git_script(tmp_path, stdout_text)
    repo = tmp_path / "repo"
    repo.mkdir()
    git = SubprocessGit(repo, executable=executable)

    with pytest.raises(GitError) as exc_info:
        git.file_commits("a/package.json", 10)
    assert not isinstance(exc_info.value, GitUnavailableError)


# ── A55: 태그 후보 버전은 PEP 440 정규형만 허용 ──


@pytest.mark.parametrize(
    ("tags", "tag_format", "expected_tag"),
    [
        pytest.param(
            ["a-v1.0.0", "a-1.0-1", "a-1.0_dev1", "a-1.0.0"],
            "{id}-{version}",
            "a-1.0.0",
            id="same-or-post-non-canonical-ignored",
        ),
        pytest.param(
            ["a-v1.5.0", "a-1.5-1", "a-1.5_dev1", "a-1.0.0"],
            "{id}-{version}",
            "a-1.0.0",
            id="higher-non-canonical-ignored",
        ),
        pytest.param(
            ["a-vv1.5.0", "a-v1.5-1", "a-v1.5_dev1", "a-v1.0.0"],
            "{id}-v{version}",
            "a-v1.0.0",
            id="default-tag-format-non-canonical-ignored",
        ),
    ],
)
def test_a55_ignores_non_canonical_tags_and_selects_canonical_tag(
    tmp_path: Path, tags: list[str], tag_format: str, expected_tag: str
) -> None:
    """A55: `v1.0.0`·`1.0-1`·`1.0_dev1` 같은 비정규 태그는 무시되고 정규형 태그만 후보가 됩니다."""
    repo = _repo(tmp_path, {"a/package.json": _pkg("a", "2.0.0")})
    fake = FakeGit(tags=tags, blobs={(expected_tag, "a/package.json"): _pkg("a", "1.0.0")})

    plan = build_plan(
        repo,
        _spec_toml(_unit_toml("a"), tag_format=tag_format),
        "release-flow.toml",
        None,
        _git(fake),
    )

    assert [(i.unit, i.baseline, i.source) for i in plan.baseline_inferences] == [
        ("a", expected_tag, "tag")
    ]


@pytest.mark.parametrize(
    "non_canonical_tags",
    [
        pytest.param(["a-v1.0.0"], id="v-prefix"),
        pytest.param(["a-1.0-1"], id="dash-post"),
        pytest.param(["a-1.0_dev1"], id="underscore-dev"),
        pytest.param(["a-v1.0.0", "a-1.0-1", "a-1.0_dev1"], id="all-three"),
    ],
)
def test_a55_falls_back_to_commit_history_when_only_non_canonical_tags_exist(
    tmp_path: Path, non_canonical_tags: list[str]
) -> None:
    """A55: 정규형 태그가 없고 비정규 태그만 있으면 ③a를 건너뛰고 ③b(커밋 이력)로 넘어갑니다."""
    c1, c2 = _sha(1), _sha(2)
    repo = _repo(tmp_path, {"a/package.json": _pkg("a", "2.0.0")})
    fake = FakeGit(
        tags=non_canonical_tags,
        commits={"a/package.json": [c2, c1]},
        blobs={
            (c1, "a/package.json"): _pkg("a", "1.0.0"),
            (c2, "a/package.json"): _pkg("a", "2.0.0"),
        },
    )

    plan = build_plan(
        repo,
        _spec_toml(_unit_toml("a"), tag_format="{id}-{version}"),
        "release-flow.toml",
        None,
        _git(fake),
    )

    assert [(i.unit, i.baseline, i.source) for i in plan.baseline_inferences] == [
        ("a", c2, "version-commit")
    ]
    assert fake.commit_queries == [("a/package.json", _LIMIT)]


@pytest.mark.parametrize(
    "canonical_tag",
    [
        pytest.param("a-1.0.0rc1", id="canonical-rc"),
        pytest.param("a-1.0.0.dev1", id="canonical-dev"),
        pytest.param("a-1.0.0.post1", id="canonical-post"),
    ],
)
def test_a55_accepts_canonical_pep440_tags_as_candidates(
    tmp_path: Path, canonical_tag: str
) -> None:
    """A55 정상 대조: `str(Version(c)) == c`인 정규형 사전·개발·포스트 릴리스 태그는 후보입니다."""
    repo = _repo(tmp_path, {"a/package.json": _pkg("a", "2.0.0")})
    fake = FakeGit(
        tags=[canonical_tag], blobs={(canonical_tag, "a/package.json"): _pkg("a", "1.0.0")}
    )

    plan = build_plan(
        repo,
        _spec_toml(_unit_toml("a"), tag_format="{id}-{version}"),
        "release-flow.toml",
        None,
        _git(fake),
    )

    assert [(i.unit, i.baseline, i.source) for i in plan.baseline_inferences] == [
        ("a", canonical_tag, "tag")
    ]


def test_a55_a52_ignores_5000_digit_tag_candidate_without_crashing(tmp_path: Path) -> None:
    """A52·A55 경계: 태그 후보가 `'1' * 5000`이어도 `ValueError`로 죽지 않고 무시됩니다."""
    repo = _repo(tmp_path, {"a/package.json": _pkg("a", "2.0.0")})
    fake = FakeGit(
        tags=[f"a-{HUGE_VERSION}", "a-1.0.0"],
        blobs={("a-1.0.0", "a/package.json"): _pkg("a", "1.0.0")},
    )

    plan = build_plan(
        repo,
        _spec_toml(_unit_toml("a"), tag_format="{id}-{version}"),
        "release-flow.toml",
        None,
        _git(fake),
    )

    assert [(i.unit, i.baseline, i.source) for i in plan.baseline_inferences] == [
        ("a", "a-1.0.0", "tag")
    ]
