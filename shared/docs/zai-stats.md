# zai-stats — 위임 실행의 도구 호출·컨텍스트 통계와 성능 보고서

- 날짜: 2026-12-17
- 상태: 명세 (1단계 구현 전)
- 위치: `shared/scripts/zai-stats` (Python 3 표준 라이브러리만, 3.11 이상). 진입점은 얇고 구현은 `shared/scripts/zai_stats/` 패키지에 있다(모듈당 800줄 이하).
- 구조도: [diagrams/zai-stats-flow.mmd](diagrams/zai-stats-flow.mmd) · [SVG](diagrams/zai-stats-flow.svg)

| 파일 | 내용 |
|---|---|
| `shared/scripts/zai-stats` | 진입점. `zai_stats.main` 을 부른다 |
| `shared/scripts/zai_stats/__init__.py` | 공개 이름(`__all__`) |
| `shared/scripts/zai_stats/_cli.py` | 옵션 표·하위 명령·`main` |
| `shared/scripts/zai_stats/_classify.py` | 분류표, 대화 기록 읽기(`parse_session`) |
| `shared/scripts/zai_stats/_collect.py` | 실행 통계, `runs.jsonl` 읽기·쓰기, `collect` |
| `shared/scripts/zai_stats/_time.py` | 시간 분류(`time`) |
| `shared/scripts/zai_stats/_report.py` | 보고서 표·개선 신호 |
| `shared/scripts/zai_stats/_svg.py` | 차트 SVG |
| `shared/scripts/zai_stats/_show.py` | `show` |
| `shared/scripts/zai_stats/_format.py` | 값 계산·보이는 꼴 |

## 1. 왜

`claude-zai`에게 맡긴 실행이 왜 느린지, 지시서 규칙(`--map`, Skill `source-map`, 코드 원칙)이 효과가 있었는지를 지금은 `--stream` 로그를 grep으로 세어 짐작합니다. 세는 방법이 매번 달라 숫자가 어긋났습니다(2026-12-17: Read를 빼고 세어 합계가 맞지 않음). 실행마다 같은 기준으로 통계를 남기고, 여러 실행을 비교하는 보고서를 만듭니다.

## 2. 입력

- **대화 기록(주 입력):** `~/.claude/projects/<cwd 인코딩>/<sessionId>.jsonl`. zai 실행도 여기에 남습니다(`entrypoint = "sdk-cli"`, assistant 메시지의 `model`이 `glm-*`).
  - `assistant` 레코드: `timestamp`, `message.model`, `message.usage`(`input_tokens`, `output_tokens`, `cache_creation_input_tokens`, `cache_read_input_tokens`), `message.content[]`의 `tool_use`(`name`, `input`).
  - `user` 레코드: `message.content[]`의 `tool_result`(`tool_use_id`, `content` — 문자열 또는 블록 목록, `is_error`).
  - `queue-operation`(`operation = "enqueue"`)의 `content`: 지시서 원문. 첫 `# ` 줄을 실행 제목으로 씁니다.
- **실행 로그(보조, 선택):** `--stream` 로그 파일. 끝의 `EXIT <code>`와 `── 완료 (N초) ──`만 읽습니다. 경로를 주면 붙이고, 없으면 비웁니다.
- 모르는 레코드 종류·필드는 건너뜁니다. 한 줄이 깨져도 그 줄만 건너뛰고 경고 수를 셉니다.

## 3. 실행 하나의 통계 (`runs.jsonl` 한 줄)

```json
{
  "schema": 1,
  "session_id": "caf76717-…", "title": "M15 1단계 지시서 — …",
  "cwd": "/Users/…/ccwatch", "model": "glm-5.4", "cli_version": "2.1.347",
  "started_at": "…Z", "ended_at": "…Z", "duration_s": 4826, "exit_code": 0,
  "turns": 179,
  "tools": {
    "total": 129,
    "by_kind": {"read": 51, "edit": 29, "search": 22, "build_test": 9, "shell_other": 4,
                "map": 10, "skill": 3, "tool_search": 1, "other": 0},
    "map_by_tool": {"get_symbol": 6, "find_references": 2, "search_code": 1, "context_for_task": 1},
    "skills": ["source-map", "work-standards:code-principles", "work-standards:rust-standards"],
    "errors": 3
  },
  "milestones_s": {"first_skill": 4, "first_map": 20, "first_edit": 1010, "first_test": 2400},
  "context": {
    "result_chars_by_kind": {"read": 812345, "search": 120000, "build_test": 90000, "map": 40000, "…": 0},
    "read": {"calls": 51, "ranged": 40, "whole_file": 11, "chars": 812345, "top_files": [["src/store.rs", 9, 300000]]},
    "largest_results": [["Read", "src/store.rs", 120000]],
    "peak_context_tokens": 152000
  },
  "tokens": {"input": 0, "output": 0, "cache_creation": 0, "cache_read": 0},
  "time": {
    "tool_exec_s_by_kind": {"build_test": 1753, "edit": 92, "search": 8, "map": 6, "read": 3, "shell_other": 0},
    "model_s": 2945,
    "dev_s": 3037, "test_s": 1753, "test_share": 0.36,
    "phases_s": {"explore": 1319, "develop": 3297, "finish": 204}
  },
  "ratios": {"map_share_of_locate": 0.31, "ranged_read_share": 0.78, "edit_share": 0.22},
  "warnings": 0
}
```

### 분류 규칙 (`by_kind`)

| kind | 조건 |
|---|---|
| `read` | `Read`, `NotebookRead` |
| `edit` | `Edit`, `MultiEdit`, `Write`, `NotebookEdit` |
| `search` | `Grep`, `Glob`, 그리고 `Bash` 중 명령에 `grep`·`rg`·`find`·`ag`·`sed -n`·`awk`(파일 읽기용)·`head`·`tail`·`cat`이 들어간 것 |
| `build_test` | `Bash` 중 `cargo`·`npm`·`node`·`pytest`·`uv run`·`go test`·`make`·`tsc`·하네스 실행이 들어간 것 (search보다 먼저 판정) |
| `shell_other` | 나머지 `Bash` |
| `map` | 이름이 `mcp__sourcemap__`로 시작 |
| `skill` | `Skill` (`input.skill`을 `skills`에 모음) |
| `tool_search` | `ToolSearch` |
| `other` | 그 밖 |

- 분류 표는 스크립트 맨 위 상수 한 곳에 둡니다(바꾸기 쉽게).
- `locate` = `map + search`. `map_share_of_locate = map / locate`(0으로 나누면 `null`).
- `ranged` 읽기 = `input`에 `offset` 또는 `limit`이 있는 Read. `whole_file`은 없는 것.
- `result_chars_by_kind`: 그 kind의 `tool_result` 글자 수 합. 컨텍스트를 무엇이 채웠는지 보는 값입니다.
- `peak_context_tokens`: assistant 응답마다 `input + cache_read + cache_creation`의 최댓값.
- `milestones_s`: 첫 assistant 레코드부터 그 kind의 첫 호출까지 초.

### 시간 분류 (`time`)

- **도구 실행 시간:** `tool_use`가 든 assistant 레코드의 `timestamp`부터, 같은 `tool_use_id`의 `tool_result`가 든 user 레코드의 `timestamp`까지. kind별로 더해 `tool_exec_s_by_kind`. 결과가 없는(끊긴) 호출은 더하지 않고 `warnings`에 셉니다. 한 assistant 레코드에 도구가 여럿이면(병렬 호출) 각 결과까지를 따로 재되, kind 합계가 벽시계 시간을 넘을 수 있음을 보고서 각주에 적습니다.
- **모델 시간 `model_s`:** 도구 결과(또는 첫 user 레코드)를 받은 시각부터 다음 assistant 레코드 시각까지의 합. 모델이 생각하고 답·코드를 쓰는 시간입니다.
- **개발 대 시험:** `test_s = tool_exec_s_by_kind.build_test`, `dev_s = model_s + edit + read + search + map + shell_other + skill`(도구 실행), `test_share = test_s / (dev_s + test_s)`.
- **실행의 끝:** user 레코드와 모델 접두사가 맞는 assistant 레코드 가운데 가장 늦은 시각입니다(`ended_at`, 로그가 없을 때의 `duration_s`, 진행 중 판정이 씁니다). 모델 접두사가 다른 assistant 레코드는 응답·호출·토큰·끝 시각 어디에도 세지 않습니다. CLI가 API 오류·중단 뒤에 스스로 쓰는 알림 레코드(`model`이 `<synthetic>`)가 그것이라, 재시도 때문에 몇 시간 뒤에 쓰여도 실행 시간에 들어가지 않습니다.
- **단계 `phases_s`:** `explore` = 시작 → 첫 `edit`, `develop` = 첫 `edit` → 마지막 `edit`, `finish` = 마지막 `edit` → 끝. 편집이 없으면 모두 `explore`.
  - 시작은 첫 assistant 응답(`started_at`), 끝은 그 실행의 마지막 기록입니다. 진행 중 실행도 그 실행의 마지막 기록까지만 잽니다.
  - 단계 셋의 합은 어느 실행에서나 `duration_s`를 넘지 않습니다. 로그의 실행 시간이 기록보다 짧으면 단계는 시작 + `duration_s`에서 끊깁니다.
- 2026-12-17 시험 계산(손 스크립트): M14 2단계 80분 = 빌드·시험 29분 + 모델 49분 + 편집 1.5분, M15 1단계 45분(진행 중) = 시험 24분 + 모델 20분. 판별 시험 때 전체 시험을 되풀이해 돌린 것이 시험 시간의 주원인으로 보입니다.

## 4. 명령

```
zai-stats collect [--since 7d] [--project <cwd>] [--log <stream.log>]… [--db ~/.local/share/zai-stats/runs.jsonl]
zai-stats show <session-id|접두사> [--json]
zai-stats report [--since 30d] [--project <cwd>] [--out report.md] [--svg chart.svg] [--baseline <날짜|session>]
```

- `collect`: 대화 기록을 훑어 zai 실행(모델 `glm-*` 또는 `--model-prefix`로 준 접두사)을 찾아 `runs.jsonl`에 넣습니다. 같은 `session_id`는 덮어씁니다(멱등). 아직 끝나지 않은 실행(마지막 레코드가 5분 안)은 `"in_progress": true`로 넣고 다음 collect가 갱신합니다.
- `show`: 실행 하나를 사람이 읽는 표로(또는 `--json`).
- `report`: 기간 안 실행을 비교하는 Markdown 보고서.
  - 표 1 실행별: 제목, 시간, 첫 편집까지, 도구 합계와 kind별, 지도 비율, 범위 읽기 비율, 최대 컨텍스트, 토큰.
  - 표 1-2 시간: 실행별 개발(모델·편집·읽기 등)·시험 시간과 `test_share`, 단계별(탐색·개발·마무리) 시간.
  - 표 2 묶음 비교: `--baseline` 앞/뒤(또는 Skill `source-map`을 부른 실행/안 부른 실행) 중앙값.
  - 표 3 컨텍스트를 가장 많이 채운 파일 상위 10.
  - "개선 신호" 절: 아래 규칙에 걸린 실행과 이유를 적습니다(판정만, 추측 문장 없음).
    - 첫 편집까지 20분 초과
    - `map_share_of_locate < 0.3`
    - `whole_file` 읽기가 있고 그 파일이 2,000줄 이상(줄 수를 알 수 있을 때)
    - 같은 파일을 5번 넘게 읽음
    - `skill`에 `source-map`이 없음
    - `test_share > 0.4`(시험 실행이 시간의 40% 초과)
    - `explore`가 전체의 30% 초과
  - `--svg`: 실행별 막대(kind별 누적, 도구 호출 수), 실행별 시간 막대(개발·시험 누적, 분), 첫 편집까지 시간을 그린 그림 세 개를 한 파일에 위아래로. 이중 축 금지.
- 종료 코드: 성공 0, 입력 없음 0(빈 보고서), 사용법 오류 2.

## 5. 범위 밖

- 대화 기록 외 원격 수집, 다른 기기의 기록 합치기(다음 단계: 기기별 `runs.jsonl`을 모아 report에 여러 개를 넘기는 방식).
- ccwatch hub에 올리기.
- 비용 환산.

## 6. 단계

| 단계 | 내용 | 받아들일 조건 |
|---|---|---|
| 1 | `collect`·`show`, 분류·컨텍스트·토큰 계산, 시험 | 가짜 jsonl 고정 자료로 kind별 수·마일스톤·범위 읽기·peak 계산 시험 통과. 판별 시험: `sed -n`을 search가 아닌 shell_other로 바꾼 사본이면 실패 |
| 2 | `report` Markdown·SVG | 고정 자료 2묶음으로 비교표·개선 신호 시험 |
| 2b | `time` 계산(도구 실행·모델·개발 대 시험·단계)과 보고서 표 1-2·시간 그림·시간 신호 | 고정 자료로 kind별 실행 시간·`model_s`·`phases_s`를 손 계산과 비교. 병렬 호출·끊긴 호출 시험. 판별 시험: 모델 시간을 도구 결과가 아닌 이전 assistant 시각부터 재게 바꾼 사본은 실패 |
| 3 | 실제 기록으로 첫 보고서(2026-12-16~17 zai 실행 전부), zai-delegate SKILL.md에 "실행 뒤 `zai-stats collect`" 절차 추가 | 보고서가 저장소 `shared/docs/reports/`에 커밋 |

### 2b단계에서 더한 것 (2026-12-17)

- `time.api_stall_s`·`time.api_stalls`: 도구 결과를 받은 뒤 다음 응답까지 600초를 넘는 간격. `model_s`·`dev_s`에 넣지 않는다. 보고서 표 1-2 "API 정체" 열과 개선 신호.
- `tools.sidechain`·`time.sidechain`: `isSidechain` 레코드(하위 에이전트)는 본줄 합계에 섞지 않고 따로 센다. 토큰·턴·최대 컨텍스트는 종전대로 포함.
- 제목 대체: enqueue 제목이 없으면 첫 사용자 메시지 첫 줄(`# ` 제거, 60자).
- 표 1은 9열(제목·시작·실행 시간·첫 편집까지·도구 합계·지도 비율·범위 읽기 비율·최대 컨텍스트·개발/시험). kind별 수와 토큰은 표 2·`show`·JSON.
- 분류 상수(kind 키워드 등)는 `shared/scripts/zai_stats/_classify.py` 맨 위에 있다.
- 2026-12-17 수정: 편집이 없는 실행(실패·중단)의 "탐색"이 실행 시간을 넘게 잡히던 것(첫 M17 실행 06ed110c: 탐색 3h 43m). CLI가 API 재시도를 포기하며 3시간 반 뒤에 쓴 알림 레코드(`<synthetic>`)가 끝 시각에 들어가 있었습니다. 끝 시각에서 빼고(§3 실행의 끝), 단계 셋의 합이 `duration_s`를 넘지 않게 했습니다. 같은 실행이 실행 11m·탐색 11m로 나옵니다.
