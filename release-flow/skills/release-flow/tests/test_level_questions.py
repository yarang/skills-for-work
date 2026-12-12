"""수준 질문 문구 인수 테스트 (설계서 「실사용 시험 반영 설계」 A33, 인수 조건 행 8).

`level-needs-estimate`·`level-needs-user` 메시지에서 파일 목록을 뺍니다. 새 문구는
"{unit}의 올림 수준이 정해지지 않았습니다 (변경 파일 {n}개, 계약 일치 {k}개)"이고, 파일
목록은 행의 `level.why`와 `changed_files`에 그대로 남습니다(C10·C13). 같은 절의 신규 단위
(A30~A32)는 tests/test_new_units.py에 있습니다.

지금 코드는 메시지에 summary(파일 목록)를 그대로 적어 메시지 단언에서 실패(RED)합니다.
대조인 `rows[].changed_files`·`level.why` 단언은 지금 코드에서 통과합니다.

명세는 TOML 문자열로, 저장소는 tmp_path에 매니페스트만 써서, git은 가짜 `Git`(Protocol
구현)을 주입합니다. 임시 git 저장소가 필요한 테스트가 없어 tests/gitrepo.py는 쓰지 않습니다.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest
from rf.gitq import Git
from rf.plan import Level, LevelEntry, LevelsFile, Plan, build_plan
from rf.report import QuestionCode

BASE = "1" * 40  # 작업 시작 커밋. 단위의 baseline으로 둡니다.
HEAD_SHA = "b" * 40
PLUGIN_JSON = ".claude-plugin/plugin.json"
MANIFEST = f"shared/{PLUGIN_JSON}"
SKILL_CONTRACT = ["skills/*/SKILL.md"]
TWO_FILES = ("README.md", "skills/x/SKILL.md")
TWO_SUMMARY = "변경 파일 2개: README.md, skills/x/SKILL.md / 계약 일치 1개: skills/x/SKILL.md"
# 계약 일치가 없어 무시되는 estimate 수준(D8).
ESTIMATE_LEVELS = LevelsFile(
    levels={"shared": LevelEntry(value="minor", basis="estimate", why="올림")}
)


class FakeGit:
    """계약 C7의 Git을 흉내 냅니다. 저장소 없이 메모리로 답합니다."""

    def __init__(
        self,
        *,
        changed: Mapping[str, Sequence[str]],
        blobs: Mapping[tuple[str, str], str],
    ) -> None:
        """changed는 base rev → 그 rev 뒤에 바뀐 저장소 기준 경로.

        blobs는 (rev, 저장소 기준 파일 경로) → 그 rev의 파일 내용.
        """
        self._changed = {base: sorted(files) for base, files in changed.items()}
        self._blobs = dict(blobs)

    def head(self) -> str:
        return HEAD_SHA

    def tags(self) -> list[str]:
        return []

    def rev_exists(self, rev: str) -> bool:
        return True

    def changed_files(self, base: str, path: str) -> list[str]:
        prefix = path.rstrip("/") + "/"
        return [file for file in self._changed.get(base, []) if file.startswith(prefix)]

    def show(self, rev: str, file: str) -> str | None:
        return self._blobs.get((rev, file))

    def has_path(self, rev: str, path: str) -> bool:
        """A30. 이 파일의 단위는 baseline 시점부터 있었으므로 언제나 True입니다(루트 "."도 True)."""
        return True

    def file_commits(self, path: str, limit: int) -> list[str]:
        """A42. 기존 테스트 동작을 유지하기 위해 기본은 빈 목록입니다."""
        return []

    def is_shallow(self) -> bool:
        """A42. 기존 테스트 동작을 유지하기 위해 기본은 False입니다."""
        return False


def _git(fake: FakeGit) -> Git:
    """FakeGit이 Git Protocol을 만족하는지 mypy가 확인하도록 합니다."""
    git: Git = fake
    return git


def _plugin_json(name: str, version: str) -> str:
    return json.dumps({"name": name, "version": version}, indent=2) + "\n"


def _spec_toml(public: list[str] | None) -> str:
    """단위 shared 하나짜리 명세 TOML. baseline은 BASE이고 계약은 public(없으면 계약 없음)."""
    lines = [
        'schema = 1\n\n[project]\nname = "skills-for-work"\n',
        "\n[[units]]",
        'id = "shared"',
        'path = "shared"',
        "  [units.version]",
        f'  file = "{PLUGIN_JSON}"',
        f'  baseline = "{BASE}"',
    ]
    if public is not None:
        globs = ", ".join(json.dumps(glob) for glob in public)
        lines.append(f"  [units.contract]\n  public = [{globs}]")
    return "\n".join(lines)


def _repo(root: Path, manifests: Mapping[str, str]) -> Path:
    """tmp_path 아래에 매니페스트 파일만 쓴 저장소."""
    for rel, text in manifests.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return root


def _changed_plan(
    tmp_path: Path,
    *,
    files: Sequence[str],
    public: list[str] | None,
    levels: LevelsFile | None = None,
) -> Plan:
    """baseline 커밋(BASE)부터 있던 shared(0.2.2)의 files가 baseline 뒤 바뀐 저장소의 계획."""
    git = FakeGit(
        changed={BASE: [f"shared/{file}" for file in files]},
        blobs={(BASE, MANIFEST): _plugin_json("shared", "0.2.2")},
    )
    manifests = {MANIFEST: _plugin_json("shared", "0.2.2")}
    return build_plan(
        _repo(tmp_path / "repo", manifests), _spec_toml(public), "stdin", levels, _git(git)
    )


def _asked(plan: Plan, *codes: QuestionCode) -> list[tuple[QuestionCode, str | None]]:
    """codes에 해당하는 질문의 (code, unit). plan 순서 그대로."""
    return [(q.code, q.unit) for q in plan.open_questions if q.code in codes]


def _message(plan: Plan, code: QuestionCode) -> str:
    """code 질문이 정확히 하나 있을 때 그 메시지."""
    messages = [question.message for question in plan.open_questions if question.code == code]
    assert len(messages) == 1, messages
    return messages[0]


# ── A33. 수준 질문 문구: 파일 수와 계약 일치 수만 ──


def test_level_needs_estimate_message_counts_files_instead_of_naming_them(tmp_path: Path) -> None:
    # A33: 계약 일치가 있는 변경 행(모델에게 묻는 질문). 메시지는 정확히
    # "<단위>의 올림 수준이 정해지지 않았습니다 (변경 파일 <n>개, 계약 일치 <k>개)"이고
    # 파일 이름이 없습니다.
    plan = _changed_plan(tmp_path, files=TWO_FILES, public=SKILL_CONTRACT)

    assert _asked(plan, "level-needs-estimate") == [("level-needs-estimate", "shared")]
    message = _message(plan, "level-needs-estimate")
    assert message == "shared의 올림 수준이 정해지지 않았습니다 (변경 파일 2개, 계약 일치 1개)"
    assert all(file not in message for file in TWO_FILES)


@pytest.mark.parametrize(
    "levels",
    [pytest.param(None, id="no-levels"), pytest.param(ESTIMATE_LEVELS, id="ignored-estimate")],
)
def test_level_needs_user_message_counts_files_with_zero_contract_matches(
    tmp_path: Path, levels: LevelsFile | None
) -> None:
    # A33: 계약 일치가 없는 변경 행(사람이 고름, D8)도 같은 형태이고 계약 일치는 0개입니다.
    # levels의 estimate가 무시되는 길에서도 같습니다.
    plan = _changed_plan(tmp_path, files=TWO_FILES, public=None, levels=levels)

    expected: list[tuple[QuestionCode, str | None]] = [("level-needs-user", "shared")]
    if levels is not None:
        expected.insert(0, ("estimate-ignored", "shared"))
    assert _asked(plan, "estimate-ignored", "level-needs-user") == expected
    message = _message(plan, "level-needs-user")
    assert message == "shared의 올림 수준이 정해지지 않았습니다 (변경 파일 2개, 계약 일치 0개)"
    assert all(file not in message for file in TWO_FILES)


def test_level_question_counts_every_file_beyond_twenty(tmp_path: Path) -> None:
    # n은 변경 파일 수 전체입니다. 25개이면 질문에도 25개입니다. 요약(level.why)은 지금처럼
    # 앞 20개와 " 외 5개"를 적습니다(C10).
    files = tuple(f"f{number:02d}.md" for number in range(1, 26))
    plan = _changed_plan(tmp_path, files=files, public=None)

    assert _message(plan, "level-needs-user") == (
        "shared의 올림 수준이 정해지지 않았습니다 (변경 파일 25개, 계약 일치 0개)"
    )
    assert plan.rows[0].changed_files == list(files)
    head = ", ".join(files[:20])
    assert plan.rows[0].level.why == f"변경 파일 25개: {head} 외 5개"


def test_removing_file_names_from_the_question_keeps_changed_files_and_level_why(
    tmp_path: Path,
) -> None:
    # A33 대조: 질문에서 파일 목록을 빼도 rows[].changed_files와 level.why(=summary)는 그대로입니다.
    # 지금 코드에서 통과합니다.
    plan = _changed_plan(tmp_path, files=TWO_FILES, public=SKILL_CONTRACT)

    assert plan.rows[0].changed_files == ["README.md", "skills/x/SKILL.md"]
    assert plan.rows[0].level == Level(value=None, basis="estimate", why=TWO_SUMMARY)
