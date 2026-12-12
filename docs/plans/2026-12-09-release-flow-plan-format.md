# release-flow 계획표 형식 v1 (확정)

> 구현 결과 반영(개정, 2026-12-10): §2의 기준 커밋, §4의 종료 코드 설명, §5의 JSON 정본을 구현(`rf/planmodel.py`, `rf/report.py`, `rf/render.py`)에 맞췄습니다. `level.basis`의 `user`(Q1), 행과 최상위의 확장 필드, 열린 질문 코드가 추가되었습니다.

> 실사용 시험 반영(개정, 2026-12-11): `docs/designs/2026-12-09-release-flow-plugin.md` 「실사용 시험 반영 설계」의 A30~A33을 §3 신규 행과 §5(`changed_files`, 수준 질문 문구)에 반영했습니다.

> baseline 추정 반영(개정, 2026-12-12): 같은 설계서 「baseline 추정 설계」·「행 11 ⑤ 보고서…」·「행 11 리뷰 반영」의 A43·A45·A49를 §2 「추정한 baseline」 절과 판정 집계, §4 최소 경고 규칙, §5 `baseline_inferences`(스키마 1 유지)와 `no-baseline` 이유 문구에 반영했습니다.

`2026-12-09-release-flow-schema.md`의 구조 명세를 입력으로, 1차 범위(읽기 전용)의 출력인 계획표의 형식을 정합니다. 흐름은 `2026-12-09-release-flow-modes.mmd`를 봅니다.

## 1. 원칙

1. **분해표는 architect와 같은 5열**(`행 | 디렉터리 | 할 일 | 의존 행 | 병렬 가능`)입니다. `dev-workflow`가 계획표를 그대로 ⑥ 구현 행으로 넘길 수 있습니다. 릴리스 전용 정보는 별도 표(버전)로 빼고 `행` 번호로 잇습니다.
2. **정본은 JSON이고 마크다운은 스크립트가 렌더합니다.** 같은 입력이면 같은 출력이 나옵니다. 모델이 쓰는 칸은 `수준`과 `근거`뿐입니다.
3. **모든 판단에 `[사실]`/`[추정]`을 붙입니다.** `dev-workflow` 설계서의 표지 관례를 따릅니다. 스크립트가 계산한 것은 사실이고, 모델이 "계약이 깨졌다"고 본 것은 추정입니다.

## 2. 마크다운 출력

```
# 릴리스 계획: <project.name>

- 모드: existing | new     명세: release-flow.toml     기준 커밋: <HEAD>
- 판정: 통과 | 경고 N | 차단 N

## 작업 분해
| 행 | 디렉터리 | 할 일 | 의존 행 | 병렬 가능 |
|---|---|---|---|---|
| 1 | shared | 버전 올림·CHANGELOG·태그 | — | 예 |

## 버전
| 행 | 단위 | 종류 | 현재 → 제안 | 수준 | 근거 | 태그 / CHANGELOG |
|---|---|---|---|---|---|---|

## 정합성 검사
| 불변식 | 결과 | 대상 | 내용 |
|---|---|---|---|

## 불일치 (추정값 ≠ 저작값)
## 추정한 baseline   (추정이 있을 때만)
| 단위 | baseline | 근거 |
|---|---|---|
## 변경 없음
## 열린 질문
```

- 기준 커밋은 `plan.json`의 `head`입니다. 커밋이 없는 저장소나 git을 쓸 수 없을 때는 `null`이고 계획표에 `—`로 나옵니다.
- 판정 줄은 통과이면 `통과`, 아니면 0이 아닌 것만 `차단 N · 확인 못 함 N · 경고 N` 순으로 적습니다. 불일치, 경고 수준 질문, 추정한 baseline(`baseline_inferences`)은 경고에 셉니다(A49).
- 병렬 가능: 같은 층(위상 정렬 층)에 다른 행이 있으면 `예`입니다.
- 「불일치」는 명세의 저작값과 매니페스트의 추정값이 어긋난 항목입니다. 덮어쓰지 않고 보고만 합니다.
- 「추정한 baseline」은 `baseline_inferences`가 비어 있지 않을 때만 「불일치」 아래(「변경 없음」 위)에 내는 마크다운 표(열: `단위 | baseline | 근거`)입니다. 비어 있으면 절 전체를 생략합니다(A43·A49). 칸 값의 `|`와 줄 바꿈은 다른 표와 같이 이스케이프합니다.
- 신규 모드는 같은 형식을 쓰되 모든 행이 `신규`이고 `현재` 칸이 비며 `제안`에 `initial`이 들어갑니다. 계획표 위에 구조안(단위 목록·의존 방향) 절이 붙습니다. 이 절의 형식은 `2026-12-09-release-flow-new-mode.md` §4입니다.

## 3. 행 종류

| 종류 | 뜻 | 수준의 출처 |
|---|---|---|
| 변경 | `baseline` 이후 `path`에 diff가 있음 | 모델 `[추정]`. `contract`와 일치하는 변경 파일이 없으면 비워 두고 사람에게 묻는다 |
| 전이 | 제공자가 올라서 소비자 범위가 깨짐 | 스크립트 `[사실]`. 범위 갱신뿐이면 patch |
| 신규 | `status = "planned"`이거나, baseline 커밋에 `path` 아래 파일이 하나도 없던 기존 단위(A30) | `initial` 그대로 `[사실]` |

신규 행은 둘로 나뉘고 할 일 문구가 다릅니다(A31). `planned` 단위는 `현재`가 비고 `제안`에 `initial`이 들어가며 할 일이 `신규(생성은 2차)·초기 버전 <initial>`입니다. baseline에 없던 단위는 이미 있으니 올리지 않습니다. `현재 → 제안`이 같고(현재 버전을 읽지 못했으면 `→ —`) 수준은 `initial [사실]`, 근거는 `baseline에 없던 단위입니다`이며 할 일이 `baseline에 없던 단위·올리지 않음(현재 <현재 버전>)`입니다. 이 행은 수준 질문을 내지 않고 전이의 시작점이 되지 않으며(A32), 「변경 후 버전 그대로」 검사는 통과로 처리합니다. 이 단위를 `levels.json`이 가리키면 종료 코드 2입니다.

변경 없음 단위와, 제공자가 올랐어도 소비자 범위가 여전히 충족되는 단위는 행으로 만들지 않고 「변경 없음」에 이유와 함께 적습니다.

## 4. 판정과 종료 코드

기존 스크립트 관례(0 정상, 1 경고, 2 사용법 오류, 3 확인 못 함)를 따르고, 계획 확정 불가만 4로 추가합니다.

| 코드 | 뜻 | 할 일 |
|---|---|---|
| 0 | 통과 | 사용자 승인으로 |
| 1 | 경고 있음 | 경고를 보여 주고 승인 요청 |
| 2 | 사용법 오류 | 인자·명세 경로를 고침 |
| 3 | 확인 못 함 (git 없음, 매니페스트 파싱 실패, 정규식 규칙 시간 초과) | 해당 단위를 「열린 질문」에 올림 |
| 4 | 차단 (순환 의존, 정본 불일치로 버전을 못 정함) | 명세를 고친 뒤 다시 실행 |

- 순환은 신규 모드(모든 단위가 `planned`)에서도 차단입니다. `rows`가 비고 `mode`는 `new`, `structure`는 채워집니다.
- UTF-8로 읽을 수 없는 입력 파일(명세·`levels.json`·`plan.json`)은 다른 못 쓰는 입력과 같이 종료 코드 2이고 stdout은 비어 있습니다.
- 판정은 차단 > 확인 못 함 > 경고 > 통과 순으로 가장 심각한 하나입니다. 추정한 baseline(`baseline_inferences`)이 하나라도 있으면 `verdict`는 최소 `warn`(종료 코드 1)이며 `pass`(0)가 될 수 없습니다(추정 때문에 `unverified`나 `block`이 되지는 않음, A43).

## 5. JSON 정본 뼈대

```json
{
  "schema": 1,
  "mode": "existing",
  "spec_source": "release-flow.toml",
  "head": "<커밋 또는 null>",
  "verdict": "warn",
  "rows": [
    {"row": 1, "id": "shared", "path": "shared", "kind": "변경",
     "depends_on_rows": [], "layer": 1,
     "from": "0.2.2", "to": "0.3.0",
     "level": {"value": "minor", "basis": "estimate", "why": "..."},
     "tag": "shared-v0.3.0", "changelog": "shared/CHANGELOG.md",
     "verify": null, "changed_files": ["skills/x/SKILL.md"], "range_updates": []}
  ],
  "checks": [{"name": "provider-first", "result": "pass", "target": null, "detail": "..."}],
  "mismatches": [], "unchanged": [], "open_questions": [],
  "structure": null,
  "baseline_inferences": []
}
```

모든 모델은 모르는 키를 거절합니다(`extra="forbid"`). 위 뼈대에서 처음 확정 때와 달라진 곳은 다음과 같습니다.

| 위치 | 필드 | 뜻 |
|---|---|---|
| 최상위 | `spec_source` | `release-flow.toml`, 명세 경로, `stdin`, `inferred`(스캔 추정), `none`(명세 없음) |
| 최상위 | `head` | 기준 커밋. 커밋이 없거나 git을 쓸 수 없으면 `null` |
| 최상위 | `structure` | 신규 모드(`mode`가 `new`)일 때만 있고 아니면 `null`. `units`(`id`·`path`·`manifest`·`initial`·`why`), `dependencies`(`provider`·`consumer`·`range`·`via`), `undecided`(`<단위>: version.file` 목록) |
| 최상위 | `baseline_inferences` | 추정한 baseline 목록(기본값 `[]`, 스키마 1 유지). 항목은 `unit`, `baseline`(태그 또는 전체 sha), `source`(`tag` \| `version-commit`), `evidence`(A43). 하나라도 있으면 `verdict`는 최소 `warn` |
| 행 | `verify` | 명세의 `check.verify`. 없으면 `null` |
| 행 | `changed_files` | baseline 뒤 바뀐 파일(`--repo`·단위 기준 상대 경로, 정렬). 전이 행과 `planned` 단위의 신규 행은 빈 목록. baseline에 없던 단위의 신규 행은 `base..HEAD` 결과가 그대로 들어감 |
| 행 | `range_updates` | 전이 행의 범위 갱신 목록(`provider`·`range`·`provider_to`) |
| `checks[]` | `target` | 단위 id, `소비자→제공자`, `a, b` 등. 없으면 `null` |
| `unchanged[]` | `id`, `reason` | 행이 되지 않은 단위와 이유 |
| `mismatches[]` | `unit`, `field`, `authored`, `scanned` | `field`는 `version.current`, `version.baseline`, `depends_on.range` 중 하나 |
| `open_questions[]` | `code`, `unit`, `message` | `unit`은 단위 전체에 걸친 질문이면 `null` |

- `level.value`는 사람에게 물어야 하면 `null`이고, 그때 `level.why`에 diff 요약을 넣습니다. 신규 행은 `initial`입니다.
- `level.basis`는 `fact` | `estimate` | `user`입니다(`user`는 사람이 고른 수준, Q1). 계획표에는 `[사실]`·`[추정]`·`[사용자]`로 나옵니다.
- `kind`는 `변경` | `전이` | `신규`입니다.
- `open_questions[].code`는 14개이고 수준이 고정입니다. 경고(종료 코드 1)는 `level-needs-estimate`, `level-needs-user`, `estimate-ignored`, `provider-level-pending`, `prerelease-bump`, `undecided`, `no-spec`, `version-key-missing`, `external-version-unknown`이고, 확인 못 함(종료 코드 3)은 `no-baseline`, `manifest-unreadable`, `git-unavailable`, `new-mode`, `rule-timeout`입니다.
- `level-needs-estimate`·`level-needs-user`의 `message`는 `<단위>의 올림 수준이 정해지지 않았습니다 (변경 파일 N개, 계약 일치 K개)`입니다(A33). 파일 목록은 메시지에 없고 행의 `changed_files`와 `level.why`(diff 요약)에 있습니다.
- `no-baseline`의 `message`는 `<단위>에 baseline이 없어 변경을 비교할 수 없습니다`이며, 태그·이력 추정에 실패한 경우에는 `(태그가 없고 버전을 정한 커밋도 찾지 못했습니다: <이유>)`가 붙습니다(A45). 저작 `version.baseline`이 적혀 있는데 rev가 없는 경우에는 추정하지 않으므로 이유 없이 기본 문구만 나옵니다(A39).
- 데이터 모델은 `rf/planmodel.py`에 있고(`levels.json`·`plan.json` 모델과 `dump_plan`·`load_plan`), 질문 코드와 `Mismatch`·`CheckResult` 같은 공용 잎 모델은 `rf/report.py`에 있습니다. `rf/plan.py`는 계산만 하고 모델 이름을 다시 내보냅니다. `rf/render.py`는 `rf.planmodel`만 import합니다(설계서 A12).

## 6. 결정 기록

| # | 결정 | 근거 |
|---|---|---|
| D7 | 분해표(5열)와 버전 표를 분리, `행`으로 연결 | 한 표에 모두 넣으면 가로가 길고 architect 분해표 호환이 깨짐 |
| D8 | `contract`가 없거나 일치 파일이 없으면 `수준`을 비우고 사람에게 묻는다(diff 요약 동반) | 추정이 틀리면 잘못된 버전이 승인될 수 있음 |
| D9 | 신규 모드는 같은 계획표 형식을 쓰고, 구조안 절을 위에 붙인다 | 두 모드가 같은 뒷단을 공유한다는 원칙 유지 |
| D10 | 정본은 JSON, 마크다운은 스크립트 렌더 | 결정성. 모델은 `수준`·`근거`만 채움 |
| D11 | 행 없는 단위는 「변경 없음」에 이유와 함께 기록 | 행 폭증을 막고 건드리지 않은 이유를 남김 |

## 7. 남은 일

- 신규 모드 질의 절차와 구조안 절의 형식.
- 스킬 구성: SKILL.md + 스크립트(`units`, `graph`, `impact`, `render`).
- `dev-workflow` 작업 분해표와의 호환 확인(⑥ 핸드오프에 이 표의 행을 넘길 때 필요한 칸).
