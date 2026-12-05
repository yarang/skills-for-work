# 외부 어댑터 라이브러리 후보 조사

> 상태: 조사 (2026-12-05). 코드는 바꾸지 않았습니다.
> 앞선 논의: [언어별 OOP·재사용 제안](2026-12-05-language-oop-reuse.md). 어댑터의 **클라이언트 층은 라이브러리로 만들고, 포트(앱이 필요로 하는 인터페이스)는 앱에 둡니다.**
> 조사 범위: `~/working`의 자체 프로젝트 14개입니다(`03_llm_knowledge/references`의 외부 코드, `_trash`, `temp`는 뺐습니다). 방법은 매니페스트 의존성, 엔드포인트·환경변수 이름, 호출 패턴을 grep으로 찾은 것입니다. 줄 수와 횟수는 grep 결과이고, 동작을 한 줄씩 읽어 확인하지는 않았습니다.

## 1. 결론 먼저

- **1순위는 Python의 OpenAI 호환 LLM 호출 클라이언트입니다.** 같은 기능을 **6곳에서 따로** 구현했습니다. HTTP 라이브러리도 `urllib`·`httpx`·`requests`로 제각각이고, 재시도와 스트리밍도 각자 만들었습니다.
- **임베딩 클라이언트**와 **CLI 에이전트 실행기**(`claude -p`·opencode를 깨끗한 환경으로 실행)가 그 뒤를 잇습니다. 실행기는 zai 연결 작업에도 필요합니다.
- **허브 연결은 전역 라이브러리 대상이 아닙니다.** ccwatch 허브, server-guardian 허브, pam은 서로 프로토콜이 다릅니다. 허브마다 계약(OpenAPI)을 정하고, **그 허브 저장소가 클라이언트를 함께 제공**하는 방식이 맞습니다.
- 언어 분포가 기울어 있습니다. LLM 연결은 거의 Python이고, 허브 연결은 Rust입니다. 그래서 **첫 전역 라이브러리는 Python 패키지 하나**로 시작하는 것이 효율적입니다.

## 2. 후보 목록

| # | 후보 | 지금 구현한 곳 (줄 수) | 언어 | 사용처 | 판정 |
|---|---|---|---|---|---|
| A1 | **OpenAI 호환 chat 클라이언트** (Z.ai·EXAONE·DGX/vLLM·Spark·OpenAI·Ollama) | `server-guardian/cli/llm-agent/llm_runner.py` (1647, urllib·requests) · `llm-tier-eval/llm_tier_eval/client.py` (274, httpx) · `llm-bench/qwen3-coder/harness/llm.py` (230, urllib) · `openwebui/guardian/llm-router/router.py` (1935, httpx, Anthropic Messages 포함) · `skills_for_work/shared/.../exaone_review.py` (221, urllib) · `tools/example/agent/llm.py` (170, Ollama `/api/chat`) | Python | 6 | **최우선** |
| A2 | **임베딩 클라이언트** (Ollama `/api/embeddings`, OpenAI `/v1/embeddings`) | `01_platforms/wiki-mcp/.../indexer.py` (417) · `openwebui/wiki-mcp/.../indexer.py` (529, 갈라진 사본) · `workflow_manager`(`OLLAMA_URL`·`EMBEDDING_API_KEY` 설정) | Python | 2~3 | **A1과 한 패키지로** |
| A3 | **CLI 에이전트 실행기** (`claude -p`·opencode 서브프로세스, 환경 격리, 자격 증명 정책) | `server-guardian/cli/llm-agent/llm_runner.py`(subprocess 26곳) + `env_policy.py` (71) · `exaone_review.py` · `llm-bench` harness · 계획 중인 `run_zai.sh` | Python (+셸) | 3~4 | **후보.** 부모 세션 인증 누출 문제를 한 곳에서 막습니다 |
| A4 | **TypeSafe(jev) API 클라이언트** | `jev-mcp/src/jev_mcp/client.py` (152) · `server-guardian/cli/llm-agent/jev_verdict.py` (248)·`jev_gate.py` (224) | Python | 2 | **후보.** jev-mcp의 클라이언트를 패키지로 떼어 server-guardian이 참조 |
| A5 | **허브·에이전트 연결** | `ccwatch-agent/src/client.rs` (251, reqwest) · `server-guardian/cli/llm-agent/agent_client.py` (166, urllib) + `apps/web-desktop/src/api.ts` (1202) · `pam-cli` (`PAM_TOKEN`) | Rust·Python·TS | 허브마다 1~2 | **전역 라이브러리 아님.** 허브별 계약 + 허브 저장소가 클라이언트 제공 |
| A6 | **wiki-mcp 수집 API 클라이언트** | `workflow_manager/src-tauri/src/netx.rs` (154) 외 | Rust | 1 | **보류.** 사용처 1 |
| A7 | **지리 데이터** (VWorld, Overpass 미러 장애 전환, Nominatim, OSM, Copernicus DEM) | `drivetest-usd-mcp` | Python | 1 | **보류.** 사용처 1, 도메인 성격이 강함 |

## 3. A1·A2·A3를 묶은 첫 패키지 (안)

가칭 `llm-adapters` (uv 패키지)를 제안합니다.

| 모듈 | 내용 | 지금 흩어진 것 |
|---|---|---|
| `transport` | `httpx` 하나로 통일. 타임아웃, 재시도·백오프(429·5xx), SSE 스트림 파싱, 에러를 타입으로 변환 | 6곳의 재시도·스트림 코드 |
| `chat.openai_compat` | `/v1/chat/completions` 동기·스트림, 도구 호출, 사용량 집계 | A1 |
| `chat.anthropic` | `/v1/messages` (Z.ai Anthropic 호환 포함) | `llm-router` |
| `chat.ollama` | `/api/chat` | `tools/example` |
| `embeddings` | Ollama·OpenAI 호환 | A2 |
| `providers` | 프리셋: base URL과 **키를 담을 환경변수 이름**만 둡니다. 키 값은 호출자가 주입합니다 | 프로젝트마다 다른 `ZAI_API_KEY`·`EXAONE_BASE_URL`·`DGX_API_KEY` 처리 |
| `runner` | CLI 에이전트를 깨끗한 환경(`env -i` 상당)으로 실행. 허용한 env만 전달, 출력 JSON 파싱, 실제로 쓰인 모델 확인 | A3, `env_policy.py`, zai 실행기 |
| `testing` | 가짜 provider(녹화된 응답, 메모리 안 서버) | 프로젝트마다 따로 쓴 목(mock) |

**포트는 앱에 남깁니다.** 예를 들어 server-guardian의 "판정 요청"이나 llm-tier-eval의 "채점 요청"은 각 앱이 인터페이스를 정합니다. 앱 어댑터가 `llm-adapters`를 감싸 구현합니다.

## 4. 함께 발견한 것 (어댑터 밖)

- **앱 전체가 갈라진 사본**이 있습니다. `01_platforms/wiki-mcp`와 `04_ax_consulting/AX_36div/openwebui/wiki-mcp`가 서로 다르게 고쳐지고 있습니다. hwpx 모듈은 04에만, `cli.py`는 01에만 있습니다. 라이브러리로 해결할 문제가 아니라 **어느 쪽을 원본으로 둘지** 정해야 하는 문제입니다.
- `exaone_review.py`도 `claude-agents`와 `skills_for_work/shared` 두 곳에 있고, 내용이 다릅니다. A1 패키지가 생기면 두 곳 모두 그 패키지를 쓰게 할 수 있습니다.
- Go 프로젝트는 없습니다. 앞선 제안의 D1(Go 특례)은 지금은 적용할 곳이 없습니다.

## 5. 결정이 필요한 것

| # | 질문 | 제안 |
|---|---|---|
| E1 | 첫 패키지 범위 | **결정(2026-12-05): A1+A2+A3를 `llm-adapters` 하나로 묶음.** A4는 그다음 |
| E2 | 저장소·배포 | **결정(2026-12-05): `libs-py` 모노레포(uv workspace, `packages/<이름>/`)에 두고 git 태그(`<패키지>-v<semver>`)로 참조.** git 서버는 Gitea이고 패키지 API가 응답(인증 필요)하므로, 버전 범위 지정이 필요해지거나 SSH 키를 둘 수 없는 서버에 배포할 때 Gitea PyPI 레지스트리로 옮긴다 |
| E3 | 이전 순서 | **결정(2026-12-05):** ① `exaone_review.py`(두 사본) → ② `llm-bench` harness → ③ `llm-tier-eval` → ④ `wiki-mcp` indexer(E5 뒤) → ⑤ `server-guardian` `llm_runner`·`llm-router`. 첫 구현은 파이프라인 연결을 기다리지 않고 **zai 직접 실행**(`env -i` + `claude -p --agent work-standards:<역할>`)으로 하고, 설계·검증·리뷰는 Claude가 맡는다. `runner` 모듈이 완성되면 그것으로 `run_zai.sh`를 다시 만든다 |
| E4 | 허브 클라이언트 | 전역 라이브러리로 만들지 않고, 허브별 OpenAPI 계약과 허브 저장소의 클라이언트로 |
| E5 | wiki-mcp 사본 | 원본을 정하는 일을 별도 작업으로 |
