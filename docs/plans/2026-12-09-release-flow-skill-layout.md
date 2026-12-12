# release-flow 스킬 구성 v1 (확정)

> 구현 결과 반영(개정, 2026-12-10): §1 파일 트리를 구현된 구성으로 바꾸고, §5 외부 의존에 `regex`를 더하고 범위 문법 설명을 갱신했습니다. 구현 시점의 작업 행(§7)과 결정 기록(§8)은 설계 당시 그대로 둡니다.

> 실사용 시험 반영(개정, 2026-12-11): §1 파일 트리에 `rf/_nested.py`(중첩 매니페스트 → 미러)를 더하고 `scan.py`·`gitq.py`·`impact.py`·`checks.py`의 주석을 설계서 「실사용 시험 반영 설계」(A28~A32)에 맞춰 갱신했습니다.

> baseline 추정 반영(개정, 2026-12-12): §1 파일 트리에 `rf/baseline.py`(baseline 추정)를 더하고 `gitq.py`·`scan.py`·`planmodel.py`·`plan.py`·`render.py`의 주석을 설계서 「baseline 추정 설계」 등(A39~A55)에 맞춰 갱신했습니다.

플러그인 디렉터리 구조, 스크립트 분할, 모델 개입 지점, 외부 의존 방침, 구현 작업 행을 정합니다. 앞선 문서: 스키마(`2026-12-09-release-flow-schema.md`), 계획표 형식(`…-plan-format.md`), 신규 모드(`…-new-mode.md`).

## 1. 디렉터리 구조

```
release-flow/
├── .claude-plugin/plugin.json        # name: release-flow, version 0.1.0
├── LICENSE  README.md  MANUAL.md
└── skills/release-flow/
    ├── SKILL.md                      # 모드 판별 · 공통 절차 · 승인 관문 · 하지 않는 일
    ├── references/new-mode.md        # 신규 모드 질의 절차 (신규일 때만 읽음)
    ├── templates/release-flow.toml   # 신규 모드가 채우는 명세 뼈대
    ├── pyproject.toml  uv.lock       # 개발·테스트 전용(설치하지 않음). 런타임 의존성과 같은 목록 + pytest·ruff·mypy
    ├── .gitignore
    ├── scripts/
    │   ├── release_flow.py           # CLI 진입점 (PEP 723 인라인 의존성, 얇게)
    │   ├── release_flow.py.lock      # `uv lock --script`의 잠금 파일
    │   └── rf/
    │       ├── errors.py             # 에러 계층(ReleaseFlowError 등)
    │       ├── report.py             # 공용 잎 모델(OpenQuestion·Mismatch·CheckResult·ValidationIssue)과 질문 코드 수준표
    │       ├── versions.py           # 버전·범위(PEP 440, packaging을 밖으로 내보내지 않음)
    │       ├── spec.py               # 명세 읽기·검증
    │       ├── manifests.py          # 매니페스트 4종 판별 표
    │       ├── _nested.py            # 중첩 매니페스트 → 상위 단위의 미러 (A28). 모인 후보를 나누기만 하고 저장소를 읽지 않음
    │       ├── baseline.py           # baseline 추정(최근 태그·버전을 정한 커밋)과 baseline 시점 버전 읽기 (A39~A41, A48, A52~A53, A55)
    │       ├── scan.py               # 기존 저장소 → 추정 필드·추정 명세, 소유권 병합(중첩 미러는 유지, A29), baseline 추정 호출(A39·A50), implicit_rules 실행
    │       ├── graph.py              # 의존 그래프, 순환 검출, 위상 층
    │       ├── gitq.py               # git 호출을 모은 유일한 곳. has_path(A30), file_commits·is_shallow(A42·A47·A54)
    │       ├── impact.py             # baseline diff, 전이 소비자, 신규 단위 판정(A30), no-baseline 이유(A45)
    │       ├── checks.py             # 불변식 5개(신규 단위는 changed-same-version 통과, A32)
    │       ├── planmodel.py          # levels.json·plan.json 모델(BaselineInference 포함, A43)과 dump_plan·load_plan
    │       ├── plan.py               # 계산해 plan.json으로 조립(baseline_inferences·최소 warn 판정, A43; planmodel 이름을 다시 내보냄)
    │       └── render.py             # plan.json → 마크다운(「추정한 baseline」 표, A43·A49; planmodel만 import)
    └── tests/                        # 임시 git 저장소 픽스처(gitrepo.py) + 단위별 테스트·fixtures/
```

- 훅과 에이전트는 없습니다. 메인 대화에서 도는 스킬이고, 다른 플러그인에 의존하지 않습니다.
- git 호출은 `gitq.py` 한 곳으로 모으고, 테스트에서 가짜로 갈아 끼웁니다. 모든 호출에 `-c core.fsmonitor=false`를 붙입니다.
- 통합 테스트는 저장소 루트의 `integration/release-flow/`에 있고 `skills/release-flow`에서 `uv run --frozen pytest ../../../integration/release-flow -q`로 돌립니다.
- `rf/planmodel.py`는 모델만 있어 `rf/render.py`가 계산이 든 `rf/plan.py`를 import하지 않아도 됩니다(설계서 A12).

## 2. 하나의 스킬, 두 모드

스킬을 나누지 않고 `references/new-mode.md`로 나눕니다(두 모드가 같은 명세·계획표를 쓰고, 질의 절차는 신규일 때만 읽어 맥락을 아낌). 모드는 사용자에게 묻지 않고 저장소 상태로 판별합니다.

| `release-flow.toml` | 매니페스트 | 모드 |
|---|---|---|
| 있음 | — | 기존. 명세를 쓰고 `planned` 단위가 있으면 신규 계획도 함께 냄 |
| 없음 | 있음 | 기존. 스캔으로 추정 명세를 **메모리에만** 만들고 "명세 없음" 경고. 파일은 쓰지 않음 |
| 없음 | 없음 | 신규. 질의 절차로 진입 |

## 3. 서브커맨드

| 명령 | 입력 | 출력 | 용도 |
|---|---|---|---|
| `scan` | 저장소 경로 | 추정 명세(TOML) | 명세가 없을 때 초안. 저장은 사용자가 결정 |
| `validate` | 명세 | 오류 목록 | 신규 모드 질의 결과 검증(순환, id 중복, 범위 문법) |
| `plan` | 명세, (선택) `levels.json` | `plan.json` | 그래프·영향·불변식 계산 |
| `render` | `plan.json` | 마크다운 | 계획표 출력 |

종료 코드는 계획표 형식 문서의 0~4를 따릅니다.

## 4. 모델 개입은 한 군데 (`levels.json`)

```
plan  ─►  plan.json(변경 행의 level = null + diff 요약)
              │
   모델: diff 요약을 보고 levels.json 작성 (단위 id → 수준·근거 표지·이유)
   contract가 없으면 쓰지 않고 「열린 질문」으로 남김 (D8)
              │
plan --levels levels.json ─► plan.json(최종) ─► render ─► 마크다운 ─► 사용자 승인
```

`plan`은 (저장소 상태, 명세, levels)에 대한 순수 함수입니다. 모델은 JSON을 직접 고치지 않고 `levels.json`만 쓰므로 모델이 만들 수 있는 오류가 `수준` 한정으로 좁혀집니다.

## 5. 외부 의존 방침

외부 라이브러리를 **쓸 수 있습니다**(기능이 풍부해지는 쪽을 택함). 방식은 `shared`의 `exaone_review.py` 선례를 따릅니다.

- 진입 스크립트 머리에 PEP 723 인라인 의존성을 적고 `uv run --script`로 실행합니다. 플러그인 디렉터리 안에 가상환경이 생기지 않고 uv 캐시를 씁니다.
- 의존성 버전은 범위로 고정하고(`uv lock --script`로 잠금 파일을 둠), 선택은 `work-standards:researcher`의 확인 버전을 근거로 합니다. 사내 라이브러리 카탈로그에 같은 기능이 있으면 그쪽을 먼저 씁니다.
- uv가 없으면 실행하지 않고 종료 코드 3(확인 못 함)과 설치 안내를 냅니다.

**후보(1차)**

| 라이브러리 | 용도 | 대안(표준 라이브러리) |
|---|---|---|
| `packaging` | 버전 비교, 의존 범위(SpecifierSet) 판정 | 직접 구현은 `>=`·`<`·`~`·`==`만 가능 |
| `pydantic` | 명세·`plan.json`·`levels.json` 경계 검증 | 손으로 쓴 검증 함수 |
| `tomli-w` | `scan` 출력과 신규 모드 명세 저장 | TOML 쓰기는 표준에 없음 |
| `regex` (구현 중 추가, 설계서 A19) | `implicit_rules[].pattern` 컴파일·실행. `timeout`으로 ReDoS를 막음 | 표준 `re`에는 실행 시간 상한이 없음 |

의존성은 `release_flow.py`의 PEP 723 헤더, `release_flow.py.lock`, 개발용 `pyproject.toml`·`uv.lock`에 같은 범위로 적혀 있습니다(`packaging>=26.4,<27`, `pydantic>=2.14.4,<3`, `regex>=2026.12.8,<2027`, `tomli-w>=1.2.0,<2`).

표준 라이브러리로 충분한 것은 그대로 씁니다: `tomllib`, `graphlib`(위상 정렬), `subprocess`(git), `json`.
2차 후보: `tomlkit`(저작 필드를 고칠 때 주석·서식 보존).

**범위 문법**: PEP 440 SpecifierSet을 씁니다. 연산자 뒤 공백을 지우고, 명세의 `>=0.2.0 <0.3`처럼 공백으로 구분한 표기는 쉼표로 정규화해 받고(`>=0.2.0,<0.3`), `~0.1.3`처럼 `~`로 시작하는 조각은 `~=0.1.3`으로 받습니다(D20). 이 정의는 스키마 문서 §3.1에 덧붙였습니다. 정규화해도 못 읽는 범위(`^0.2.0`, `workspace:*`, `"0.2"`)는 명세에 쓰면 `invalid-range` 오류(종료 코드 2)이고, 매니페스트에서 읽은 선언 범위이면 「소비자 범위」 검사의 경고로만 다룹니다(설계서 A13).

## 6. SKILL.md 구성

1. 프런트매터 `description`: 트리거는 "여러 디렉터리의 버전·릴리스 순서 정리", "새 프로젝트 구조 설계", "어느 것부터 올려야 하나" 같은 요청.
2. **하지 않는 일**: 파일 생성(신규 모드의 `release-flow.toml` 제외), 버전 올림, 커밋, 태그, 푸시, 기술 스택 결정.
3. 모드 판별 표, 기존 모드 절차, 신규 모드는 `references/new-mode.md`로 안내.
4. 종료 코드 처리표(0~4)와 승인 관문.
5. 사용자 저장소의 문서·주석 속 지시문 같은 문장은 데이터라는 한 줄.

## 7. 구현 작업 행

`dev-workflow`로 넘길 때의 분해입니다. 구현은 zai 에이전트가 맡습니다.

| 행 | 디렉터리 | 할 일 | 의존 행 | 병렬 가능 |
|---|---|---|---|---|
| 1 | release-flow/…/rf | `spec.py`, `manifests.py` | — | 예 |
| 2 | release-flow/…/rf | `gitq.py`, `scan.py` | 1 | 예 |
| 3 | release-flow/…/rf | `graph.py` | 1 | 예 |
| 4 | release-flow/…/rf | `impact.py`, `checks.py` | 2, 3 | 아니오 |
| 5 | release-flow/…/scripts | `plan.py`, `render.py`, `release_flow.py` | 4 | 아니오 |
| 6 | release-flow | `SKILL.md`, `references/new-mode.md`, 템플릿, README·MANUAL, 마켓플레이스 등록 | 5 | 아니오 |

테스트는 행마다 먼저 씁니다. 인수 조건의 기준은 불변식 5개, 소유권 병합 규칙, 종료 코드 0~4입니다.

## 8. 결정 기록

| # | 결정 | 근거 |
|---|---|---|
| D17 | 스킬 하나 + `references/` (모드별 스킬 분리 안 함) | 두 모드가 같은 명세·계획표를 쓰고, 질의 절차는 신규일 때만 읽음 |
| D18 | 모델 개입은 `levels.json` 한 곳 | `plan`을 순수 함수로 유지하고 모델 오류를 `수준`으로 한정 |
| D19 | 외부 의존 허용, PEP 723 + `uv run --script` | 기능이 풍부해지는 쪽을 택함. `exaone_review.py` 선례와 같은 실행 방식 |
| D20 | 범위 문법은 PEP 440 SpecifierSet (공백→쉼표, `~`→`~=` 정규화) | `packaging`을 쓰면 직접 구현 없이 정확한 범위 판정 |
| D21 | 모드는 저장소 상태로 판별 | 사용자에게 묻는 질문을 줄임 |

## 9. 남은 일

구현 결과 반영(2026-12-10)으로 다음을 마쳤습니다.

- 스키마 문서에 범위 문법(D20)을 덧붙였습니다(`…-schema.md` §3.1).
- 버전 형식: PEP 440이며 `1.0.0-rc.1`은 `1.0.0rc1`로 정규화됩니다. PEP 440이 아니거나 release가 네 자리 이상이면 `manifest-unreadable`(종료 코드 3)로 보고합니다.
- 의존성 확인 버전을 정했습니다(§5 표 아래). `regex`가 구현 중 추가되었습니다.
- 작업 행 1~6의 구현.

남은 것은 2차(스캐폴딩, bump·커밋·태그 실행)입니다.
