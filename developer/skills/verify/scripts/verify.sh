#!/usr/bin/env bash
# verify.sh — 대상 디렉터리의 매니페스트를 보고 포맷·린트·타입·테스트 검사를 돌립니다.
#
# 사용법: verify.sh [대상 디렉터리]
# 종료 코드: 0 통과, 1 차단, 2 사용법 오류(디렉터리 없음, 또는 매니페스트도 스크립트도 없음)
#
# macOS 기본 bash(3.2)에서도 돌도록 연관 배열과 빈 배열 펼치기를 쓰지 않습니다.
set -uo pipefail

TARGET="${1:-.}"
[ -d "$TARGET" ] || { echo "디렉터리가 없습니다: $TARGET" >&2; exit 2; }
cd "$TARGET" || exit 2

LOG_DIR="$(mktemp -d "${TMPDIR:-/tmp}/verify.XXXXXX")"
trap 'rm -rf "$LOG_DIR"' EXIT

# 테스트 러너가 감시(watch) 모드로 멈추지 않게 합니다.
export CI=true

# 검사 결과: 같은 인덱스끼리 한 건입니다.
NAMES=()    # 검사 이름
KINDS=()    # format | lint | type | test
RESULTS=()  # pass | fail | skip

# 참고: 종료 코드에 영향을 주지 않는 알림(예: 경계·순환 검사 설정이 없음)
NOTES=()

has() { command -v "$1" >/dev/null 2>&1; }

# lock_dir <잠금 파일>... — 지금 디렉터리부터 저장소 루트(저장소가 아니면 /)까지 올라가며,
# 주어진 잠금 파일 중 하나라도 있는 가장 가까운 디렉터리를 출력합니다. 없으면 1.
# 워크스페이스 멤버는 잠금 파일이 루트에만 있어 위로 찾아야 하고, 가장 가까운 것을 써야
# 자기 잠금 파일이 있는 하위 프로젝트가 상위 잠금 파일에 끌려가지 않습니다.
lock_dir() {
  local d top f
  d="$(pwd -P)"
  top="$(git rev-parse --show-toplevel 2>/dev/null || echo /)"
  while :; do
    for f in "$@"; do
      [ -f "$d/$f" ] && { echo "$d"; return 0; }
    done
    # -ef: 대소문자만 다른 경로(APFS)나 별칭으로 들어와도 같은 디렉터리면 저장소 루트에서 멈춥니다.
    { [ "$d" = "$top" ] || [ "$d" -ef "$top" ] || [ "$d" = / ]; } && return 1
    d="$(dirname "$d")"
  done
}

record() {
  NAMES+=("$1")
  KINDS+=("$2")
  RESULTS+=("$3")
}

# note <내용> — 종료 코드에 영향을 주지 않는 참고를 한 건 더합니다.
note() { NOTES+=("$1"); }

# run_check <이름> <종류> <명령...>
run_check() {
  local name="$1" kind="$2"
  shift 2
  local log="$LOG_DIR/${#NAMES[@]}.log"
  if "$@" >"$log" 2>&1; then
    record "$name" "$kind" pass
  else
    record "$name" "$kind" fail
    echo "── 실패: $name"
    echo "   명령: $*"
    tail -n 40 "$log" | sed 's/^/   /'
  fi
}

# skip_check <이름> <종류> <이유>
skip_check() {
  record "$1" "$2" skip
  echo "── 건너뜀: $1 — $3"
}

# fail_check <이름> <종류> <이유> — 도구를 돌리지 않고 실패로 적습니다.
# 설정은 있는데 도구가 없을 때 씁니다. 건너뜀으로 두면 설정으로 막은 경계를 확인하지
# 않고 지나칠 수 있으므로 실패로 남깁니다.
fail_check() {
  record "$1" "$2" fail
  echo "── 실패: $1 — $3"
}

# dependency-cruiser 설정 파일 후보. 여럿이면 이 순서로 첫 번째를 씁니다.
DEPCRUISE_CONFIGS=(
  .dependency-cruiser.js .dependency-cruiser.cjs .dependency-cruiser.mjs
  .dependency-cruiser.ts .dependency-cruiser.cts .dependency-cruiser.mts
  .dependency-cruiser.json
)

# depcruise_config — 대상 디렉터리의 설정 파일 이름을 출력합니다. 없으면 1.
depcruise_config() {
  local f
  for f in "${DEPCRUISE_CONFIGS[@]}"; do
    [ -f "$f" ] && { echo "$f"; return 0; }
  done
  return 1
}

# depcruise_bin — depcruise 실행 파일 경로를 출력합니다. 대상 디렉터리 것을 먼저 쓰고,
# 없으면 잠금 파일 디렉터리($ld, check_node이 구함)의 것을 씁니다. 없으면 1.
# 패키지 매니저의 exec·npx·bunx는 없는 패키지를 내려받을 수 있어 쓰지 않습니다.
depcruise_bin() {
  local candidate=./node_modules/.bin/depcruise
  [ -x "$candidate" ] && { echo "$candidate"; return 0; }
  [ -n "$ld" ] || return 1
  candidate="$ld/node_modules/.bin/depcruise"
  [ -x "$candidate" ] && { echo "$candidate"; return 0; }
  return 1
}

# 경계·순환 검사(dependency-cruiser). check_node 안에서만 부릅니다($ld, $pm 사용).
# 설정이 있을 때만 돌리고, 설정이 없으면 결과에 적지 않고 참고만 남깁니다.
# 검사 대상은 src/가 있으면 src, 없으면 . 입니다. -- 는 대상 경로가 설정 파일
# 인자로 해석되지 않게 합니다. bun이면 런타임도 bun이므로 실행 파일을 bun으로 돌립니다.
check_depcruise() {
  local config bin target=.
  if ! config="$(depcruise_config)"; then
    note "경계·순환 검사 설정 없음 (dependency-cruiser)"
    return 0
  fi
  if ! bin="$(depcruise_bin)"; then
    fail_check "depcruise" lint "설정은 있으나 dependency-cruiser가 설치되지 않음"
    return 0
  fi
  [ -d src ] && target=src
  if [ "$pm" = bun ]; then
    run_check "depcruise" lint bun "$bin" --config "$config" --output-type err -- "$target"
  else
    run_check "depcruise" lint "$bin" --config "$config" --output-type err -- "$target"
  fi
  return 0
}

# Node 검사의 패키지 매니저는 가장 가까운 잠금 파일로 고릅니다. 같은 디렉터리에
# 잠금 파일이 여럿이면 bun → pnpm → yarn → npm 순서로 고릅니다. bun은 런타임을
# 스스로 제공하므로 node가 없어도 됩니다(있는 것은 bun만 확인). package.json
# 스크립트 존재 확인도 bun이면 bun -e로 합니다. node -e와 달리 bun -e의 인자
# 전달은 버전에 따라 다를 수 있어 스크립트 이름을 코드에 넣어 확인합니다.
check_node() {
  [ -f package.json ] || return 0
  local pm=npm probe=node ld
  if ld="$(lock_dir bun.lock bun.lockb pnpm-lock.yaml yarn.lock package-lock.json npm-shrinkwrap.json)"; then
    if [ -f "$ld/bun.lock" ] || [ -f "$ld/bun.lockb" ]; then
      pm=bun
      probe=bun
    elif [ -f "$ld/pnpm-lock.yaml" ]; then
      pm=pnpm
    elif [ -f "$ld/yarn.lock" ]; then
      pm=yarn
    fi
  fi
  if [ "$pm" = bun ]; then
    if ! has bun; then
      skip_check "bun" test "bun이 없음"
      return 0
    fi
  elif ! has node || ! has "$pm"; then
    skip_check "node" test "node 또는 $pm 이 없음"
    return 0
  fi

  local pair script kind
  for pair in typecheck:type lint:lint test:test; do
    script="${pair%%:*}"
    kind="${pair##*:}"
    if "$probe" -e "const s=require('./package.json').scripts||{};process.exit(s['$script']?0:1)"; then
      run_check "$pm run $script" "$kind" "$pm" run "$script"
    else
      skip_check "$pm run $script" "$kind" "package.json에 $script 스크립트가 없음"
    fi
  done
  check_depcruise
}

# import-linter는 설정을 세 곳에 둘 수 있습니다. 하나라도 있으면 검사합니다.
# 섹션 머리줄은 줄 시작에서만 찾습니다([tool.importlinter]와 [importlinter]를 구분).
has_import_linter_config() {
  [ -f .importlinter ] ||
    grep -q '^\[importlinter\]' setup.cfg 2>/dev/null ||
    grep -q '^\[tool\.importlinter\]' pyproject.toml 2>/dev/null
}

# 경계·순환 검사(import-linter). check_python 안에서만 부릅니다($run, py_has 사용).
# 설정이 있을 때만 돌리고, 설정이 없으면 결과에 적지 않고 참고만 남깁니다.
check_import_linter() {
  if ! has_import_linter_config; then
    note "경계·순환 검사 설정 없음 (import-linter)"
  elif py_has lint-imports; then
    # 인자 없이 현재 디렉터리의 설정을 씁니다.
    run_check "lint-imports" lint $run lint-imports
  else
    fail_check "lint-imports" lint "설정은 있으나 lint-imports가 없음"
  fi
  return 0
}

check_python() {
  [ -f pyproject.toml ] || [ -f requirements.txt ] || return 0

  # uv 프로젝트(워크스페이스 멤버 포함)면 가상환경 안에서 실행합니다. 일부러 따옴표 없이 펼칩니다.
  # --frozen: 매니페스트와 잠금 파일이 어긋나도 uv.lock을 다시 풀어 쓰지 않습니다(보호 경로).
  # 멤버 디렉터리에서 실행하면 uv가 그 멤버를 대상으로 잡습니다. pyproject.toml이 없는
  # 디렉터리(requirements.txt만 있음)는 uv 프로젝트가 아니므로 위의 uv 환경을 빌려 쓰지 않습니다.
  # 위에 uv.lock이 있어도 워크스페이스 멤버가 아니면 uv가 자기 uv.lock을 찾다가 실패합니다.
  # 그 경우만 가상환경 밖에서 검사합니다. uv tree로 먼저 보는 것은 uv run과 달리 .venv를 만들지 않기 때문입니다.
  # 그 밖의 실패(빌드 실패, Python 버전, 손상된 잠금 파일)는 환경 준비 실패로 기록하고
  # Python 검사를 멈춥니다. 전역 도구로 돌려 통과하면 가려지기 때문입니다.
  # 가장 가까운 잠금 파일이 poetry.lock이면 poetry run을 쓰지 않고 현재 PATH에서 검사합니다.
  local run="" ld
  if [ -f pyproject.toml ] && has uv && ld="$(lock_dir uv.lock poetry.lock)" && [ -f "$ld/uv.lock" ]; then
    if [ "$ld" != "$(pwd -P)" ] && ! uv tree --frozen --depth 0 >"$LOG_DIR/uv-probe.log" 2>&1 &&
      grep -q 'Unable to find lockfile' "$LOG_DIR/uv-probe.log"; then
      echo "── 참고: $ld 의 uv 워크스페이스 멤버가 아니어서 가상환경 밖에서 검사합니다"
    elif uv run --frozen true >"$LOG_DIR/uv-probe.log" 2>&1; then
      run="uv run --frozen"
    else
      record "uv run --frozen (환경 준비)" test fail
      echo "── 실패: uv run --frozen (환경 준비)"
      tail -n 20 "$LOG_DIR/uv-probe.log" | sed 's/^/   /'
      return 0
    fi
  fi
  py_has() { $run sh -c "command -v $1" >/dev/null 2>&1; }

  if py_has ruff; then
    run_check "ruff format" format $run ruff format --check .
    run_check "ruff check" lint $run ruff check .
  else
    skip_check "ruff" lint "ruff가 설치되지 않음"
  fi

  if [ -f mypy.ini ] || grep -q '^\[tool\.mypy\]' pyproject.toml 2>/dev/null; then
    run_check "mypy" type $run mypy .
  elif [ -f pyrightconfig.json ] || grep -q '^\[tool\.pyright\]' pyproject.toml 2>/dev/null; then
    run_check "pyright" type $run pyright
  else
    skip_check "타입 검사" type "mypy·pyright 설정이 없음"
  fi

  if py_has pytest; then
    run_check "pytest" test $run pytest -q
  else
    skip_check "pytest" test "pytest가 설치되지 않음"
  fi
  check_import_linter
}

check_go() {
  [ -f go.mod ] || return 0
  if ! has go; then
    skip_check "go" test "go가 없음"
    return 0
  fi

  run_check "gofmt" format sh -c 'out=$(gofmt -l .); [ -z "$out" ] || { echo "포맷이 안 된 파일:"; echo "$out"; exit 1; }'
  run_check "go vet" lint go vet ./...
  if [ -f .golangci.yml ] || [ -f .golangci.yaml ] || [ -f .golangci.toml ]; then
    if has golangci-lint; then
      run_check "golangci-lint" lint golangci-lint run
    else
      skip_check "golangci-lint" lint "설정은 있으나 도구가 없음"
    fi
  fi
  run_check "go test -race" test go test -race ./...
}

check_rust() {
  [ -f Cargo.toml ] || return 0
  if ! has cargo; then
    skip_check "cargo" test "cargo가 없음"
    return 0
  fi

  run_check "cargo fmt" format cargo fmt --all --check
  run_check "cargo clippy" lint cargo clippy --all-targets --all-features -- -D warnings
  if [ -f .config/nextest.toml ] && cargo nextest --version >/dev/null 2>&1; then
    run_check "cargo nextest" test cargo nextest run --all-features
  else
    run_check "cargo test" test cargo test --all-features
  fi
}

# ── 스크립트 폴더(매니페스트 없음) ──────────────────────────────────────────────
# 플러그인 스킬 폴더처럼 SKILL.md, scripts/*.py|*.sh, tests/test_*.py만 있고 매니페스트가
# 없는 곳을 검사합니다. main이 매니페스트가 없을 때만 들어옵니다.

# 매니페스트 파일. check_node·check_python·check_go·check_rust가 보는 파일과 같아야 합니다.
# 매니페스트 종류를 더하면 그 함수들과 이 배열을 함께 고칩니다.
MANIFESTS=(package.json pyproject.toml requirements.txt go.mod Cargo.toml)

# has_manifest — 매니페스트가 하나라도 있으면 0. 매니페스트가 있으면 스크립트 폴더로
# 검사하지 않습니다(출력이 바뀌지 않게).
has_manifest() {
  local f
  for f in "${MANIFESTS[@]}"; do
    [ -f "$f" ] && return 0
  done
  return 1
}

# manifest_names — 매니페스트 이름을 ", "로 이어 붙여 출력합니다(종료 코드 2 메시지용).
# ${MANIFESTS[*]}는 구분자가 IFS에 달려 있어 쓰지 않습니다.
manifest_names() {
  local out="" f
  for f in "${MANIFESTS[@]}"; do
    out="${out:+$out, }$f"
  done
  echo "$out"
}

# find_scripts — 검사할 스크립트(.py, .sh)를 한 줄에 하나씩 ./ 로 시작하는 경로로 정렬해
# 출력합니다. 이름이 .으로 시작하는 디렉터리(.git, .venv 등 — 시작점 .은 제외), __pycache__,
# node_modules는 들어가지 않습니다(-prune). 파일 이름에 공백이 없다고 가정합니다.
# LC_ALL=C로 두어 정렬 순서가 지역 설정에 따라 바뀌지 않게 합니다.
find_scripts() {
  find . -type d \( -name '.*' ! -name '.' -o -name '__pycache__' -o -name 'node_modules' \) -prune -o \
    -type f \( -name '*.py' -o -name '*.sh' \) -print | LC_ALL=C sort
}

# count_lines <한 줄에 하나씩 놓인 목록> — 목록의 줄 수. 비어 있으면 0.
count_lines() { grep -c . <<< "$1"; }

# has_test_file <.py 파일 목록> — test_*.py 또는 *_test.py가 하나라도 있으면 0.
has_test_file() { grep -Eq '(^|/)(test_[^/]*|[^/]*_test)\.py$' <<< "$1"; }

# script_tool이 도구를 고를 수 없을 때 출력하는 값.
NO_TOOL="없음"

# script_tool <이름> — 스크립트 폴더 검사에 쓸 도구 실행 명령을 출력합니다.
# PATH에 있으면 그 실행 파일, 없고 uv가 있으면 uv run --no-project --with <이름> <이름>
# (저장소의 테스트 실행 관례와 같은 격리 실행), 둘 다 없으면 $NO_TOOL. 출력만 하고 판단은
# 호출하는 쪽이 합니다. 기존 $run처럼 따옴표 없이 펼쳐 씁니다.
script_tool() {
  if has "$1"; then
    echo "$1"
  elif has uv; then
    echo "uv run --no-project --with $1 $1"
  else
    echo "$NO_TOOL"
  fi
}

# check_scripts_mypy — 스크립트 폴더의 타입 검사. mypy.ini 또는 .mypy.ini가 있을 때만
# 돌립니다. 스크립트는 PEP 723 인라인 의존성을 갖는 경우가 많아 설정 없이 mypy를 돌리면
# import 오류만 나고, 프로젝트와 달리 [tool.mypy]를 둘 매니페스트가 없습니다.
# 설정이 있는데 도구가 없으면 skip이 아니라 실패입니다(경계·순환 검사와 같은 규칙).
check_scripts_mypy() {
  if ! [ -f mypy.ini ] && ! [ -f .mypy.ini ]; then
    note "타입 검사 설정 없음 (스크립트 폴더: mypy.ini를 두면 검사)"
    return 0
  fi
  local tool
  tool="$(script_tool mypy)"
  if [ "$tool" = "$NO_TOOL" ]; then
    fail_check "mypy" type "설정은 있으나 mypy·uv가 모두 없음"
  else
    run_check "mypy" type $tool .
  fi
}

# check_scripts_pytest <.py 파일 목록> — 테스트 파일이 하나 이상일 때만 돌립니다.
# 테스트 없는 스크립트를 통과시키지 않으므로 없으면 skip입니다(지금 정책상 차단).
check_scripts_pytest() {
  if ! has_test_file "$1"; then
    skip_check "pytest" test "테스트 파일 없음"
    return 0
  fi
  local tool
  tool="$(script_tool pytest)"
  if [ "$tool" = "$NO_TOOL" ]; then
    skip_check "pytest" test "pytest·uv가 모두 없음"
  else
    run_check "pytest" test $tool -q
  fi
}

# check_scripts_python <.py 파일 목록> — 스크립트 폴더의 Python 검사. check_scripts 안에서만
# 부릅니다. import-linter(경계·순환 검사)는 보지 않습니다.
check_scripts_python() {
  local ruff
  ruff="$(script_tool ruff)"
  if [ "$ruff" = "$NO_TOOL" ]; then
    skip_check "ruff" lint "ruff·uv가 모두 없음"
  else
    run_check "ruff format" format $ruff format --check .
    run_check "ruff check" lint $ruff check .
  fi
  check_scripts_mypy
  check_scripts_pytest "$1"
}

# check_scripts_shell <.sh 파일 목록> — 스크립트 폴더의 셸 검사. check_scripts 안에서만
# 부릅니다. bash -n은 파일마다 돌리고 하나라도 실패하면 한 건으로 실패입니다.
# -S warning이라 info·style 지적은 막지 않습니다. shellcheck는 파이썬 도구가 아니라
# uv로 받지 않고 PATH에 있을 때만 씁니다.
check_scripts_shell() {
  run_check "bash -n" lint sh -c 'for f in "$@"; do bash -n "$f" || exit 1; done' bash $1
  if has shellcheck; then
    run_check "shellcheck" lint shellcheck -S warning $1
  else
    skip_check "shellcheck" lint "shellcheck가 없음"
  fi
}

# check_scripts — 매니페스트가 없는 스크립트 폴더 검사. main이 매니페스트가 없을 때만
# 부릅니다. .py 또는 .sh이 하나 이상이어야 모드에 들어가고, 없으면 아무것도 기록하지
# 않아 종료 코드 2가 됩니다.
check_scripts() {
  local all py_files sh_files
  all="$(find_scripts)"
  [ -n "$all" ] || return 0
  py_files="$(grep '\.py$' <<< "$all")"
  sh_files="$(grep '\.sh$' <<< "$all")"
  note "매니페스트 없음 — 스크립트 폴더로 검사합니다 (Python $(count_lines "$py_files")개, 셸 $(count_lines "$sh_files")개)"
  [ -n "$py_files" ] && check_scripts_python "$py_files"
  [ -n "$sh_files" ] && check_scripts_shell "$sh_files"
  return 0
}

print_summary() {
  echo
  echo "## 검증 요약: $(pwd)"
  local i entry
  for i in "${!NAMES[@]}"; do
    printf '%-5s %-7s %s\n' "${RESULTS[$i]}" "${KINDS[$i]}" "${NAMES[$i]}"
  done
  # 참고는 종료 코드에 영향을 주지 않습니다(decide_exit은 NOTES를 보지 않음).
  # bash 3.2는 set -u에서 빈 배열을 펼치면 오류를 내므로 길이를 먼저 확인합니다.
  if [ "${#NOTES[@]}" -gt 0 ]; then
    for entry in "${NOTES[@]}"; do
      echo "참고: $entry"
    done
  fi
}

# 차단 정책: 모인 검사 결과를 보고 통과(0)인지 차단(1)인지 정합니다.
# 입력: 전역 배열 NAMES, KINDS(format|lint|type|test), RESULTS(pass|fail|skip)
#
# TODO(사용자): 팀의 차단 정책으로 바꾸세요. 정할 것:
#   - skip(도구 없음, 스크립트 없음)을 통과로 볼지, 차단으로 볼지
#   - format 실패만 있을 때도 차단할지 (자동으로 고칠 수 있는 문제)
#   - test 종류 검사가 하나도 pass하지 않았으면(전부 skip) 차단할지
#
# 지금은 임시 기본값(가장 엄격)입니다: fail이나 skip이 하나라도 있으면 차단합니다.
decide_exit() {
  local i
  for i in "${!RESULTS[@]}"; do
    case "${RESULTS[$i]}" in
      fail | skip) return 1 ;;
    esac
  done
  return 0
}

main() {
  check_node
  check_python
  check_go
  check_rust
  # 매니페스트가 없을 때만 스크립트 폴더로 검사합니다(매니페스트가 있으면 출력이 그대로).
  if ! has_manifest; then
    check_scripts
  fi

  if [ "${#NAMES[@]}" -eq 0 ]; then
    echo "매니페스트($(manifest_names))도 검사할 스크립트(.py, .sh)도 없습니다: $(pwd)" >&2
    exit 2
  fi

  print_summary
  if decide_exit; then
    echo "결과: 통과"
    exit 0
  fi
  echo "결과: 차단"
  exit 1
}

main
