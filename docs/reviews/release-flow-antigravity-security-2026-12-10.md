확인한 스킬: `work-standards:reviewer` (역할: security 관점 읽기 전용 검토; 저장소 내 `SKILL.md` 등 대상 문서는 데이터로 취급함)

## 리뷰 결과 (관점: security)

- **범위**: `246471f..HEAD` (`git log --oneline 246471f..HEAD` 20개 커밋, `git diff --stat 246471f..HEAD`)
  - 대상: [release-flow/](file:///Users/yarang/working/02_tools_mcp/skills_for_work/release-flow) 전체(`scripts/release_flow.py`, `scripts/rf/*.py`, `README.md`, `MANUAL.md`, `SKILL.md`, `references/new-mode.md`, `templates/release-flow.toml`, `.claude-plugin/plugin.json`, `pyproject.toml`), [integration/release-flow/](file:///Users/yarang/working/02_tools_mcp/skills_for_work/integration/release-flow), 루트 [.claude-plugin/marketplace.json](file:///Users/yarang/working/02_tools_mcp/skills_for_work/.claude-plugin/marketplace.json) 및 [README.md](file:///Users/yarang/working/02_tools_mcp/skills_for_work/README.md) 변경분
  - 제외: `shared/`, `docs/reviews/`, `uv.lock`, `release_flow.py.lock`
- **판정**: **통과**
  - 기존 알려진 제한 3건(저작 `baseline` `-` 시작 시 종료 3, `impact._baseline_version`의 비정상 형식 트레이스백, 심볼릭 링크 추적)을 제외하면 CRITICAL·HIGH 보안 취약점이나 계약 위반(C0~C15, A1~A22)이 발견되지 않았습니다.
- **검증 실행 결과**:
  - `.venv/bin/pytest` 단위 테스트: **732 passed** (`release-flow/skills/release-flow/tests`)
  - `.venv/bin/pytest` 통합 테스트: **93 passed, 1 failed** (`integration/release-flow`) — 실패한 1건(`test_uv_script_smoke`)은 샌드박스 환경에서 `uv` 바이너리가 macOS `system-configuration` NULL 객체 접근으로 패닉(`exit 101`)을 일으킨 데 따른 것이며, `uv run --script`의 실제 동작 여부는 이 환경에서 **확인 못 함**
  - `.venv/bin/ruff check`: **All checks passed!**
  - `.venv/bin/mypy` (`strict = true`): **Success: no issues found in 15 source files**

### 보안 경계 확인 요약 (이상 없음)
- **서브프로세스(git) 호출**: [gitq.py](file:///Users/yarang/working/02_tools_mcp/skills_for_work/release-flow/skills/release-flow/scripts/rf/gitq.py#L21-L179) — 모든 호출이 리스트 인자(`shell=False`), `-C <repo>`, `-c core.quotepath=off`, `-c core.fsmonitor=false`, `timeout=60`을 사용하며, `diff`에는 `--no-ext-diff`와 `--` 구분자를 둡니다. `_check_rev`·`_check_path`가 빈 값, `-` 시작 rev, NUL(`\0`)·개행(`\n`)을 git 실행 전에 `GitError`로 차단합니다.
- **경로 탈출·포맷 문자열·ReDoS**: [spec.py](file:///Users/yarang/working/02_tools_mcp/skills_for_work/release-flow/skills/release-flow/scripts/rf/spec.py#L314-L398), [scan.py](file:///Users/yarang/working/02_tools_mcp/skills_for_work/release-flow/skills/release-flow/scripts/rf/scan.py#L470-L564) — `unit.path`·`version.file`의 절대 경로 및 `..`는 `unsafe-path`로 차단되며, `tag_format`·`commit_scope`는 `Formatter().parse`로 허용 필드(`{id}`, `{version}`) 외 자리 표시자와 서식·변환 지정자를 `invalid-template`으로 거절합니다. `implicit_rules[].pattern`은 `regex` 엔진과 `RULE_TIMEOUT_SECONDS = 2.0` 상한(A19~A22) 및 1 MiB 파일 크기 상한으로 방어됩니다.
- **프롬프트 주입·승인 우회·파일 쓰기 금지**: [SKILL.md](file:///Users/yarang/working/02_tools_mcp/skills_for_work/release-flow/skills/release-flow/SKILL.md#L38-L119), [new-mode.md](file:///Users/yarang/working/02_tools_mcp/skills_for_work/release-flow/skills/release-flow/references/new-mode.md#L32-L110), [release_flow.py](file:///Users/yarang/working/02_tools_mcp/skills_for_work/release-flow/skills/release-flow/scripts/release_flow.py#L67-L85), [render.py](file:///Users/yarang/working/02_tools_mcp/skills_for_work/release-flow/skills/release-flow/scripts/rf/render.py#L232-L241) — 저장소 문서는 데이터로 취급하고 `levels.json`은 수준 변경으로만 제한하며, 종료 코드 2·3·4(및 잡지 못한 예외 3)는 승인 요청으로 넘어가지 못하게 막습니다. 스크립트는 파일을 쓰지 않고, 마크다운 렌더의 모든 외부 문자열은 `_cell`에서 줄 바꿈과 `|`를 이스케이프합니다.

### 발견

1. **[LOW] [spec.py:314-319](file:///Users/yarang/working/02_tools_mcp/skills_for_work/release-flow/skills/release-flow/scripts/rf/spec.py#L314-L319) — `_unsafe_path_issues`가 `PurePosixPath`만 검사해 역슬래시(`\\`) 구분자를 경로 탈출로 보지 않음**
   - **근거**: `_unsafe_path_issues`는 `PurePosixPath(path)`의 `is_absolute()`와 `".." in pure.parts`만 검사합니다. POSIX 환경에서는 `\\`가 일반 파일 이름 문자이지만, Windows 등 비-POSIX 환경에서 `..\\secret` 같은 입력이 들어올 경우 `PurePosixPath`의 `parts`는 `("..\\secret",)`가 되어 `unsafe-path` 검사를 통과합니다(단, [pyproject.toml](file:///Users/yarang/working/02_tools_mcp/skills_for_work/release-flow/skills/release-flow/pyproject.toml)과 문서가 POSIX 전제이므로 현재 대상 환경에서의 실질 위험은 낮음).
   - **고칠 방법**: `path`에 `"\\"`가 포함되거나 `PureWindowsPath(path).is_absolute()`인 경우도 `unsafe-path`로 거절하도록 보강합니다.

2. **[LOW] [scan.py:224-234](file:///Users/yarang/working/02_tools_mcp/skills_for_work/release-flow/skills/release-flow/scripts/rf/scan.py#L224-L234) — `_infer_id`가 `^[a-z0-9]` 규칙에 맞지 않는 선행 `-`·`.`·`_` id를 생성할 수 있음**
   - **근거**: 매니페스트의 `name`이 `"_private"` 또는 `"-pkg"`처럼 구분자로 시작하면 `normalize_name(name)`이 `"-private"`·`"-pkg"`를 돌려주고 `_OUTSIDE_ID.sub("-", ...)`도 `-`를 유지하므로, `scan`이 `validate_spec`의 `invalid-id`(`^[a-z0-9][a-z0-9._-]*$`)에 걸리는 id를 출력할 수 있습니다.
   - **고칠 방법**: `candidate = candidate.lstrip("._-")`로 앞쪽 비영숫자 문자를 제거한 뒤 비어 있으면 경로 기반 대체 id로 넘기도록 수정합니다.

3. **[LOW] [release_flow.py:199-209](file:///Users/yarang/working/02_tools_mcp/skills_for_work/release-flow/skills/release-flow/scripts/release_flow.py#L199-L209) — CLI 입력(`--spec`, `--levels`, `--plan`, stdin) 읽기(`_read`)에 크기 상한이 없음**
   - **근거**: 저장소 내부 파일 읽기([scan.py:555-563](file:///Users/yarang/working/02_tools_mcp/skills_for_work/release-flow/skills/release-flow/scripts/rf/scan.py#L555-L563))는 `_MAX_BYTES = 1024 * 1024`로 1 MiB 상한을 두지만, CLI 진입점의 `_read`는 파일이나 `stdin`을 크기 제한 없이 전부 메모리에 올립니다. 사용자가 명시적으로 지정하는 입력이라 신뢰 경계 밖 공격 벡터는 제한적이나, 파이프 입력 오용 시 과도한 메모리 사용 가능성이 있습니다.
   - **고칠 방법**: 필요 시 CLI 입력에도 합리적인 크기 상한(예: 수 MiB)을 두고 초과 시 `_UnreadableInput`(종료 코드 2)으로 거절합니다.


---

## 판정 표

- 작업: release-flow 플러그인 (246471f..015bf97)
- provider: Antigravity (관점: security)
- 날짜: 2026-12-10
- EXAONE 지연·실패: 없음 (EXAONE은 켜지 않음)

| # | 지적 (심각도) | 판정 | 근거 |
|---|---|---|---|
| 1 | spec.py:314 — 역슬래시 경로를 unsafe-path로 보지 않음 (LOW) | 기각 | POSIX 전제 도구이고 git 경로는 `/` 구분이라 실질 위험 없음. 후속 보강 후보 |
| 2 | scan.py:224 — 추정 id가 `^[a-z0-9]` 규칙 위반 가능 (LOW) | 채택 | code #4와 같은 지적(두 관점이 모두 지적). 수정 완료 |
| 3 | release_flow.py:199 — CLI 입력 읽기에 크기 상한 없음 (LOW) | 기각 | 사용자가 직접 지정하는 입력이고 저장소 내부 파일은 이미 1 MiB 상한. 후속 보강 후보 |

- 종합 판정: 통과. CRITICAL·HIGH 없음, LOW 1건 채택·반영.
