"""new_clones.py(⑦ⓓ 새 중복 검출)의 인수 테스트: 출력 형식, 분류, 정렬, 종료 코드.

실행 환경(가짜 jscpd, 픽스처 저장소)과 모듈 로딩 fixture는 conftest.py에 있습니다.
"""

import json
import os

import pytest

MISSING_JSCPD = (
    "확인 못 함: jscpd가 없음 (설치: npm i -g jscpd 또는 brew install jscpd)"
)
FAILED = "확인 못 함: jscpd 실행 실패 (종료 {})"
HEADER = "## 새 중복 (기준: {})"
UNIT = " (10줄, 50토큰, python)"


def clone(
    first, second, is_new, start=1, second_start=5, lines=10, tokens=50, fmt="python"
):
    """jscpd 보고서의 duplicates 항목 한 건을 만듭니다(줄 번호는 jscpd처럼 문자열)."""
    return {
        "format": fmt,
        "lines": lines,
        "tokens": tokens,
        "firstFile": {
            "name": first,
            "start": str(start),
            "end": str(start + lines - 1),
        },
        "secondFile": {
            "name": second,
            "start": str(second_start),
            "end": str(second_start + lines - 1),
        },
        "fragment": "def add(a, b):",
        "isNew": is_new,
    }


def report(*duplicates):
    """jscpd JSON 보고서 본문을 만듭니다."""
    return json.dumps({"statistics": {"total": {}}, "duplicates": list(duplicates)})


# 정렬 키 (첫 파일, 시작 줄, 둘째 파일, 시작 줄)가 한 단계씩 갈리는 다섯 건.
# 기대 순서: 둘째 시작 줄(3 < 10을 숫자로) < 둘째 파일 < 첫 시작 줄(5 < 30) < 첫 파일
ORDERED = (
    clone("src/a.py", "src/b.py", True, start=5, second_start=3),
    clone("src/a.py", "src/b.py", True, start=5, second_start=10),
    clone("src/a.py", "src/c.py", True, start=5, second_start=99),
    clone("src/a.py", "src/z.py", True, start=30, second_start=1),
    clone(
        "src/b.py",
        "src/a.py",
        True,
        start=20,
        second_start=1,
        lines=7,
        tokens=60,
        fmt="typescript",
    ),
)
ORDERED_LINES = [
    "1. src/a.py:5-14 = src/b.py:3-12" + UNIT,
    "2. src/a.py:5-14 = src/b.py:10-19" + UNIT,
    "3. src/a.py:5-14 = src/c.py:99-108" + UNIT,
    "4. src/a.py:30-39 = src/z.py:1-10" + UNIT,
    "5. src/b.py:20-26 = src/a.py:1-7 (7줄, 60토큰, typescript)",
]


def test_no_new_clones_exits_zero_with_empty_sections(repo, fake):
    path, sha = repo
    old = clone("src/calc.py", "src/util.py", False)
    unlabeled = {
        "firstFile": {"name": "src/calc.py"},
        "secondFile": {"name": "src/util.py"},
    }
    # isNew가 거짓이거나 없는 항목은 새 클론이 아닙니다.
    proc = fake.run(path, sha, report=report(old, unlabeled))
    assert proc.returncode == 0, proc.stderr.decode()
    assert proc.stdout.decode().splitlines() == [
        HEADER.format(sha[:12]),
        "### 리뷰 필수 (0건)",
        "- 없음",
        "### 테스트 (보고만, 0건)",
        "- 없음",
    ]


def test_new_clones_split_by_test_file_and_old_clone_dropped(repo, fake):
    path, sha = repo
    items = [
        clone("src/calc.py", "src/util.py", True),
        clone("tests/test_calc.py", "tests/test_util.py", True),
        clone("web/app.ts", "web/lib.ts", False),  # 기존 클론
    ]
    proc = fake.run(path, sha, "src", "tests", "web", report=report(*items))
    assert proc.returncode == 1, proc.stderr.decode()
    assert proc.stdout.decode().splitlines() == [
        HEADER.format(sha[:12]),
        "### 리뷰 필수 (1건)",
        "1. src/calc.py:1-10 = src/util.py:5-14" + UNIT,
        "### 테스트 (보고만, 1건)",
        "1. tests/test_calc.py:1-10 = tests/test_util.py:5-14" + UNIT,
    ]
    assert "web/" not in proc.stdout.decode()  # 기존 클론은 출력에 없습니다


def test_test_only_clones_exit_zero_under_test_section(repo, fake):
    path, sha = repo
    both = clone("tests/test_calc.py", "tests/test_util.py", True)
    one_side = clone("web/app.ts", "web/__tests__/x.ts", True)  # 한쪽만 테스트 파일
    proc = fake.run(path, sha, report=report(one_side, both))
    assert proc.returncode == 0, proc.stderr.decode()
    assert proc.stdout.decode().splitlines() == [
        HEADER.format(sha[:12]),
        "### 리뷰 필수 (0건)",
        "- 없음",
        "### 테스트 (보고만, 2건)",
        "1. tests/test_calc.py:1-10 = tests/test_util.py:5-14" + UNIT,
        "2. web/app.ts:1-10 = web/__tests__/x.ts:5-14" + UNIT,
    ]


def test_output_order_does_not_depend_on_report_order(repo, fake):
    path, sha = repo
    test_only = clone(
        "tests/test_calc.py", "tests/test_util.py", True, start=7, second_start=2
    )
    forward = fake.run(path, sha, report=report(*ORDERED, test_only))
    backward = fake.run(path, sha, report=report(test_only, *reversed(ORDERED)))
    assert forward.returncode == backward.returncode == 1
    assert forward.stdout == backward.stdout
    assert forward.stdout.decode().splitlines() == [
        HEADER.format(sha[:12]),
        "### 리뷰 필수 (5건)",
        *ORDERED_LINES,
        "### 테스트 (보고만, 1건)",
        "1. tests/test_calc.py:7-16 = tests/test_util.py:2-11" + UNIT,
    ]


def test_absolute_test_names_become_relative_and_stay_in_test_section(repo, fake):
    # jscpd --absolute는 저장소 안 파일을 절대 경로로 적습니다. 경로 인자가 tests뿐이어도
    # 이름은 현재 디렉터리 기준 상대 경로로 바뀌어 tests/가 빠지지 않고 테스트 절에 남습니다.
    path, sha = repo
    item = clone(
        os.path.join(path, "tests", "h1.py"), os.path.join(path, "tests", "h2.py"), True
    )
    proc = fake.run(path, sha, "tests", report=report(item))
    assert proc.returncode == 0, proc.stderr.decode()
    assert proc.stdout.decode().splitlines() == [
        HEADER.format(sha[:12]),
        "### 리뷰 필수 (0건)",
        "- 없음",
        "### 테스트 (보고만, 1건)",
        "1. tests/h1.py:1-10 = tests/h2.py:5-14" + UNIT,
    ]


def test_absolute_names_keep_their_directories(repo, fake):
    # 디렉터리가 다른 두 파일이 어느 디렉터리에 있는지 출력에 남아야 합니다.
    path, sha = repo
    os.makedirs(os.path.join(path, "src2"))  # 경로 인자는 존재해야 합니다
    item = clone(
        os.path.join(path, "src", "a.py"), os.path.join(path, "src2", "x.py"), True
    )
    proc = fake.run(path, sha, "src", "src2", report=report(item))
    assert proc.returncode == 1, proc.stderr.decode()
    assert proc.stdout.decode().splitlines() == [
        HEADER.format(sha[:12]),
        "### 리뷰 필수 (1건)",
        "1. src/a.py:1-10 = src2/x.py:5-14" + UNIT,
        "### 테스트 (보고만, 0건)",
        "- 없음",
    ]


def test_absolute_names_outside_cwd_are_printed_as_is(repo, fake):
    path, sha = repo
    item = clone("/elsewhere/a.py", "/elsewhere/b.py", True)
    proc = fake.run(path, sha, report=report(item))
    assert proc.returncode == 1, proc.stderr.decode()
    assert proc.stdout.decode().splitlines() == [
        HEADER.format(sha[:12]),
        "### 리뷰 필수 (1건)",
        "1. /elsewhere/a.py:1-10 = /elsewhere/b.py:5-14" + UNIT,
        "### 테스트 (보고만, 0건)",
        "- 없음",
    ]


def test_jscpd_arguments_follow_contract(repo, fake):
    path, sha = repo
    proc = fake.run(path, sha, "src", "web", report=report())
    assert proc.returncode == 0, proc.stderr.decode()
    args = fake.args()
    output_index = args.index("--output")
    assert args[:output_index] == [
        "--baseline-from-ref",
        sha,
        "--absolute",
        "--min-tokens",
        "50",
        "--min-lines",
        "10",
        "--reporters",
        "json",
    ]
    assert args[output_index + 2 :] == ["--silent", "--no-tips", "src", "web"]
    assert "--fail-on-new-clones" not in args
    output_dir = args[output_index + 1]
    # 보고서는 임시 디렉터리에만 쓰이고, 그 디렉터리는 저장소 밖에서 끝나면 지워집니다.
    assert not os.path.exists(output_dir)
    assert not os.path.abspath(output_dir).startswith(os.path.abspath(path) + os.sep)


def test_defaults_to_dot_when_no_path_given(repo, fake):
    path, sha = repo
    proc = fake.run(path, sha, report=report())
    assert proc.returncode == 0, proc.stderr.decode()
    assert fake.args()[-1] == "."


def test_head_is_resolved_for_header_and_passed_through(repo, fake):
    path, sha = repo
    proc = fake.run(path, "HEAD", report=report())
    assert proc.returncode == 0, proc.stderr.decode()
    assert proc.stdout.decode().splitlines()[0] == HEADER.format(sha[:12])
    assert fake.args()[1] == "HEAD"


def test_missing_jscpd_exits_three(repo, fake):
    path, sha = repo
    proc = fake.run(path, sha, report=report(), jscpd=False)
    assert proc.returncode == 3
    assert proc.stdout.decode().splitlines() == [MISSING_JSCPD]


@pytest.mark.parametrize(
    ("exit_code", "text"),
    [
        (2, report()),  # 종료 코드가 0이 아니면 보고서가 있어도 실패입니다
        (0, None),  # 보고서 없음
        (0, "{ not json"),  # 깨진 JSON
        (0, "[]"),  # 최상위가 객체가 아님
        (0, '{"statistics": {}}'),  # duplicates 배열 없음
    ],
)
def test_jscpd_failure_exits_three(repo, fake, exit_code, text):
    path, sha = repo
    proc = fake.run(path, sha, report=text, exit_code=exit_code)
    assert proc.returncode == 3, proc.stderr.decode()
    assert proc.stdout.decode().splitlines()[0] == FAILED.format(exit_code)


def test_jscpd_failure_prints_last_twenty_stderr_lines(repo, fake):
    path, sha = repo
    stderr = "".join(f"err-{n:02d}\n" for n in range(1, 26))
    proc = fake.run(path, sha, report=report(), exit_code=2, stderr=stderr)
    out = proc.stdout.decode()
    assert proc.returncode == 3
    assert out.splitlines()[0] == FAILED.format(2)
    assert "err-05" not in out and "err-06" in out and "err-25" in out
    assert len(out.splitlines()) == 21  # 머리 줄 + stderr 꼬리 20줄


def test_missing_commit_exits_two_without_running_jscpd(repo, fake):
    proc = fake.run(repo[0], "deadbeef", "src", report=report())
    assert proc.returncode == 2
    assert "작업 시작 커밋을 찾을 수 없습니다: deadbeef" in proc.stderr.decode()
    assert fake.args() is None


def test_missing_path_exits_two_without_running_jscpd(repo, fake):
    proc = fake.run(repo[0], repo[1], "src", "no/such/dir", report=report())
    assert proc.returncode == 2
    assert "no/such/dir" in proc.stderr.decode()
    assert fake.args() is None


def test_no_arguments_exits_two_with_usage(repo, fake):
    proc = fake.run(repo[0], report=report())
    assert proc.returncode == 2
    assert "사용법" in proc.stderr.decode()


def test_outside_git_repository_exits_two(tmp_path, fake):
    proc = fake.run(tmp_path, "HEAD", report=report())
    assert proc.returncode == 2
    assert "작업 시작 커밋을 찾을 수 없습니다: HEAD" in proc.stderr.decode()


def test_leaves_worktree_untouched(repo, fake):
    path, sha = repo
    before = fake.status(path)
    proc = fake.run(path, sha, report=report(clone("src/calc.py", "src/util.py", True)))
    assert proc.returncode == 1, proc.stderr.decode()
    assert before == fake.status(path) == ""


def test_missing_fields_print_question_marks(repo, fake):
    path, sha = repo
    items = [
        {
            "format": "python",
            "firstFile": {"name": "src/a.py"},
            "secondFile": {},
            "isNew": True,
        },
        {"isNew": True},
    ]
    proc = fake.run(path, sha, report=report(*items))
    assert proc.returncode == 1, proc.stderr.decode()
    assert proc.stdout.decode().splitlines()[1:4] == [
        "### 리뷰 필수 (2건)",
        "1. ?:?-? = ?:?-? (?줄, ?토큰, ?)",
        "2. src/a.py:?-? = ?:?-? (?줄, ?토큰, python)",
    ]


@pytest.mark.parametrize(
    "path",
    [
        "tests/test_a.py",
        "src/a_test.go",
        "web/a.test.ts",
        "web/__tests__/x.ts",
        "pkg/testdata/x.go",
        "conftest.py",
    ],
)
def test_is_test_file(new_clones, path):
    assert new_clones.is_test_file(path) is True


@pytest.mark.parametrize(
    "path", ["src/testing_utils.py", "src/contest.py", "latest/a.py"]
)
def test_is_not_test_file(new_clones, path):
    assert new_clones.is_test_file(path) is False


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("src/a.py", "src/a.py"),  # 상대 이름(구버전 jscpd)은 그대로
        ("?", "?"),  # MISSING은 그대로
        ("/elsewhere/a.py", "/elsewhere/a.py"),  # 기준 디렉터리 밖은 그대로
    ],
)
def test_relative_name_keeps_names_not_under_base(new_clones, tmp_path, name, expected):
    assert new_clones.relative_name(name, tmp_path) == expected


def test_relative_name_makes_absolute_path_under_base_relative(new_clones, tmp_path):
    base = tmp_path / "repo"
    name = str(base / "src" / "nested" / "a.py")
    assert new_clones.relative_name(name, base) == "src/nested/a.py"


def test_relative_name_matches_when_base_is_a_symlink(new_clones, tmp_path):
    # macOS의 /tmp → /private/tmp처럼 보고서 경로와 기준 디렉터리가 심볼릭 링크로 갈려도
    # 양쪽을 resolve하여 같은 파일은 상대 경로로 바뀝니다.
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)
    assert new_clones.relative_name(str(link / "src" / "a.py"), real) == "src/a.py"
    assert new_clones.relative_name(str(real / "src" / "a.py"), link) == "src/a.py"
