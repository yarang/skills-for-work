확인한 스킬: `work-standards:python-standards`, `work-standards:backend-principles`, `work-standards:code-principles`, `work-standards:repo-docs` (설계서 기준 적용; 읽기 전용 검토)

## 리뷰 결과 (관점: code)

- **범위**: `246471f..HEAD` (`015bf97`) — [release-flow/](file:///Users/yarang/working/02_tools_mcp/skills_for_work/release-flow) (코드·문서·메타), [integration/release-flow/](file:///Users/yarang/working/02_tools_mcp/skills_for_work/integration/release-flow), 루트 [.claude-plugin/marketplace.json](file:///Users/yarang/working/02_tools_mcp/skills_for_work/.claude-plugin/marketplace.json)·[README.md](file:///Users/yarang/working/02_tools_mcp/skills_for_work/README.md) 변경분 (`shared/`, `docs/reviews/`, `uv.lock`, `release_flow.py.lock` 제외)
- **검증 실행 결과**:
  - `.venv/bin/ruff check .`: 통과
  - `.venv/bin/mypy scripts tests`: 29개 소스 파일 통과
  - `.venv/bin/pytest release-flow/skills/release-flow/tests -q`: 732건 통과
  - `.venv/bin/pytest integration/release-flow -q`: 93건 통과, [test_uv_script_smoke](file:///Users/yarang/working/02_tools_mcp/skills_for_work/integration/release-flow/test_integration_modes.py#L251-L264) 1건 실패 (`uv`가 샌드박스 내에서 macOS `system-configuration`/`SCDynamicStore` 접근 시 패닉, 종료 코드 101). 샌드박스 밖에서의 `uv run --script` 실구동은 이 세션에서 **확인 못 함**.
  - 함수 길이(50줄 이하) 및 파일 길이(800줄 이하): 대상 코드 파일 모두 기준 충족 확인 (`plan.py` 727줄·최대 함수 31줄, `scan.py` 571줄·최대 함수 30줄, `release_flow.py` 304줄·최대 함수 39줄).
- **판정**: **경고**

### 발견

1. **[HIGH] [rf/plan.py:313](file:///Users/yarang/working/02_tools_mcp/skills_for_work/release-flow/skills/release-flow/scripts/rf/plan.py#L313) · [rf/checks.py:264](file:///Users/yarang/working/02_tools_mcp/skills_for_work/release-flow/skills/release-flow/scripts/rf/checks.py#L264) — `baseline_version`과 `current`를 정규화 없이 문자열로만 비교해 동등한 비정규 버전(`v0.2.2` vs `0.2.2`)을 오판함**
   - **근거**:
     - [rf/scan.py:303-306](file:///Users/yarang/working/02_tools_mcp/skills_for_work/release-flow/skills/release-flow/scripts/rf/scan.py#L303-L306)의 `_scan_current`는 `check_version_format(value)`만 호출하고 원문 `value`를 반환하며, [rf/impact.py:203](file:///Users/yarang/working/02_tools_mcp/skills_for_work/release-flow/skills/release-flow/scripts/rf/impact.py#L203)의 `_baseline_version`도 `read_value` 원문을 그대로 반환합니다.
     - [rf/plan.py:313](file:///Users/yarang/working/02_tools_mcp/skills_for_work/release-flow/skills/release-flow/scripts/rf/plan.py#L313)에서 `baseline_version != current`로 단순 문자열 비교를 하므로, 예컨대 baseline 매니페스트가 `"v0.2.2"`(또는 `"1.0.0-rc.1"`)이고 현재가 `"0.2.2"`(또는 `"1.0.0rc1"`)이면 실제로는 버전이 같은데도 `_bumped`로 분기합니다. `_bumped`는 `level_between`에서 `None`을 받아 `already_bumped=True`, `value=None`, `why="버전이 내려가거나 같음"`인 행을 만들고, 이후 `levels.json`에 이 단위를 넣어도 `_reject_levels`가 `LevelsError`(종료 2)로 거절합니다.
     - 같은 이유로 [rf/checks.py:264](file:///Users/yarang/working/02_tools_mcp/skills_for_work/release-flow/skills/release-flow/scripts/rf/checks.py#L264)의 `_stale_version`도 `change.baseline_version != current`로 비교해 `changed-same-version` 경고를 놓치고 통과시킵니다.
     - 테스트 경계: `test_plan.py`·`test_checks.py`에 표기는 다르지만 PEP 440 상 동등한 버전 쌍에 대한 테스트가 없습니다.
   - **고칠 방법**: `baseline_version`과 `current` 비교 시 `canonical(...)` 결과를 비교합니다(단, `baseline_version`이 PEP 440이 아닌 경우의 `VersionFormatError` 방어는 알려진 제한 A18과 함께 고려).

2. **[HIGH] [rf/spec.py:152-153](file:///Users/yarang/working/02_tools_mcp/skills_for_work/release-flow/skills/release-flow/scripts/rf/spec.py#L152-L153) · [rf/spec.py:232-242](file:///Users/yarang/working/02_tools_mcp/skills_for_work/release-flow/skills/release-flow/scripts/rf/spec.py#L232-L242) — `externals[].id`의 `invalid-id`·`duplicate-id` 검증 누락 및 `unit.id`와의 충돌**
   - **근거**:
     - 설계서 C5는 `invalid-id`(정규식 `^[a-z0-9][a-z0-9._-]*$` 불일치)와 `duplicate-id`(같은 id 둘 이상)를 정의합니다.
     - [rf/spec.py:153](file:///Users/yarang/working/02_tools_mcp/skills_for_work/release-flow/skills/release-flow/scripts/rf/spec.py#L153)은 `repeated_ids = _repeated(unit.id for unit in spec.units)`로 `units`만 모으고, `_identity_issues`도 `spec.units`만 검사합니다. 따라서 `[[externals]]`에 잘못된 형식의 `id`나 중복 `id`가 와도 `validate_spec`이 통과시킵니다.
     - 특히 `unit.id`와 `external.id`가 같으면 [rf/checks.py:60-72, 164-170](file:///Users/yarang/working/02_tools_mcp/skills_for_work/release-flow/skills/release-flow/scripts/rf/checks.py#L60-L72)에서 `external_refs.get(dependency.unit)`가 `None`이 아니므로 내부 단위의 버전 대신 `external_ref`의 버전으로 덮어써 잘못된 `consumer-range` 판정을 냅니다.
     - 테스트 경계: `test_spec.py`에 `externals[].id`의 형식 오류·중복·`units[].id`와 충돌하는 경우의 테스트가 없습니다.
   - **고칠 방법**: `validate_spec`에서 `spec.externals`의 `id`도 `_ID.fullmatch`로 검사하고, `repeated_ids`를 `{unit.id ...} + {ext.id ...}` 전체에서 계산해 `externals[i].id`에도 `invalid-id`·`duplicate-id` 이슈를 냅니다.

3. **[MEDIUM] [rf/checks.py:161-170](file:///Users/yarang/working/02_tools_mcp/skills_for_work/release-flow/skills/release-flow/scripts/rf/checks.py#L161-L170) · [rf/plan.py:235-238](file:///Users/yarang/working/02_tools_mcp/skills_for_work/release-flow/skills/release-flow/scripts/rf/plan.py#L235-L238) — `provider-level-pending`과 `external-version-unknown`의 `OpenQuestion` 미생성 (설계서 C3·C11 불일치)**
   - **근거**:
     - 설계서 [2026-12-09-release-flow-plugin.md](file:///Users/yarang/working/02_tools_mcp/skills_for_work/docs/designs/2026-12-09-release-flow-plugin.md#L155-L160) C3은 `provider-level-pending`과 `external-version-unknown`을 `QuestionCode`로 정의하고, C11 표(429줄)는 `externals.ref`에서 버전을 못 뽑으면 "`warn`과 `external-version-unknown`"을 낸다고 명시합니다.
     - 실제 코드는 `CheckResult`의 `detail`에만 문구를 넣고 `open_questions`에는 넣지 않습니다. [MANUAL.md:249](file:///Users/yarang/working/02_tools_mcp/skills_for_work/release-flow/MANUAL.md#L249)에는 이를 사후 설명했으나 설계서 본문·개정 목록(A11~A22)에는 반영되지 않았습니다.
   - **고칠 방법**: 설계서 계약대로 `plan.py`에서 두 경우 `OpenQuestion`을 함께 생성해 `open_questions`에 싣거나, `CheckResult`만 남기기로 확정했다면 설계서 C3·C11을 개정해 정본과 맞춥니다.

4. **[MEDIUM] [rf/scan.py:224-235](file:///Users/yarang/working/02_tools_mcp/skills_for_work/release-flow/skills/release-flow/scripts/rf/scan.py#L224-L235) — `infer_spec`의 `_infer_id`가 `validate_spec`을 통과하지 못하는 id를 생성할 수 있음**
   - **근거**:
     - `_infer_id`는 정본 패키지 이름에 `_OUTSIDE_ID.sub("-", normalize_name(name))`를 적용하지만, 패키지 이름이 `"_pkg"`처럼 구분자로 시작하면 결과가 `"-pkg"`가 되어 `^[a-z0-9][a-z0-9._-]*$`(`invalid-id`)에 걸립니다.
     - 또한 이름이 겹쳐 fallback(`normalize_name(root.name)` 또는 `path.replace("/", "-")`)을 쓸 때는 `_OUTSIDE_ID` 치환과 `taken_ids` 중복 검사를 하지 않아, 디렉터리 이름에 공백/대문자 등이 있거나 다른 단위 id와 우연히 겹치면 `scan` 출력이 `validate`에서 `invalid-id` 또는 `duplicate-id`로 실패합니다.
   - **고칠 방법**: 후보와 fallback 모두 허용 문자 치환·선두 `._-` 제거 및 `taken_ids` 중복 시 접미사 부여로 항상 유효하고 고유한 id를 생성하게 합니다.

5. **[LOW] [rf/spec.py:274](file:///Users/yarang/working/02_tools_mcp/skills_for_work/release-flow/skills/release-flow/scripts/rf/spec.py#L274) — `missing-version-file` 오류 메시지의 부정어 누락**
   - **근거**: `message = f"버전 키를 정할 수 없습니다. key가 없고 {unit.version.file!r}은(는) 알려진 매니페스트입니다."`로 되어 있어 의미가 반대로 출력됩니다.
   - **고칠 방법**: `"알려진 매니페스트가 아닙니다"`로 수정합니다.

6. **[LOW] [rf/scan.py:481-482](file:///Users/yarang/working/02_tools_mcp/skills_for_work/release-flow/skills/release-flow/scripts/rf/scan.py#L481-L482) — `_rule_additions`에서 단위마다 `regex.compile`을 반복 호출함**
   - **근거**: `merge_scan`이 `spec.units`마다 `_merge_dependencies` → `_rule_additions`를 호출할 때마다 `for rule in spec.implicit_rules: pattern = regex.compile(rule.pattern)`을 매번 다시 컴파일합니다.
   - **고칠 방법**: `merge_scan`에서 `(rule, regex.compile(rule.pattern))` 쌍을 한 번만 만들어 넘깁니다.


---

## 판정 표

- 작업: release-flow 플러그인 (246471f..015bf97)
- provider: Antigravity (관점: code)
- 날짜: 2026-12-10
- EXAONE 지연·실패: 없음 (EXAONE은 켜지 않음)

| # | 지적 (심각도) | 판정 | 근거 |
|---|---|---|---|
| 1 | plan.py:313·checks.py:264 — 버전을 정규화 없이 문자열 비교 (HIGH) | 채택 | `canonical("v0.2.2")`가 `0.2.2`라 재현됨. `_same_version`으로 수정(badc7f2) |
| 2 | spec.py:152 — externals id의 invalid-id·duplicate-id 검증 누락 (HIGH) | 채택 | `validate_spec`이 이슈 0건을 내는 것을 직접 재현. `_id_issues`로 수정 |
| 3 | checks.py:161·plan.py:235 — provider-level-pending·external-version-unknown 질문 미생성 (MEDIUM) | 확인 필요 | 코드는 CheckResult detail에만 담고 report.py에는 코드가 정의됨. 설계서 C3·C11과 구현 중 어느 쪽을 정본으로 할지 결정 필요(후속) |
| 4 | scan.py:224 — 추정 id가 validate를 못 통과할 수 있음 (MEDIUM) | 채택 | 선행 구분자·fallback 충돌 재현. `_infer_id` 수정 |
| 5 | spec.py:274 — missing-version-file 메시지의 부정어 누락 (LOW) | 채택 | 원문이 "알려진 매니페스트입니다"로 의미 반대. 수정 |
| 6 | scan.py:481 — 단위마다 regex.compile 반복 (LOW) | 기각 | regex는 내부 캐시를 쓰고 병목이 아님. 후속 정리로 보류 |

- 종합 판정: 채택 4건을 반영해 경고 해소. 3번은 설계서 개정 여부를 사용자와 정한다.
