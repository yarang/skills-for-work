#!/bin/zsh
# sync_claude_zai.sh — claude-zai 스크립트와 ~/.claude/CLAUDE.md의 claude-zai 안내를 다른 컴퓨터에 맞춥니다.
#
# 사용: sync_claude_zai.sh [--dry-run] [호스트...]      (기본 호스트: studio mini01)
#   --dry-run  원격을 읽기만 하고 아무것도 바꾸지 않습니다.
# 하는 일(호스트마다):
#   1. 원격에 ZAI_API_KEY 줄이 있는 llm.env, python3, jq 가 있는지 확인합니다(키 값은 읽지 않고 줄 수만 셉니다).
#   2. ~/.local/bin/claude-zai 를 날짜 붙은 .bak 으로 백업하고 이 저장소의 claude-zai 로 바꿉니다.
#   3. 원격 ~/.claude/CLAUDE.md 에 표시줄 사이의 claude-zai 안내 블록을 넣거나 갱신합니다(블록 밖은 건드리지 않음).
# 키 파일은 복사하지 않습니다. 원격에 이미 있어야 합니다.
set -e
here="${0:A:h}"
src="$here/claude-zai"
dry=0; hosts=()
for a in "$@"; do [[ "$a" == "--dry-run" ]] && dry=1 || hosts+=("$a"); done
(( ${#hosts} )) || hosts=(studio mini01)
[[ -r "$src" ]] || { print -u2 "sync: $src 없음"; exit 2; }

block='<!-- claude-zai:begin -->
## claude-zai
- 코드 작성·구현은 zai 에이전트(`claude-zai`)에게 맡긴다.
- 실행: `claude-zai -p "<지시>" --stream` (키는 ~/.config/server-guardian/llm.env의 ZAI_API_KEY)
- 데스크톱 앱 안에서는 `env -i HOME=... PATH=... claude-zai ...`로 실행한다(아니면 401).
- 상세: skills_for_work/shared/MANUAL.md
<!-- claude-zai:end -->'

# 원격에서 실행: 표시줄 블록을 갱신하고, 옛 zai_key.json 안내 줄은 지웁니다.
py='
import re, sys, pathlib
p = pathlib.Path.home() / ".claude" / "CLAUDE.md"
block = sys.stdin.read().strip()
raw = p.read_bytes() if p.exists() else b""
try:
    s = raw.decode("utf-8")
except UnicodeDecodeError:          # CP949로 저장된 옛 파일은 읽어서 UTF-8로 바로잡는다
    s = raw.decode("cp949")
s = "\n".join(l for l in s.split("\n") if "zai_key.json" not in l)
pat = re.compile(r"<!-- claude-zai:begin -->.*?<!-- claude-zai:end -->", re.S)
s = pat.sub(block, s) if pat.search(s) else s.rstrip("\n") + "\n\n" + block
p.parent.mkdir(exist_ok=True)
p.write_text(s.rstrip("\n") + "\n")
'

rc=0
for h in $hosts; do
  print "== $h"
  if ! ssh -o BatchMode=yes -o ConnectTimeout=8 "$h" '
      n=$(grep -cE "^(export +)?ZAI_API_KEY=" "$HOME/.config/server-guardian/llm.env" 2>/dev/null)
      [ "${n:-0}" -ge 1 ] || { echo "원격에 ZAI_API_KEY 가 없습니다" >&2; exit 1; }
      command -v python3 >/dev/null && command -v jq >/dev/null || { echo "원격에 python3 또는 jq 가 없습니다" >&2; exit 1; }
      mkdir -p "$HOME/.local/bin"'; then
    print -u2 "sync: $h 건너뜀"; rc=1; continue
  fi
  if (( dry )); then
    print "  [dry-run] claude-zai 교체·CLAUDE.md 블록 갱신 예정"; continue
  fi
  ssh "$h" 'f="$HOME/.local/bin/claude-zai"; [ -f "$f" ] && cp "$f" "$f.bak.$(date +%Y%m%d%H%M%S)"; true'
  scp -q "$src" "$h:.local/bin/claude-zai"
  ssh "$h" 'chmod 755 "$HOME/.local/bin/claude-zai"; [ -f "$HOME/.claude/CLAUDE.md" ] && cp "$HOME/.claude/CLAUDE.md" "$HOME/.claude/CLAUDE.md.bak.$(date +%Y%m%d%H%M%S)"; true'
  print -r -- "$block" | ssh "$h" "/usr/bin/python3 -c '$py'"
  print "  완료"
done
exit $rc
