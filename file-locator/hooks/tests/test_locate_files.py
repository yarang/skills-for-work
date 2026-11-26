# -*- coding: utf-8 -*-
"""locate_files.py의 테스트.

스크립트를 subprocess로 실행해 stdin에 hook 입력 JSON을 넣고, stdout의
additionalContext와 종료 코드를 확인합니다. 저장소·디렉터리는 각 테스트가
만드는 임시 경로입니다(개인 경로와 개인 git 설정은 쓰지 않습니다). 순수 함수
몇 개는 모듈을 직접 불러 단위 검사합니다.
"""

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HOOKS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN_ROOT = os.path.dirname(HOOKS_DIR)
SCRIPT = os.path.join(HOOKS_DIR, "locate_files.py")

# 판정 함수의 단위 검사(표식 추출, 시간 예산 등)를 위해 모듈을 임포트할 수 있게 합니다.
# (왜: 바이트코드를 남기면 플러그인 폴더에 __pycache__가 생기므로 쓰지 않습니다.)
sys.path.insert(0, HOOKS_DIR)
sys.dont_write_bytecode = True

import locate_files  # noqa: E402

# git을 테스트 환경에서 격리합니다. 전역·시스템 설정을 비우고, 사용자는 저장소
# 안에서만 설정합니다.
GIT_ENV = {
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
}

FIXTURE = {
    ".gitignore": "ignored/\n",
    "README.md": "# sample\n",
    "docs/notes.md": "The calc module adds two numbers.\n",
    "ignored/calc_secret.py": "calc secret\n",
    "src/calc.py": "def add(a, b):\n    return a + b\n",
    "src/calculator.py": "from calc import add\n",
}

HEADER = "[file-locator] 프롬프트의 @@ 표식으로 찾은 파일입니다. 루트: %s"
CALC_NAMES = "- 이름 일치: src/calc.py, src/calculator.py"
CALC_MENTIONS = "- 본문 언급: docs/notes.md"


def isolated_env(extra=None):
    """hook·git 서브프로세스의 환경. git 전역·시스템 설정을 비우고 extra를 덧씌웁니다."""
    env = dict(os.environ)
    env.update(GIT_ENV)
    env["LC_ALL"] = "C"
    env.update(extra or {})
    return env


def git(cwd, *args):
    """테스트 저장소에서 git을 실행합니다. 실패하면 테스트를 멈춥니다."""
    proc = subprocess.run(
        ["git", "-C", cwd] + list(args),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=isolated_env(),
        timeout=60,
    )
    if proc.returncode != 0:
        raise AssertionError("git %s 실패: %s" % (" ".join(args), proc.stderr.decode("utf-8", "replace")))
    return proc.stdout.decode("utf-8")


def write_file(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(content)


def make_repo(base, name, files):
    """임시 git 저장소를 만들고 fixture 파일을 커밋합니다."""
    repo = os.path.join(base, name)
    os.makedirs(repo)
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "test@example.com")
    git(repo, "config", "user.name", "tester")
    git(repo, "config", "commit.gpgsign", "false")
    for rel, content in files.items():
        write_file(os.path.join(repo, rel), content)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "fixture")
    return repo


def hook_input(prompt, cwd, event="UserPromptSubmit"):
    """UserPromptSubmit 입력을 만듭니다. 키 집합은 Claude Code hook 입력의 모양만 따옵니다."""
    return {
        "session_id": "d9695227-a7b8-4117-af9f-6f8e8721c561",
        "transcript_path": "/tmp/file-locator-hook-test/transcript.jsonl",
        "cwd": cwd,
        "hook_event_name": event,
        "prompt": prompt,
    }


def run_hook(data, env=None, raw=None):
    """hook 스크립트를 실행합니다. stdin에는 data의 JSON(또는 raw 그대로)을 넣습니다."""
    stdin = raw if raw is not None else json.dumps(data, ensure_ascii=False).encode("utf-8")
    return subprocess.run(
        [sys.executable, "-B", SCRIPT],
        input=stdin,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=isolated_env(env),
        timeout=30,
    )


def context_of(proc):
    """hook 출력에서 additionalContext를 꺼냅니다. 출력 계약(JSON 한 줄)도 함께 확인합니다."""
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
    assert proc.stderr == b"", proc.stderr.decode("utf-8", "replace")
    assert proc.stdout.endswith(b"\n") and proc.stdout.count(b"\n") == 1, proc.stdout
    data = json.loads(proc.stdout.decode("utf-8"))
    assert sorted(data) == ["hookSpecificOutput"], data
    output = data["hookSpecificOutput"]
    assert sorted(output) == ["additionalContext", "hookEventName"], output
    assert output["hookEventName"] == "UserPromptSubmit", output
    return output["additionalContext"]


def parse_blocks(text):
    """맥락을 (표식, 그 표식의 결과 줄들) 목록으로 나눕니다. 머리줄과 표식 상한 안내는 건너뜁니다."""
    blocks = []
    for line in text.splitlines():
        if line.startswith("표식 '") and line.endswith("'"):
            blocks.append((line[len("표식 '"):-1], []))
        elif blocks:
            blocks[-1][1].append(line)
    return blocks


def listed(line):
    """'- 이름 일치: a, b 외 3개' 줄에서 보여 준 경로만 꺼냅니다."""
    body = line.split(": ", 1)[1]
    for stop in (" 외 ", " ("):
        body = body.split(stop, 1)[0]
    return [] if body == "없음" else body.split(", ")


class TempDirTestCase(unittest.TestCase):
    """임시 디렉터리를 만들고 hook를 실행하는 기본 클래스."""

    def setUp(self):
        self.base = tempfile.mkdtemp(prefix="file-locator-test-")
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)

    def locate(self, prompt, cwd=None, extra_env=None):
        """hook를 실행합니다. cwd의 기본은 서브클래스가 정한 검색 대상 디렉터리입니다.

        git이 임시 디렉터리 위로 올라가 다른 저장소를 찾지 않게 합니다.
        """
        env = {"GIT_CEILING_DIRECTORIES": os.path.realpath(self.base)}
        env.update(extra_env or {})
        return run_hook(hook_input(prompt, cwd or self.where), env)

    def context(self, prompt, cwd=None):
        return context_of(self.locate(prompt, cwd))


class GateTestCase(TempDirTestCase):
    """표식이 없거나 입력이 잘못된 경우: 조용히 통과하거나 fail-open."""

    def test_prompt_without_marker_prints_nothing(self):
        for prompt in ("write_guard 설명해줘", "a@b.com 에 메일 보내줘", "@@ 끝", "@@... 쉼표", '@@"" 빈 따옴표'):
            with self.subTest(prompt=prompt):
                proc = run_hook(hook_input(prompt, self.base))
                self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
                self.assertEqual(proc.stdout, b"")
                self.assertEqual(proc.stderr, b"")

    def test_other_hook_event_is_ignored(self):
        # 이 스크립트는 UserPromptSubmit용입니다. 다른 이벤트 입력은 조용히 통과합니다.
        proc = run_hook(hook_input("@@calc", self.base, event="PreToolUse"))
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, b"")

    def test_malformed_stdin_fails_open_with_exit_1(self):
        # exit 2는 사용자 입력을 차단하므로 쓰지 않습니다(fail-open). stdout는 비어 있습니다.
        cases = [
            ("빈 stdin", None, b""),
            ("JSON 아님", None, b"{not json"),
            ("JSON 객체 아님", None, b"[1, 2]"),
            ("prompt 없음", {"cwd": self.base, "hook_event_name": "UserPromptSubmit"}, None),
            ("prompt가 문자열 아님", {"cwd": self.base, "prompt": ["@@calc"]}, None),
            ("cwd 없음", {"prompt": "@@calc", "hook_event_name": "UserPromptSubmit"}, None),
            ("cwd가 디렉터리 아님", {"prompt": "@@calc", "cwd": os.path.join(self.base, "nowhere")}, None),
        ]
        for label, data, raw in cases:
            with self.subTest(case=label):
                proc = run_hook(data, raw=raw)
                self.assertEqual(proc.returncode, 1)
                self.assertEqual(proc.stdout, b"")
                self.assertEqual(len(proc.stderr.decode("utf-8", "replace").splitlines()), 1, proc.stderr)
                self.assertNotEqual(proc.returncode, 2)


class RepoTestCase(TempDirTestCase):
    """git 저장소 안에서의 검색."""

    def setUp(self):
        super().setUp()
        self.repo = make_repo(self.base, "repo", FIXTURE)
        self.where = self.repo

    def commit(self, *rels):
        """새로 쓴 파일을 저장소에 추가하고 커밋합니다."""
        git(self.repo, "add", "--", *rels)
        git(self.repo, "commit", "-q", "-m", "more")

    def test_lists_name_matches_then_content_mentions(self):
        # 이름 일치에는 정확히 같은 파일이 먼저 옵니다. 무시된 파일은 어디에도 나오지 않습니다.
        text = self.context("@@calc 설명해줘")
        self.assertEqual(
            text,
            "\n".join([HEADER % os.path.realpath(self.repo), "표식 'calc'", CALC_NAMES, CALC_MENTIONS]),
        )
        self.assertNotIn("calc_secret", text)
        self.assertNotIn("넘어", text)  # 표식이 5개 이하이면 상한 안내가 없습니다.

    def test_matches_ignore_case(self):
        self.assertEqual(
            parse_blocks(self.context("@@CALC")),
            [("CALC", [CALC_NAMES, CALC_MENTIONS])],
        )
        # 내용 검색도 대소문자를 무시합니다(docs/notes.md에는 module이 있습니다).
        self.assertEqual(
            parse_blocks(self.context("@@MODULE")),
            [("MODULE", ["- 이름 일치: 없음", "- 본문 언급: docs/notes.md"])],
        )

    def test_empty_category_says_none(self):
        self.assertEqual(
            parse_blocks(self.context("@@notes")),
            [("notes", ["- 이름 일치: docs/notes.md", "- 본문 언급: 없음"])],
        )

    def test_no_results(self):
        self.assertEqual(parse_blocks(self.context("@@nosuchthing 어디 있어?")), [("nosuchthing", ["- 결과 없음"])])

    def test_quoted_marker_can_have_spaces(self):
        write_file(os.path.join(self.repo, "my file.txt"), "hello\n")
        self.commit("my file.txt")
        self.assertEqual(
            parse_blocks(self.context('@@"my file" 열어줘')),
            [("my file", ["- 이름 일치: my file.txt", "- 본문 언급: 없음"])],
        )

    def test_markers_keep_order_and_are_deduplicated(self):
        # 대소문자만 다른 표식(@@CALC, @@calc)은 결과가 같으므로 한 번만 검색합니다.
        blocks = parse_blocks(self.context("@@notes 와 @@CALC, 그리고 @@calc @@notes 를 비교해줘"))
        self.assertEqual(blocks, [
            ("notes", ["- 이름 일치: docs/notes.md", "- 본문 언급: 없음"]),
            ("CALC", [CALC_NAMES, CALC_MENTIONS]),
        ])

    def test_ignored_files_are_excluded(self):
        text = self.context("@@calc @@calc_secret")
        self.assertNotIn("calc_secret.py", text)
        self.assertNotIn("ignored/", text)
        self.assertEqual(parse_blocks(text)[1], ("calc_secret", ["- 결과 없음"]))

    def test_untracked_files_are_found(self):
        # 아직 git add하지 않은 파일(무시되지 않음)도 찾습니다.
        write_file(os.path.join(self.repo, "src", "calc_new.py"), "def calc_new():\n    pass\n")
        write_file(os.path.join(self.repo, "docs", "draft.md"), "calc_new is a draft.\n")
        self.assertEqual(
            parse_blocks(self.context("@@calc_new")),
            [("calc_new", ["- 이름 일치: src/calc_new.py", "- 본문 언급: docs/draft.md"])],
        )

    def test_ranks_name_matches(self):
        # 0 이름 같음 → 1 줄기 같음 → 2 이름이 표식으로 시작 → 3 이름에 표식이 들어 있음.
        # 같은 등급 안에서는 짧은 경로가 먼저 옵니다.
        for rel in ("bin/calc", "src/calc_test.py", "src/mycalc.txt"):
            write_file(os.path.join(self.repo, rel), "x\n")
        self.commit("bin/calc", "src/calc_test.py", "src/mycalc.txt")
        names = parse_blocks(self.context("@@calc"))[0][1][0]
        self.assertEqual(listed(names), [
            "bin/calc", "src/calc.py", "src/calc_test.py", "src/calculator.py", "src/mycalc.txt",
        ])

    def test_path_marker_matches_part_of_path(self):
        # 표식에 / 가 있으면 경로의 부분 문자열로 찾습니다.
        self.assertEqual(
            parse_blocks(self.context("@@src/calc")),
            [("src/calc", ["- 이름 일치: src/calc.py, src/calculator.py", "- 본문 언급: 없음"])],
        )

    def test_trailing_punctuation_is_stripped_but_particles_stay(self):
        text = self.context("@@calc, @@calc. (@@calc) 셋 다 설명해줘")
        self.assertEqual([name for name, _ in parse_blocks(text)], ["calc"])
        # 조사는 떼지 않습니다. calc을 전체가 검색어라 결과가 없습니다.
        self.assertEqual(parse_blocks(self.context("@@calc을 설명해줘")), [("calc을", ["- 결과 없음"])])

    def test_caps_each_category_at_ten(self):
        # 이름으로만 걸리는 파일 15개와 본문으로만 걸리는 파일 15개입니다.
        rels = []
        for i in range(15):
            write_file(os.path.join(self.repo, "gen", "calc_%02d.py" % i), "x\n")
            write_file(os.path.join(self.repo, "docs", "page_%02d.md" % i), "see calc %d\n" % i)
            rels += ["gen/calc_%02d.py" % i, "docs/page_%02d.md" % i]
        self.commit(*rels)
        (names, mentions,) = parse_blocks(self.context("@@calc"))[0][1]
        # fixture의 src/calc.py, src/calculator.py, docs/notes.md도 같은 표식에 걸립니다.
        # (src/calculator.py는 이름 일치 상위 10개에 못 들어 본문 언급(calc를 import)으로 나옵니다.)
        self.assertEqual(listed(names), ["src/calc.py"] + ["gen/calc_%02d.py" % i for i in range(9)])
        self.assertTrue(names.endswith(" 외 7개"), names)
        self.assertEqual(listed(mentions), ["docs/notes.md"] + ["docs/page_%02d.md" % i for i in range(9)])
        self.assertTrue(mentions.endswith(" 외 7개"), mentions)
        self.assertEqual(len(listed(names)), 10)
        self.assertEqual(len(listed(mentions)), 10)

    def test_symlinks_and_paths_leaving_root_are_dropped(self):
        # 저장소 밖 파일을 가리키는 링크, 디렉터리 링크로 바뀐 추적 경로는 알려 주지 않습니다.
        secret = os.path.join(self.base, "secret")
        write_file(os.path.join(secret, "calc_outside.md"), "outside\n")
        write_file(os.path.join(secret, "inside.py"), "inside the secret directory\n")
        write_file(os.path.join(self.repo, "alias", "inside.py"), "inside the repository\n")
        self.commit("alias/inside.py")
        shutil.rmtree(os.path.join(self.repo, "alias"))
        os.symlink(os.path.join("..", "secret"), os.path.join(self.repo, "alias"))
        os.symlink("calc.py", os.path.join(self.repo, "src", "calc_link.py"))
        os.symlink(os.path.join("..", "secret", "calc_outside.md"), os.path.join(self.repo, "calc_outside.md"))
        self.assertEqual(
            parse_blocks(self.context("@@calc_link @@calc_outside @@inside")),
            [
                ("calc_link", ["- 결과 없음"]),
                ("calc_outside", ["- 결과 없음"]),
                ("inside", ["- 결과 없음"]),
            ],
        )

    def test_cwd_in_subdirectory_searches_from_toplevel(self):
        text = self.context("@@calc", os.path.join(self.repo, "src"))
        self.assertTrue(text.startswith(HEADER % os.path.realpath(self.repo) + "\n"), text)
        self.assertEqual(parse_blocks(text), [("calc", [CALC_NAMES, CALC_MENTIONS])])

    def test_shell_like_markers_are_searched_literally(self):
        # (왜: 표식은 셸 명령이나 git 옵션이 아니라 그대로인 검색어여야 합니다.)
        write_file(os.path.join(self.repo, "-v.txt"), "usage\n")
        write_file(
            os.path.join(self.repo, "notes.txt"),
            "literal: -v\nliteral: $(touch PWNED)\nliteral: '$(touch PWNED)'\n",
        )
        self.commit("-v.txt", "notes.txt")
        proc = self.locate('@@-v @@"$(touch PWNED)" @@\'$(touch PWNED)\'', self.repo)
        self.assertEqual(
            parse_blocks(context_of(proc)),
            [
                ("-v", ["- 이름 일치: -v.txt", "- 본문 언급: notes.txt"]),
                ("$(touch PWNED)", ["- 이름 일치: 없음", "- 본문 언급: notes.txt"]),
                ("'$(touch", ["- 이름 일치: 없음", "- 본문 언급: notes.txt"]),
            ],
        )
        self.assertFalse(os.path.exists(os.path.join(self.repo, "PWNED")))
        self.assertFalse(os.path.exists(os.path.join(self.base, "PWNED")))

    def test_only_first_five_markers_are_searched(self):
        prompt = " ".join("@@m%d" % i for i in range(1, 8))
        text = self.context(prompt, self.repo)
        self.assertEqual(parse_blocks(text), [("m%d" % i, ["- 결과 없음"]) for i in range(1, 6)])
        # 나머지 표식을 검색하지 않았다는 사실을 적어 둡니다.
        self.assertIn("\n표식이 5개를 넘어 처음 5개만 검색했습니다.\n", text)

    def test_stops_content_search_when_time_budget_runs_out(self):
        # (왜: git grep가 끝나지 않아도 hook은 5초 예산 안에 끝나고 이름 일치는 넘겨야 합니다.)
        real_git = shutil.which("git")
        self.assertIsNotNone(real_git, "테스트에 git이 필요합니다")
        fake_dir = os.path.join(self.base, "fake-bin")
        write_file(
            os.path.join(fake_dir, "git"),
            "#!/bin/sh\nif [ \"$1\" = grep ]; then\n  exec sleep 30\nfi\nexec %s \"$@\"\n" % shlex.quote(real_git),
        )
        os.chmod(os.path.join(fake_dir, "git"), 0o755)
        started = time.monotonic()
        proc = self.locate("@@calc @@notes", self.repo, {"PATH": fake_dir + os.pathsep + os.environ["PATH"]})
        elapsed = time.monotonic() - started
        self.assertGreaterEqual(elapsed, 4.0)  # 가짜 git이 정말 걸렸다는 뜻입니다.
        self.assertLess(elapsed, 9.0)  # hook timeout(10초) 안에 끝났다는 뜻입니다.
        limited = "- 본문 언급: 없음 (시간 제한으로 일부만 검색)"
        self.assertEqual(
            parse_blocks(context_of(proc)),
            [("calc", [CALC_NAMES, limited]), ("notes", ["- 이름 일치: docs/notes.md", limited])],
        )


class PlainDirTestCase(TempDirTestCase):
    """git 저장소가 아닌 디렉터리에서의 검색(디렉터리 순회)."""

    def setUp(self):
        super().setUp()
        self.plain = os.path.join(self.base, "plain")
        files = {"calc.py": "x\n", "notes.md": "see Calc here\n", "real/inside.txt": "inside\n"}
        for skip in ("node_modules/pkg", ".venv/lib", "venv/lib", "__pycache__", ".mypy_cache",
                     ".pytest_cache", "dist", "build", ".tox/x"):
            files[skip + "/calc.txt"] = "calc\n"
        for rel, content in files.items():
            write_file(os.path.join(self.plain, rel), content)
        os.symlink("calc.py", os.path.join(self.plain, "calc_link.py"))
        os.symlink("real", os.path.join(self.plain, "linked"))
        self.where = self.plain

    def test_walks_directory_and_skips_build_dirs_and_symlinks(self):
        text = self.context("@@calc", self.plain)
        self.assertEqual(
            text,
            "\n".join([
                HEADER % os.path.realpath(self.plain),
                "표식 'calc'",
                "- 이름 일치: calc.py",
                "- 본문 언급: notes.md",
            ]),
        )

    def test_walk_ignores_case(self):
        self.assertEqual(
            parse_blocks(self.context("@@CALC", self.plain)),
            [("CALC", ["- 이름 일치: calc.py", "- 본문 언급: notes.md"])],
        )

    def test_walk_does_not_follow_links_leaving_root(self):
        outside = os.path.join(self.base, "outside")
        write_file(os.path.join(outside, "calc_outside.py"), "calc\n")
        os.symlink(os.path.join("..", "outside", "calc_outside.py"), os.path.join(self.plain, "calc_outside.py"))
        os.symlink(os.path.join("..", "outside"), os.path.join(self.plain, "linked_outside"))
        self.assertEqual(parse_blocks(self.context("@@calc_outside", self.plain)), [("calc_outside", ["- 결과 없음"])])

    def test_walk_skips_large_and_binary_files(self):
        # 1MB까지는 읽고(경계 포함), 그보다 크거나 처음 8KB에 NUL이 있으면 건너뜁니다.
        limit = 1024 * 1024
        write_file(os.path.join(self.plain, "edge.md"), "x" * (limit - 5) + "zzqx\n")
        write_file(os.path.join(self.plain, "big.md"), "x" * (limit - 4) + "zzqx\n")
        write_file(os.path.join(self.plain, "blob.dat"), "\0" * 10 + "zzqx\n")
        self.assertEqual(
            parse_blocks(self.context("@@zzqx")),
            [("zzqx", ["- 이름 일치: 없음", "- 본문 언급: edge.md"])],
        )

    def test_walk_caps_each_category_at_ten(self):
        for i in range(15):
            write_file(os.path.join(self.plain, "gen", "calc_%02d.py" % i), "x\n")
            write_file(os.path.join(self.plain, "docs", "page_%02d.md" % i), "see calc %d\n" % i)
        (names, mentions,) = parse_blocks(self.context("@@calc"))[0][1]
        # fixture의 calc.py와 notes.md도 걸리므로 새 파일 15개가 아니라 9개씩 보입니다.
        self.assertEqual(listed(names), ["calc.py"] + ["gen/calc_%02d.py" % i for i in range(9)])
        self.assertTrue(names.endswith(" 외 6개"), names)
        self.assertEqual(listed(mentions), ["notes.md"] + ["docs/page_%02d.md" % i for i in range(9)])
        self.assertTrue(mentions.endswith(" 외 6개"), mentions)


class UnitTestCase(unittest.TestCase):
    """순수 함수 단위 검사(모듈을 직접 불러 호출)."""

    def test_extract_markers(self):
        cases = [
            ("@@calc 설명해줘", ["calc"]),
            ("@@calc, @@calc. (@@calc)", ["calc"]),
            ('@@"my file" 열어줘', ["my file"]),
            ("@@CALC @@calc", ["CALC"]),  # 대소문자만 다른 표식은 한 번입니다.
            ("a@b.com @@ @@... @@", []),
            (" ".join("@@m%d" % i for i in range(8)), ["m%d" % i for i in range(8)]),
        ]
        for prompt, expected in cases:
            with self.subTest(prompt=prompt):
                self.assertEqual(locate_files.extract_markers(prompt), expected)

    def test_hits_line_marks_truncation(self):
        twelve = ["p%02d" % i for i in range(12)]
        self.assertEqual(locate_files.Hits(twelve).line(), ", ".join(twelve[:10]) + " 외 2개")
        # 전체 개수를 모르면(상한에 잘린 목록) '상위 10개'라고만 적습니다.
        self.assertEqual(locate_files.Hits(twelve, exact=False).line(), ", ".join(twelve[:10]) + " (상위 10개)")

    def test_scan_mentions_stops_at_deadline(self):
        root = tempfile.mkdtemp(prefix="file-locator-unit-")
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        files = ["a.txt", "b.txt", "c.txt"]
        for rel in files:
            write_file(os.path.join(root, rel), "see CALC\n")
        found, limited = locate_files.scan_mentions(root, files, ["calc"], time.monotonic() + 5)
        self.assertEqual((found, limited), ([list(files)], [False]))
        found, limited = locate_files.scan_mentions(root, files, ["calc"], time.monotonic() - 1)
        self.assertEqual(limited, [True])  # 예산이 끝나 다 찾지 못했다고 표시합니다.
        self.assertLess(len(found[0]), len(files))  # 첫 파일 뒤에 멈춥니다.


class WiringTestCase(TempDirTestCase):
    """hooks.json·plugin.json이 스크립트를 바르게 가리키는지."""

    def read_json(self, *parts):
        with open(os.path.join(PLUGIN_ROOT, *parts), encoding="utf-8") as handle:
            return json.load(handle)

    def test_hooks_json_declares_user_prompt_submit_hook(self):
        config = self.read_json("hooks", "hooks.json")
        self.assertEqual(sorted(config), ["description", "hooks"])
        (group,) = config["hooks"]["UserPromptSubmit"]
        (command,) = group["hooks"]
        self.assertEqual(command["type"], "command")
        self.assertEqual(command["command"], 'python3 -B "${CLAUDE_PLUGIN_ROOT}/hooks/locate_files.py"')
        self.assertEqual(command["timeout"], 10)

    def test_hooks_json_command_runs_as_declared(self):
        # hooks.json의 명령을 셸에 그대로 주어 ${CLAUDE_PLUGIN_ROOT} 치환까지 확인합니다.
        # 검색 대상은 빈 임시 디렉터리라 이 플러그인 저장소 상태에 의존하지 않습니다.
        config = self.read_json("hooks", "hooks.json")
        command = config["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]
        proc = subprocess.run(
            ["/bin/sh", "-c", command],
            cwd=self.base,
            input=json.dumps(hook_input("@@nosuchthing", self.base)).encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=isolated_env({"CLAUDE_PLUGIN_ROOT": PLUGIN_ROOT}),
            timeout=30,
        )
        self.assertIn("결과 없음", context_of(proc))

    def test_plugin_json_names_the_plugin(self):
        plugin = self.read_json(".claude-plugin", "plugin.json")
        self.assertEqual(plugin["name"], "file-locator")
        self.assertEqual(plugin["version"], "0.1.0")
        self.assertEqual(plugin["author"], {"name": "yarang"})
        self.assertEqual(plugin["license"], "MIT")


if __name__ == "__main__":
    unittest.main()
