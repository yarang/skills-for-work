# shared 사용 설명서

## claude-zai

Claude Code CLI를 Z.ai(GLM) 백엔드로 실행하는 래퍼입니다. 구현 위임과 외부 검토(`shared:review-packet`의 Z.ai provider)에 쓰입니다. 스크립트는 저장소 밖 `~/.local/bin/claude-zai`에 있고, 이 저장소에는 포함되어 있지 않습니다.

> 일을 맡기는 절차(지시서 형식, 중첩 위임·timeout 대응, 결과 확인)는 `shared:zai-delegate` 스킬에 있습니다. 이 문서는 래퍼 자체의 사용법입니다.

### 준비

- `claude` CLI가 `~/.local/bin/claude`에 있어야 합니다.
- 키는 `~/.config/server-guardian/llm.env`의 `ZAI_API_KEY=` 줄에서만 읽습니다. 파일 위치는 `LLM_ENV_FILE`로 바꿀 수 있습니다.
- `--stream`을 쓰려면 `jq`가 필요합니다(`brew install jq`).
- 실행하는 동안 `CLAUDE_CODE_OAUTH_TOKEN`·`ANTHROPIC_API_KEY`는 지워서 Anthropic 계정으로 요청이 새지 않게 합니다.

### 기본 사용

`claude`와 같은 인자를 그대로 받습니다. 모델만 GLM으로 바뀝니다.

```bash
claude-zai -p "작업 내용" --permission-mode acceptEdits --allowedTools 'Read Write Edit Glob Grep Bash'
```

### 중간 진행 보기: `--stream`

`-p`의 기본 출력은 끝나야 나옵니다. `--stream`을 붙이면 도구 호출과 메시지를 실시간으로 보여 줍니다.

```bash
claude-zai -p "작업 내용" --stream
```

```
🔧 Bash {"command":"pwd", ...}
현재 작업 디렉터리는 ... 입니다.
── 완료 (18초) ──
```

- 내부적으로 `--output-format stream-json --verbose`를 붙이고 `jq --unbuffered`로 걸러 냅니다.
- `--stream`은 인자 어디에 두어도 됩니다. 나머지 인자는 그대로 `claude`에 넘어갑니다.
- 도구 호출 줄은 120자에서 잘립니다. 전체 이벤트가 필요하면 `--stream` 없이 `--output-format stream-json --verbose`를 직접 붙여 파일로 받습니다.
- `claude`가 실패하면 그 종료 코드를 그대로 돌려줍니다.

### 입력 토큰 줄이기: `--lean`

`claude-zai`도 Claude Code라서, 지시가 한 줄이어도 `CLAUDE.md`·플러그인·스킬 목록·MCP 도구 정의·훅이 매번 입력으로 함께 들어갑니다. `--lean`은 `--bare`로 실행해 이것들을 읽지 않게 합니다. 도구(Read·Write·Edit·Bash 등)는 그대로 쓸 수 있습니다.

```bash
claude-zai -p "작업 내용" --lean --stream --permission-mode acceptEdits --allowedTools 'Read Write Edit Glob Grep Bash'
```

같은 파일 쓰기 작업(3턴)에서 잰 입력 토큰(새 입력 + 캐시 읽기)입니다.

| 실행 방식 | 입력 토큰 |
|---|---|
| 기본 | 약 6.8만 |
| `--disable-slash-commands --strict-mcp-config --setting-sources project --no-session-persistence --tools "Read,Write,Edit,Glob,Grep,Bash"` | 약 1.5만 |
| `--lean`(`--bare`) | 약 0.2만 |

- `--lean`을 쓰면 `CLAUDE.md`와 스킬이 없으므로, 규칙·맥락은 지시문에 담거나 `--append-system-prompt-file <파일>`로 넘깁니다. 스킬에 의존하는 작업(예: `work-standards:developer`)에는 맞지 않습니다.
- 기본값은 바꾸지 않았습니다. 필요할 때만 붙이는 옵션입니다.
- 사용자 전역 `CLAUDE.md`에는 "코드 작성은 zai에게 맡긴다"가 있어서, `--lean` 없이 실행한 zai가 다시 zai에게 위임하려 할 수 있습니다. 위임 작업에는 `--lean`이 안전합니다.

### 코드 지도 쓰기: `--map`

`--map`은 source-map MCP(`sourcemap mcp`)를 붙이고, "넓게 읽기 전에 지도를 먼저 보라"는 짧은 정책을 시스템 프롬프트에 덧붙입니다. zai가 고칠 위치를 찾느라 파일 읽기·grep을 수십 번 왕복하는 일을 줄입니다. 실행이 끝나면 바뀐 파일만 색인을 갱신합니다(`sourcemap refresh --changed`).

```bash
sourcemap index --root .                       # 저장소마다 처음 한 번
claude-zai -p "작업 내용" --map --stream
```

- 준비물: `~/working/02_tools_mcp/source-map`(`uv sync`로 만든 `.venv`)과 `~/.config/source-map/mcp.json`·`policy.md`. 설정이 없으면 종료 코드 2로 멈춥니다.
- `mcp.json`의 `command`는 그 컴퓨터의 절대경로입니다(studio는 `/Volumes/Data01/...`). `.venv`는 Syncthing 동기화에서 빠지므로 컴퓨터마다 `uv sync`를 합니다.
- 헤드리스(`-p`) 실행에서는 `--allowedTools`에 `mcp__sourcemap`도 넣어야 합니다. 빠지면 지도 호출이 권한 오류로 거부됩니다(2026-12-17 실측).
- `--lean --map`도 됩니다(`--bare`여도 `--mcp-config`로 넘긴 MCP는 읽습니다).
- 과제문을 한국어로만 쓰면 지도 검색(FTS)이 약합니다. 지시문에 함수·타입 이름 같은 영어 식별자를 넣습니다.
- 정책만으로는 zai가 지도 대신 grep을 쓰기도 합니다. 지시문에 "먼저 `context_for_task`로 위치를 찾고 must_read 범위만 읽는다"를 적으면 확실합니다.

### 환경 변수

| 변수 | 기본값 | 뜻 |
|---|---|---|
| `LLM_ENV_FILE` | `~/.config/server-guardian/llm.env` | `ZAI_API_KEY`를 읽는 파일 |
| `ZAI_BASE_URL` | `https://api.z.ai/api/anthropic` | 백엔드 주소 |
| `ZAI_MODEL` | `glm-5.4` | `--model`과 opus·sonnet 별칭에 쓰는 모델 |
| `ZAI_FAST_MODEL` | `glm-5.3-flash` | haiku 별칭에 쓰는 모델(5.4 계열에는 flash가 없음) |
| `SOURCEMAP_CONFIG_DIR` | `~/.config/source-map` | `--map`이 읽는 `mcp.json`·`policy.md` 폴더 |
| `SOURCEMAP_BIN` | `PATH`의 `sourcemap`, 없으면 `~/working/02_tools_mcp/source-map/.venv/bin/sourcemap` | 실행 뒤 색인 갱신에 쓰는 실행 파일. 어디에도 없으면 갱신만 건너뜁니다 |

### 종료 코드와 오류

| 증상 | 원인·조치 |
|---|---|
| 종료 코드 2, `…을 읽을 수 없습니다` | `LLM_ENV_FILE`이 없거나 읽기 권한이 없음 |
| 종료 코드 2, `ZAI_API_KEY 가 없습니다` | env 파일에 `ZAI_API_KEY=` 줄이 없음 |
| 종료 코드 2, `--stream 에는 jq 가 필요합니다` | `jq` 설치 |
| 종료 코드 2, `--map 설정이 없습니다` | `~/.config/source-map/mcp.json`·`policy.md`를 만듦(위 `--map` 절) |
| `401 token expired or incorrect` | 키가 맞아도 Claude 데스크톱 앱 안에서 실행하면 앱이 물려준 `CLAUDE_CODE_*`·`ANTHROPIC_BASE_URL`과 충돌함. 아래처럼 `env -i`로 실행 |
| 첫 줄 `unrecognized_model glm-5.4` | 경고일 뿐 동작에는 영향 없음 |

데스크톱 앱 안에서 실행할 때:

```bash
env -i HOME="$HOME" USER="$USER" PATH="$PATH" TERM=xterm LANG=en_US.UTF-8 \
  CCWATCH_PARENT_SESSION="$CLAUDE_CODE_SESSION_ID" \
  claude-zai -p "작업 내용" --stream
```

`CCWATCH_PARENT_SESSION`은 ccwatch가 이 zai 실행을 맡긴 세션의 하위 실행으로 잇는 데 씁니다(ccwatch M13 4단계). `env -i`가 환경을 비우므로 직접 넘겨야 합니다. `nohup`으로 띄워 부모 프로세스가 사라져도 연결됩니다. Claude Code 밖에서 실행해 `CLAUDE_CODE_SESSION_ID`가 비어 있으면 ccwatch가 무시합니다.

### 다른 컴퓨터에 배포

이 저장소의 `scripts/claude-zai`가 기준본입니다. `scripts/sync_claude_zai.sh`가 다른 컴퓨터(기본 `studio`, `mini01`)의 `~/.local/bin/claude-zai`를 기준본으로 바꾸고, 그 컴퓨터의 `~/.claude/CLAUDE.md`에 `claude-zai` 안내 블록을 넣거나 갱신합니다.

```bash
scripts/sync_claude_zai.sh --dry-run          # 원격을 읽기만 함
scripts/sync_claude_zai.sh studio mini01      # 실제 적용
```

- 바꾸기 전에 원격 파일을 `.bak.<날짜>`로 백업합니다.
- 키 파일(`llm.env`)은 복사하지 않습니다. 원격에 `ZAI_API_KEY=` 줄이 있어야 하고, 없으면 그 컴퓨터는 건너뜁니다.
- `CLAUDE.md`는 `<!-- claude-zai:begin -->`~`end` 블록만 고치고, `zai_key.json`을 가리키는 옛 줄은 지웁니다. 블록 밖의 내용은 그대로 둡니다.
