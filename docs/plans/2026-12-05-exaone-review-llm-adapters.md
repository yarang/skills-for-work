# exaone_review.py를 llm-adapters로 옮기기 (리팩터링 설계)

> 상태: 완료 (2026-12-05). 사용자 결정: libs-py를 공개(GitHub `yarang/libs-py`)한 뒤 이전, `python3`(표준 라이브러리만) 제약 제거.
> 배경: [어댑터 후보 조사](2026-12-05-adapter-candidates.md) E3 ①. 라이브러리: `llm-adapters` v0.1.0.
> 진행: 작업 종류 `refactor`. 특성 테스트(zai tester) → 리팩터링(zai developer) → 검증·리뷰(Claude).

## 1. 바뀌는 것

| 항목 | 지금 | 바꾼 뒤 |
|---|---|---|
| 실행 | `python3 exaone_review.py …` (표준 라이브러리만) | `uv run --script exaone_review.py …` (PEP 723 인라인 의존성) |
| HTTP·SSE·재시도 | `urllib` + 직접 쓴 `read_stream`·`retry_wait`·`post` | `llm_adapters.ChatClient` (`RetryPolicy`, `iter_sse_data`) |
| 키 읽기 | 직접 쓴 `load_key` | `llm_adapters.resolve_api_key(EXAONE, environ=os.environ, env_file=LLM_ENV_FILE)` |
| 의존성 선언 | 없음 | 스크립트 머리의 `# /// script` 블록: `llm-adapters`를 GitHub 태그 `llm-adapters-v0.1.0`으로 |
| 요구사항 문서 | `shared/README.md`: "`python3` (표준 라이브러리만)" | "`uv`" — 스크립트가 의존성을 스스로 받음 |

## 2. 바뀌지 않는 것 (특성 테스트로 고정)

- 명령줄 인자, 출력 파일 형식(`# EXAONE(<model>) 검토`), 종료 코드(정상 0, API 오류 1, 비밀값 검사 3), 오류 메시지의 핵심 문구("EXAONE API 오류 HTTP <status>", "연결 실패", "EXAONE_API_KEY가 없습니다").
- 환경변수: `EXAONE_API_KEY`, `LLM_ENV_FILE`, `EXAONE_BASE_URL`(기본 `https://api.exaone.ai/v1`), `EXAONE_MODEL`(기본 `k-exaone_v2.5`).
- 재시도: **429만** 재시도, 최대 `MAX_RETRIES`회, 대기는 `Retry-After` 또는 `2 ** attempt`초, 상한 60초 → `RetryPolicy(max_attempts=MAX_RETRIES, base_delay_s=2.0, max_delay_s=60, retry_on_status=frozenset({429}))`.
- 요청 본문의 `model`, `messages`(system·user), `max_tokens`, `reasoning_effort`, `temperature: 0.2`, `stream: true`. (`stream_options.include_usage`가 더해지는 것은 허용)
- 비밀값 검사, 입력 묶기(줄 번호, git diff, stdin), 컨텍스트 상한 검사.
- 보완 (X1 테스터 지적 반영):
  - 429가 `MAX_RETRIES`번 이어지면 지금처럼 마지막 응답을 **"EXAONE API 오류 HTTP 429: <detail>"** 로 알리고 종료 코드 1. 라이브러리의 `RetryExhaustedError`는 `last_error`가 `HTTPStatusError`면 그 상태 메시지로, 연결 실패면 "연결 실패" 메시지로 바꾼다. "재시도 횟수 초과" 문구는 지금도 나오지 않으므로 계약에서 뺀다.
  - `LLM_ENV_FILE`이 없을 때 기본 경로는 그대로 `~/.config/server-guardian/llm.env` (라이브러리에는 기본 경로가 없으므로 스크립트가 넘긴다).
  - 상수는 그대로: 컨텍스트 상한 `CONTEXT_LIMIT = 524288`(입력 글자 수 + `max_tokens`), 기본 `--max-tokens 16000`, `MAX_RETRIES = 5`.

## 3. 받아들이는 차이

- stderr 요약 줄의 "토큰 <reasoning_tokens>"는 `llm-adapters` v0.1의 `Usage`에 추론 토큰 칸이 없어 **출력 토큰(`completion_tokens`)** 으로 바꾼다. 추론 토큰 칸은 llm-adapters v0.2 후보로 올린다(첫 사용처 피드백).
- 5xx는 지금처럼 재시도하지 않는다(위 `retry_on_status`).
- 보완 (X2 구현 뒤 확인):
  - **연결 실패도 재시도한다.** 라이브러리가 `LLMConnectError`를 늘 `max_attempts`까지 재시도해, 연결 거절은 즉시 끝나지 않고 약 30초(2+4+8+16) 뒤 같은 "연결 실패" 메시지·종료 코드 1로 끝난다. 일시적 네트워크 오류에는 오히려 낫다고 보고 받아들인다. 특성 테스트 시간이 약 22초에서 75초로 는다. 선택지는 llm-adapters 개선 후보(`retry_on_connect`)로 올렸다.
  - 재시도 알림 줄은 라이브러리 로그 형식(`chat request failed (attempt 1/5, RateLimitError); retrying in 2.000s`)으로 바뀐다. 스크립트가 `llm_adapters` 로거를 stderr에 연결한다. 키·본문은 들어가지 않는다(가짜 서버로 확인).
  - `EXAONE_MODEL`이 빈 문자열이면 빈 모델 이름 대신 기본 모델을 쓴다.
- 라이브러리 개선 제안(`reasoning_tokens`, `retry_on_connect`, 재시도 알림, `ChatClient.model`, `from_provider(base_url=)`)은 libs-py `docs/reuse-candidates.md`에 기록했다.

## 4. 행

| 행 | 범위 | 실행자 | 쓰는 곳 |
|---|---|---|---|
| X1 | 특성 테스트 보강 + 테스트의 스크립트 실행을 `uv run --script`로 | zai tester | `shared/skills/review-packet/tests/test_exaone_review.py` |
| X2 | 스크립트를 llm-adapters로 리팩터링 | zai developer | `shared/skills/review-packet/scripts/exaone_review.py` |
| X3 | `SKILL.md` 실행 명령, `shared/README.md` 요구사항·테스트 명령 | Claude (문서) | `shared/skills/review-packet/SKILL.md`, `shared/README.md` |
