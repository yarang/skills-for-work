#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""locate_files.py — 프롬프트의 @@ 표식으로 관련 파일을 찾아 추가 맥락으로 넘깁니다.

UserPromptSubmit에서 실행됩니다. 프롬프트에 @@name 또는 @@"name with spaces"
표식이 있으면 저장소(git이면 toplevel, 아니면 cwd) 안에서 파일을 찾아
additionalContext에 루트 기준 상대 경로를 적어 줍니다. 표식이 없으면 아무것도
출력하지 않습니다.

- 이름 일치: 파일 이름이나 확장자를 뺀 이름이 표식과 같거나, 이름이 표식으로
  시작하거나, 이름에 표식이 들어 있는 파일입니다. 표식에 / 가 있으면 경로의
  부분 문자열도 셉니다. 정확한 순서로 최대 10개입니다.
- 본문 언급: 내용에 표식이 대소문자 구분 없이 그대로 들어 있는 파일입니다.
  이름 일치로 이미 보여 준 파일은 뺍니다. 최대 10개입니다.
- 파일 목록은 git 저장소이면 git ls-files(-co --exclude-standard, .gitignore
  적용), 아니면 디렉터리 순회로 만듭니다. 심볼릭 링크와 실제 경로가 루트
  밖으로 나가는 항목은 뺍니다. (왜: 링크를 따라가 저장소 밖 파일 경로를
  알려 주는 일을 막습니다.)
- 맥락에는 파일 내용이 아니라 경로만 적습니다. (왜: 저장소 내용이 그대로
  맥락에 섞이지 않게 하기 위해서입니다.)
- 검색은 hook 전체 5초 예산 안에서 끝냅니다. 못 다 하면 멈추고 그 사실을
  적습니다.
- 내부 오류는 fail-open입니다(stderr 한 줄, exit 1). exit 2는 쓰지 않습니다.
- 표식은 git grep에 -e 뒤 인자 하나로 넘기고 셸은 쓰지 않으므로 -v 나
  $(...) 같은 글자열은 명령이 아니라 그대로인 검색어입니다.
"""

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import unicodedata

# hook timeout이 10초이므로 그 안에서 끝내야 합니다. HOOK_BUDGET_S는 검색 전체
# 예산이고 GIT_TIMEOUT_S는 git 한 번의 시간 제한 상한입니다.
HOOK_BUDGET_S = 5.0
GIT_TIMEOUT_S = 8

# 한 번에 찾는 표식 수와 한 부류(이름 일치·본문 언급)에 보여 주는 경로 수입니다.
MAX_MARKERS = 5
MAX_RESULTS = 10

# git이 없을 때의 한계입니다: 디렉터리 순회 파일 수, 본문을 읽는 최대 크기,
# 이진 파일 판별용 미리보기 크기.
MAX_WALK_FILES = 20000
MAX_SCAN_BYTES = 1024 * 1024
NUL_SNIFF_BYTES = 8192

# git이 없을 때 순회에서 건너뛰는 디렉터리입니다. 만들어지는 것이나 의존성입니다.
SKIP_DIRS = frozenset((
    ".git", "node_modules", ".venv", "venv", "__pycache__",
    ".mypy_cache", ".pytest_cache", "dist", "build", ".tox",
))

MARKER_RE = re.compile(r'@@"([^"\r\n]*)"|@@([^\s]+)')
TRAILING_PUNCT = ",.;:!?)"

STARTED = time.monotonic()


class HookError(Exception):
    """예상 못 한 내부 오류. stderr 한 줄과 exit 1(fail-open)로 처리합니다."""


class GitTimeout(HookError):
    """git이 시간 안에 끝나지 않았습니다. 본문 검색(git grep)만 이것을 '일부만 검색'으로 바꿉니다."""


class Hits:
    """한 번의 검색 결과: 보여 줄 순서로 놓인 경로들과 잘림 정보.

    exact는 전체 개수를 알고 있다는 뜻입니다(10개가 넘으면 '외 N개'). 모르면
    '(상위 10개)'를 씁니다. limited는 시간 예산이 끝나 다 찾지 못했다는 뜻입니다.
    """

    def __init__(self, paths=(), exact=True, limited=False):
        self.paths = list(paths)
        self.exact = exact and not limited
        self.limited = limited

    def line(self):
        """'- 이름 일치: a, b 외 3개' 줄에서 콜론 뒷부분을 만듭니다."""
        shown = self.paths[:MAX_RESULTS]
        text = ", ".join(shown) if shown else "없음"
        if len(self.paths) > MAX_RESULTS:
            if self.exact:
                text += " 외 %d개" % (len(self.paths) - MAX_RESULTS)
            else:
                text += " (상위 %d개)" % MAX_RESULTS
        if self.limited:
            text += " (시간 제한으로 일부만 검색)"
        return text


def run_hook(main_fn):
    """main()을 감싸 fail-open으로 끝냅니다.

    (왜: exit 2는 사용자 입력을 차단합니다. JSON 파싱 실패, git 실패, 예상 못 한
    예외는 stderr 한 줄만 남기고 exit 1로 통과시킵니다.)
    """
    try:
        main_fn()
    except HookError as exc:
        sys.stderr.write("locate_files.py: %s\n" % exc)
        sys.exit(1)
    except Exception as exc:  # noqa: BLE001 — 예상 못 한 예외도 통과시킵니다.
        sys.stderr.write("locate_files.py: 예상 못 한 오류: %r\n" % exc)
        sys.exit(1)


def main():
    data = read_input()
    event = data.get("hook_event_name")
    if isinstance(event, str) and event != "UserPromptSubmit":
        return  # 이 스크립트는 UserPromptSubmit용입니다. 다른 입력은 조용히 통과합니다.
    prompt = data.get("prompt")
    if not isinstance(prompt, str):
        raise HookError("hook 입력에 prompt 문자열이 없습니다")
    markers = extract_markers(prompt)
    if not markers:
        return
    cwd = input_cwd(data)
    deadline = STARTED + HOOK_BUDGET_S
    root, in_git = find_root(cwd, deadline)
    listing = list_files(root, in_git, deadline)
    results = collect(root, listing, in_git, markers[:MAX_MARKERS], deadline)
    emit(render(root, results, len(markers) > MAX_MARKERS))


def read_input():
    """stdin의 hook 입력 JSON을 dict로 돌려줍니다.

    (왜: hook 프로세스의 로캘이 보장되지 않으므로 표준 입출력의 인코딩에 기대지
    않고 바이트를 UTF-8로 직접 읽습니다.)
    """
    raw = sys.stdin.buffer.read()
    if not raw.strip():
        raise HookError("hook 입력이 비었습니다")
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError as exc:
        raise HookError("hook 입력을 JSON으로 해석하지 못했습니다: %s" % exc)
    if not isinstance(data, dict):
        raise HookError("hook 입력이 JSON 객체가 아닙니다")
    return data


def input_cwd(data):
    """입력의 cwd를 실제 경로로 돌려줍니다.

    (왜: 계약은 prompt와 cwd가 있는 JSON 객체입니다. cwd가 없으면 어디서 찾을지
    정할 수 없으므로 조용히 넘기지 않고 오류로 알립니다. exit 1이라 세션은
    막히지 않습니다.)
    """
    raw = data.get("cwd")
    if not isinstance(raw, str) or not raw:
        raise HookError("hook 입력에 cwd가 없습니다")
    if not os.path.isabs(raw):
        raw = os.path.join(os.getcwd(), raw)
    real = os.path.realpath(raw)
    if not os.path.isdir(real):
        raise HookError("cwd가 디렉터리가 아닙니다: %s" % raw)
    return real


def extract_markers(prompt):
    """프롬프트에서 @@ 표식 이름을 등장 순서대로 뽑습니다(중복 없이).

    따옴표 표식(@@"my file")은 공백을 가질 수 있습니다. 따옴표 없는 표식은
    공백 전까지이고 끝의 문장 부호(, ; : ! ? ) .)는 뗍니다. 조사는 떼지
    않습니다(@@calc을의 검색어는 calc을입니다). (왜: 조사 경계를 규칙으로
    가르는 일이 오탐보다 흔하므로 간단한 규칙을 택합니다.) 검색어로 쓸 수
    없는 이름(빈 이름, NUL, UTF-8로 나타낼 수 없는 글자)은 버립니다.
    """
    names, seen = [], set()
    for match in MARKER_RE.finditer(prompt):
        quoted, bare = match.group(1), match.group(2)
        name = quoted.strip() if quoted is not None else bare.rstrip(TRAILING_PUNCT)
        folded = fold(name)
        # (왜: 비교가 모두 fold이므로 대소문자만 다른 표식은 결과가 같습니다. 한 번만 검색합니다.)
        if folded and folded not in seen and is_searchable(name):
            seen.add(folded)
            names.append(name)
    return names


def is_searchable(name):
    """이름을 git 인자와 파일 이름 비교에 쓸 수 있는지.

    (왜: NUL이나 짝이 없는 서러게이트가 있으면 git에 넘길 때 예외가 나서 hook
    전체가 실패합니다. 그런 이름은 파일 이름에 있을 수 없으니 버립니다.)
    """
    if "\0" in name:
        return False
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def fold(text):
    """비교용으로 유니코드 정규화(NFC) 뒤 대소문자를 접습니다.

    (왜: macOS의 HFS+는 파일 이름을 NFD로 바꿔 두므로 같은 한글이라도 정규화
    없이는 표식과 파일 이름이 다르게 보입니다.)
    """
    return unicodedata.normalize("NFC", text).casefold()


def find_root(cwd, deadline):
    """검색 루트와 git 사용 여부를 돌려줍니다.

    cwd가 git 작업 트리 안이면 (toplevel, True), 아니면 (cwd의 실제 경로,
    False)입니다. (왜: toplevel을 못 찾는 원인이 저장소 밖인지 손상된 저장소인지
    가리지 않고 디렉터리 순회로 대체합니다. 이 hook은 편의 기능이라 git을 못
    쓰면 결과가 없는 것보다 순회 결과가 낫습니다.)
    """
    if shutil.which("git") is None:
        return os.path.realpath(cwd), False
    out = run_git(["rev-parse", "--show-toplevel"], cwd, git_timeout(deadline))
    if out.returncode == 0:
        lines = [line for line in out.stdout.decode("utf-8", "replace").splitlines() if line.strip()]
        if len(lines) == 1:
            return os.path.realpath(lines[0]), True
        raise HookError("git rev-parse 출력이 예상과 다릅니다")
    return os.path.realpath(cwd), False


def list_files(root, in_git, deadline):
    """검색 대상 파일(루트 기준 상대 경로, / 구분)을 만듭니다.

    git 저장소이면 git ls-files, 아니면 디렉터리 순회입니다. 둘 다 심볼릭
    링크와 실제 경로가 루트 밖으로 나가는 항목을 뺍니다. 상한이나 시간 예산으로
    목록이 잘리면 exact가 False입니다.
    """
    if not in_git:
        return walk_files(root, deadline)
    return filter_listed(root, git_files(root, deadline), deadline)


def git_files(root, deadline):
    """git ls-files로 추적 파일과 무시되지 않는 추적 안 된 파일의 경로를 받습니다.

    (왜: -z는 경로를 그대로 주어 공백·한글 이름이 깨지지 않고, --exclude-standard는
    .gitignore를 적용해 무시된 파일을 뺍니다.)
    """
    out = run_git(["ls-files", "-co", "--exclude-standard", "-z"], root, git_timeout(deadline))
    if out.returncode != 0:
        raise HookError("git ls-files 실패: %s" % first_line(out.stderr))
    return split_z(out.stdout)


def split_z(data):
    """-z 출력(바이트, NUL 구분)을 경로 목록으로 바꿉니다."""
    return [path for path in data.decode("utf-8", "replace").split("\0") if path]


def filter_listed(root, listed, deadline):
    """git 목록에서 심볼릭 링크, 일반 파일 아닌 항목, 실제 경로가 루트 밖인 항목을 뺍니다.

    (왜: git은 심볼릭 링크와 중첩 저장소 디렉터리도 목록에 올리고, 디렉터리가
    링크로 바뀌었으면 추적 경로가 루트 밖 파일을 가리킬 수 있습니다.) 디렉터리의
    realpath는 디렉터리마다 한 번만 계산합니다.
    """
    real_root = os.path.realpath(root)
    inside = {}
    files = []
    for rel in listed:
        abs_path = os.path.join(root, rel)
        if not is_regular_file(abs_path):
            continue
        parent = os.path.dirname(abs_path)
        if parent not in inside:
            inside[parent] = is_under(os.path.realpath(parent), real_root)
        if inside[parent]:
            files.append(rel)
        if time.monotonic() > deadline:
            return Hits(files, exact=False, limited=True)
    return Hits(files)


def walk_files(root, deadline):
    """디렉터리를 순회해 일반 파일의 상대 경로를 모읍니다(git이 없을 때).

    (왜: .git, node_modules 같은 크거나 만들어지는 디렉터리는 건너뛰고
    followlinks=False라 링크된 디렉터리 안으로 들어가지 않습니다. 이름순으로
    순회해 결과가 실행마다 같게 하고, 파일 수 상한이나 시간 예산에서 멈춥니다.)
    """
    files = []
    for current, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(name for name in dirnames if name not in SKIP_DIRS)
        for filename in sorted(filenames):
            abs_path = os.path.join(current, filename)
            if is_regular_file(abs_path):
                files.append(rel_path(abs_path, root))
            if len(files) >= MAX_WALK_FILES:
                return Hits(files, exact=False)
        if time.monotonic() > deadline:
            return Hits(files, exact=False, limited=True)
    return Hits(files)


def is_regular_file(abs_path):
    """심볼릭 링크가 아닌 일반 파일인지. (왜: lstat은 링크를 따라가지 않으므로 링크를 빼는 데 알맞습니다.) 사라진 파일은 False입니다."""
    try:
        return stat.S_ISREG(os.lstat(abs_path).st_mode)
    except OSError:
        return False


def rel_path(abs_path, root):
    """루트 기준 상대 경로. 구분자는 / 로 통일합니다."""
    return os.path.relpath(abs_path, root).replace(os.sep, "/")


def is_under(path, root):
    """path가 root와 같거나 그 아래에 있는지."""
    return path == root or path.startswith(root + os.sep)


def collect(root, listing, in_git, markers, deadline):
    """표식마다 (표식, 이름 일치, 본문 언급) 결과를 만듭니다."""
    described = describe_files(listing.paths)
    names = [name_hits(described, name) for name in markers]
    mentions, limited = find_mentions(root, listing.paths, in_git, markers, deadline)
    results = []
    for index, name in enumerate(markers):
        # (왜: 이름 일치로 이미 보여 준 파일은 본문 언급에 다시 적지 않습니다.)
        shown = set(names[index][:MAX_RESULTS])
        rest = sorted((path for path in mentions[index] if path not in shown), key=path_key)
        by_name = Hits(names[index], listing.exact, listing.limited)
        results.append((name, by_name, Hits(rest, listing.exact, limited[index])))
    return results


def describe_files(files):
    """이름 비교에 쓸 값을 파일마다 미리 계산합니다. (접힌 경로, 접힌 이름, 접힌 줄기, 경로)"""
    described = []
    for path in files:
        base = path.rsplit("/", 1)[-1]
        described.append((fold(path), fold(base), fold(os.path.splitext(base)[0]), path))
    return described


def name_hits(described, name):
    """이름이 표식과 관련 있는 파일을 (등급, 경로 길이, 경로) 순으로 돌려줍니다.

    등급은 0 이름 같음, 1 줄기(확장자를 뺀 이름) 같음, 2 이름이 표식으로 시작,
    3 이름에 표식이 들어 있음입니다. 표식에 / 가 있으면 경로에 들어 있어도
    3등급입니다. 비교는 모두 fold입니다.
    """
    key = fold(name)
    ranked = []
    for path_folded, base, stem, path in described:
        if base == key:
            rank = 0
        elif stem == key:
            rank = 1
        elif base.startswith(key):
            rank = 2
        elif key in base or ("/" in key and key in path_folded):
            rank = 3
        else:
            continue
        ranked.append((rank, len(path), path))
    return [path for _, _, path in sorted(ranked)]


def path_key(path):
    """본문 언급 목록의 순서: 짧은 경로 먼저, 같으면 이름순."""
    return (len(path), path)


def find_mentions(root, files, in_git, markers, deadline):
    """표식별로 내용에 표식이 들어 있는 파일 경로 목록을 만듭니다.

    (목록들, 시간 제한으로 다 찾지 못한 표식들)을 돌려줍니다. git이면 git grep,
    아니면 파일을 직접 읽습니다.
    """
    if not in_git:
        return scan_mentions(root, files, markers, deadline)
    found = [grep_mentions(root, name, deadline) for name in markers]
    allowed = set(files)
    # (왜: git grep 결과에서도 목록에서 뺀 항목(심볼릭 링크 등)을 빼야 두 부류의 기준이 같습니다.)
    lists = [[path for path in hits if path in allowed] if hits is not None else [] for hits in found]
    return lists, [hits is None for hits in found]


def grep_mentions(root, name, deadline):
    """git grep -l -i -F --untracked로 내용에 표식이 들어 있는 파일을 찾습니다.

    (왜: 표식은 -e 뒤에 인자 하나로 넘기고 셸을 쓰지 않으므로 -v 나 $(...)도
    명령이 아니라 그대로인 검색어입니다. -z로 경로를 그대로 받고,
    --untracked는 .gitignore를 지킵니다. exit 1은 걸린 파일이 없다는 뜻이고
    오류가 아닙니다.) 남은 예산이 없거나 git이 시간 안에 끝나지 않으면 None.
    """
    left = deadline - time.monotonic()
    if left <= 0:
        return None
    args = ["grep", "-l", "-i", "-F", "-z", "--untracked", "-e", name, "--"]
    try:
        out = run_git(args, root, min(left, GIT_TIMEOUT_S))
    except GitTimeout:
        return None
    if out.returncode == 1:
        return []
    if out.returncode != 0:
        raise HookError("git grep 실패: %s" % first_line(out.stderr))
    return split_z(out.stdout)


def scan_mentions(root, files, markers, deadline):
    """파일을 직접 읽어 표식별 언급 목록을 만듭니다(git이 없을 때). 파일은 한 번만 읽습니다.

    (목록들, 시간 제한으로 멈춘 표식들)을 돌려줍니다. (왜: 표식마다 다시 읽으면
    읽기가 파일 수 × 표식 수만큼 늘어납니다.) 예산이 끝나면 멈춥니다.
    """
    keys = [fold(name) for name in markers]
    found = [[] for _ in markers]
    for rel in files:
        text = read_text(os.path.join(root, rel))
        if text is not None:
            for key, bucket in zip(keys, found):
                if key in text:
                    bucket.append(rel)
        if time.monotonic() > deadline:
            return found, [True] * len(markers)
    return found, [False] * len(markers)


def read_text(abs_path):
    """비교용으로 접은 본문을 돌려줍니다. 크거나, 이진이거나, 읽지 못하는 파일은 None.

    (왜: 1MB 넘는 파일과 처음 8KB에 NUL 바이트가 있는 파일은 커서, 또는 이진이라
    시간만 쓰입니다.) UTF-8로 읽되 깨진 바이트는 바꿔 적습니다.
    """
    try:
        with open(abs_path, "rb") as handle:
            data = handle.read(MAX_SCAN_BYTES + 1)
    except OSError:
        return None
    if len(data) > MAX_SCAN_BYTES or b"\0" in data[:NUL_SNIFF_BYTES]:
        return None
    return fold(data.decode("utf-8", "replace"))


def render(root, results, capped):
    """additionalContext 본문을 만듭니다. capped는 표식이 5개를 넘어 잘린 경우입니다."""
    lines = ["[file-locator] 프롬프트의 @@ 표식으로 찾은 파일입니다. 루트: %s" % root]
    if capped:
        lines.append("표식이 %d개를 넘어 처음 %d개만 검색했습니다." % (MAX_MARKERS, MAX_MARKERS))
    for name, names, mentions in results:
        lines.append("표식 '%s'" % name)
        if not names.paths and not mentions.paths and not names.limited and not mentions.limited:
            lines.append("- 결과 없음")
        else:
            lines.append("- 이름 일치: %s" % names.line())
            lines.append("- 본문 언급: %s" % mentions.line())
    return "\n".join(lines)


def emit(text):
    """additionalContext JSON을 stdout에 한 줄로 씁니다(exit 0)."""
    payload = {
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": text,
        }
    }
    sys.stdout.buffer.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))


def run_git(args, cwd, timeout):
    """git을 실행합니다. 실패 메시지는 영어로 고정합니다(기록용). 셸은 쓰지 않습니다."""
    env = dict(os.environ)
    env["LC_ALL"] = "C"
    try:
        return subprocess.run(
            ["git"] + list(args),
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise GitTimeout("git %s이(가) %.1f초 안에 끝나지 않았습니다" % (args[0], timeout))
    except OSError as exc:
        raise HookError("git을 실행하지 못했습니다: %s" % exc)


def git_timeout(deadline):
    """git 한 번에 줄 수 있는 시간(초). 예산의 남은 분이되 상한을 넘지 않고, 최소 1초는 둡니다."""
    return max(1.0, min(GIT_TIMEOUT_S, deadline - time.monotonic()))


def first_line(text):
    """실패 메시지의 첫 줄만 떼어 냅니다(기록용)."""
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    for line in text.splitlines():
        line = line.strip()
        if line:
            return line
    return "(이유 없음)"


if __name__ == "__main__":
    run_hook(main)
