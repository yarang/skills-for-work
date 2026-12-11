# release-flow 구조 명세 스키마 v1 (확정)

> 구현 결과 반영(개정, 2026-12-10): 구현 뒤 확정한 보완 A1~A22(`docs/designs/2026-12-09-release-flow-plugin.md`의 「계약 보완」·「구현 후 확정·개정」)를 §3·§5·§7에 반영했습니다. 바뀐 곳은 §3 범위 문법·템플릿·`implicit_rules` 정규식, §5 읽지 못하는 버전, §7 결정 기록(D20)입니다.

> 실사용 시험 반영(개정, 2026-12-11): 같은 설계서 「실사용 시험 반영 설계」의 A28·A29를 §3 `mirrors` 주석, §4 소유권 표(중첩 미러는 저작 소유), §5 중첩 매니페스트 문단에 반영했습니다.

새 독립 플러그인 `release-flow`의 중심 계약입니다. 두 모드(기존·신규)가 모두 이 명세를 거쳐 같은 계획표를 만듭니다. 흐름은 `2026-12-09-release-flow-modes.mmd`를 봅니다.

## 1. 범위

- **독립 플러그인**으로 만듭니다. 개발 저장소가 아닌 문서·교재 저장소에도 씁니다.
- **1차는 계획 출력까지**입니다. 파일 생성, 버전 올림, 커밋, 태그, 푸시는 하지 않습니다(2차 이후). 예외: 신규 모드는 질의 승인 뒤 `release-flow.toml` 한 파일만 씁니다(D13, `2026-12-09-release-flow-new-mode.md`).
- 모드는 둘입니다.
  - `existing`: 매니페스트를 스캔해 단위·의존·버전을 추정하고 계획표를 냅니다.
  - `new`: 질의로 구조를 설계해 명세를 저작하고, 구조안과 계획표를 냅니다.
- 신규 모드가 하지 않는 일: 기술 스택·단위 내부 설계(architect의 영역), 파일·폴더 생성(2차).
- 과분할을 막기 위해 **"단위 1개"를 정당한 결과**로 둡니다. 쪼개는 근거(변경 이유, 배포 단위, 독립 버전)를 대지 못하면 합칩니다.

## 2. 파일

저장소 루트의 `release-flow.toml` 한 개입니다. 읽기 전용인 1차에서는 추정 필드를 파일에 쓰지 않고 계획 출력 때 계산합니다. 파일에는 저작값만 남습니다.

## 3. 스키마

```toml
schema = 1

[project]
name = "skills-for-work"
root = "."

# 저장소 전체 규칙. 단위가 개별로 덮어쓰지 않는다.
[conventions]
version_scheme   = "semver"
pre_1_0_breaking = "minor"                 # 0.x에서 계약이 깨지면 올리는 자리
tag_format       = "{id}-v{version}"
changelog        = "CHANGELOG.md"          # 단위 path 기준 상대 경로
commit_scope     = "{id}"                  # 한 커밋 한 단위의 스코프 이름

[[units]]
id     = "work-standards"                  # 논리 이름. 태그·스코프·의존 참조의 기준
path   = "developer"                       # 실제 디렉터리 (id와 달라도 됨)
kind   = "plugin"                          # 선택. 표시용 라벨이며 로직에 쓰지 않는다
status = "existing"                        # existing | planned
why    = "플러그인마다 배포·설치가 따로라서"     # 선택. 분리 근거(신규 모드 질의 결과). 과분할을 되돌릴 근거

  [units.version]
  file     = ".claude-plugin/plugin.json"  # path 기준 상대. 버전 정본
  key      = "version"
  initial  = "0.1.0"                       # planned 전용
  current  = "0.6.0"                       # 선택. 있으면 스캔 결과와 대조만 한다
  baseline = "work-standards-v0.6.0"       # 선택. 태그 또는 커밋
  mirrors  = []                            # 선택. 같은 버전이 적힌 다른 위치 [{file,key}]
                                           #   같은 path의 미러는 스캔이 다시 계산한다.
                                           #   path에 "/"가 든 중첩 미러(예: "sub/pyproject.toml")는 저작값이다

  [units.contract]                         # 선택. 없으면 bump 수준을 사람이 고른다
  public = ["skills/*/SKILL.md", "agents/*.md", "hooks/*"]

  [units.check]
  verify = "scripts/verify.sh"             # 계획표의 '검증' 열

  [[units.depends_on]]
  unit  = "shared"
  range = ">=0.2.0 <0.3"
  via   = "implicit"                       # declared(매니페스트) | implicit(규칙·직접 선언)
  note  = "dev-workflow ⑧-1이 review-packet 스킬을 참조"

# 저장소 밖 의존. 올림 대상이 아니라 소비자 범위 검사에만 쓴다.
[[externals]]
id  = "llm-adapters"
ref = "git+https://.../libs-py@llm-adapters-v0.1.3"

# 암묵 참조 규칙 (옵트인)
[[implicit_rules]]
name    = "skill-ref"
files   = ["**/*.md", "**/hooks/**"]
pattern = '(?P<unit>[a-z-]+):[a-z-]+'      # 캡처 그룹 unit이 단위 id와 일치할 때만 의존으로 간주
```

### 3.1 범위 문법 (D20)

`depends_on.range`는 PEP 440 지정자 집합(`packaging`의 `SpecifierSet`)입니다. 두 가지를 정규화해 받습니다.

1. 연산자 뒤의 공백을 지우고, 쉼표와 공백으로 나눈 조각을 쉼표로 다시 잇습니다(공백 → 쉼표). `>= 0.2.0 < 0.3`과 `>=0.2.0 <0.3`은 `>=0.2.0,<0.3`이 됩니다.
2. `~`로 시작하고 `~=`가 아닌 조각은 `~=`로 바꿉니다(`~0.1.3` → `~=0.1.3`).

정규화한 뒤에도 읽지 못하면(빈 문자열 포함) 오류입니다. npm의 `^0.2.0`, `workspace:*`, Cargo의 `"0.2"`가 여기에 해당합니다. 오류의 처리는 값이 어디서 왔는지로 갈립니다.

| 출처 | 읽지 못하는 범위의 처리 |
|---|---|
| 명세의 `depends_on.range`(저작값) | `invalid-range` 오류, 종료 코드 2 |
| 매니페스트에서 읽은 선언 의존(스캔값) | 「소비자 범위」 검사가 `범위 해석 불가` 경고로만 알리고 전이 계산에서는 건너뜀. 매니페스트에서 읽은 범위는 정규화하지 않고 앞뒤 공백만 지움 |

### 3.2 `conventions` 템플릿

`tag_format`은 `{id}`·`{version}`, `commit_scope`는 `{id}`만 자리 표시자로 쓸 수 있습니다. 이름만 쓸 수 있고 서식 지정(`{id:>6}`)이나 변환 지정자(`{id!r}`)가 붙으면 `invalid-template` 오류입니다.

### 3.3 `implicit_rules.pattern`

`pattern`은 표준 `re`가 아니라 `regex` 패키지로 컴파일하고 실행하며 `unit` 이름 그룹이 있어야 합니다(없거나 문법 오류이면 `invalid-pattern`). 저장소의 파일에 돌리는 신뢰할 수 없는 입력이므로 규칙·파일 쌍마다 2초 상한을 둡니다. 상한을 넘기면 그 단위에서 그 규칙을 남은 파일에 적용하지 않고 `rule-timeout` 질문(확인 못 함, 종료 코드 3)을 남깁니다.

## 4. 필드 소유권 (재스캔 병합 규칙)

필드 종류가 소유자를 정합니다. 단위·필드에 `origin`·`locked` 표지를 두지 않습니다.

| 소유 | 필드 | 재스캔 때 |
|---|---|---|
| 스캔(추정) | `version.current`, `version.baseline`, 같은 path의 `version.mirrors`, 매니페스트에 선언된 `depends_on`(`via = "declared"`) | 항상 다시 계산해 덮어씀 |
| 저작(사람) | `id`, `path`, `kind`, `why`, `version.file/key`, path에 `/`가 든 `version.mirrors`(중첩 미러), `contract`, `check`, `via = "implicit"`인 `depends_on`, `implicit_rules`, `conventions` | 건드리지 않음. 중첩 미러는 값을 읽어 정본과 비교 |

- 추정값과 저작값이 어긋나면(예: 명세의 의존 범위와 매니페스트의 실제 범위) 덮어쓰지 않고 **불일치로 보고**합니다.
- `status = "planned"` 단위는 스캔할 대상이 없으므로 전부 저작값입니다. 스캔이 그 `path`에서 매니페스트를 발견하면 `existing`으로 바뀌고 추정 필드는 스캔이 채웁니다. 신규 모드에서 기존 모드로 넘어가는 경로가 이 규칙 하나로 처리됩니다.

## 5. 매니페스트 판별 (1차 내장 4종)

스캔은 단위 `path`의 파일명으로 판별합니다. `kind`로 추정하지 않습니다(같은 `pyproject.toml`이 라이브러리일 수도 서비스일 수도 있음).

| 파일 | 키 |
|---|---|
| `.claude-plugin/plugin.json` | `version` |
| `package.json` | `version` |
| `pyproject.toml` | `project.version` |
| `Cargo.toml` | `package.version` |

신규 모드에서는 이 4종 중 하나를 고르면 `version.file/key` 기본값이 채워집니다. 4종에 없으면 `version.file/key`를 직접 적습니다. 내장 표를 늘리지 않고 범위 밖 매니페스트를 받는 방법입니다. 읽을 수 있는 형식은 `.json`과 `.toml`뿐입니다.

버전은 PEP 440으로 읽고 release는 세 자리까지입니다. 정본의 버전이 이 형식이 아니면(`0.0.0-development`, `1.2.3.4`) 읽지 못한 것으로 보고 `manifest-unreadable` 질문(확인 못 함)입니다. 한 단위에 정본이 아닌 4종 매니페스트가 있고 그 파싱에 실패해도 같은 질문으로 알립니다(정본과 같은지 비교하지 못함).

**중첩 매니페스트(A28).** 스캔(`infer_spec`)은 다른 단위 후보의 path 아래에 있는 후보 가운데 정본이 `plugin.json`이 아니고 버전이 같은(표기까지 같은) 것을 단위로 두지 않고 그 상위 단위의 미러로 둡니다. 상위의 `version.mirrors`에 `{ file = "<상위 path에서 뗀 상대 경로>/<file>", key = <key> }`(예: `skills/release-flow/pyproject.toml`, `project.version`)를 더합니다. 가장 가까운 상위 후보 하나에만 붙습니다. 루트(`.`) 단위가 있으면 그 아래 같은 버전의 `plugin.json` 아닌 패키지가 모두 접힙니다. 버전이 다르거나 정본이 `plugin.json`이면 별도 단위이고 `one-commit-one-unit` 경고는 그대로 납니다. 합친 사실은 `-v`일 때 stderr 정보 로그로 남습니다. "버전이 같으면 미러"는 추정이므로, 독립 패키지는 버전을 다르게 하거나 명세에 단위로 직접 적어야 합니다.

## 6. 불변식과 필드

| 불변식 | 쓰는 필드 |
|---|---|
| 제공자 먼저 | `depends_on` → 위상 정렬, 순환 검출 |
| 소비자 범위 검증 | `depends_on.range` ↔ 제공자 버전(현재·제안) |
| 버전 정본은 한 곳 | `version.file/key` ↔ `mirrors` 값 비교 |
| 한 커밋 한 단위 | `conventions.commit_scope`, `path` |
| 코드는 바뀌고 버전은 그대로면 경고 | `baseline` 이후 `path` diff ↔ 현재 버전 |

계획표 열의 출처: 단위·순서는 `id`와 위상 정렬, 현재→제안은 스캔된 버전과 `contract`, 선행은 `depends_on`, 검증은 `check.verify`, 마무리는 `conventions`.

## 7. 결정 기록

| # | 결정 | 근거 |
|---|---|---|
| D1 | 필드 종류별 소유권 고정, `origin` 삭제 | 한 단위 안에서 `current`는 추정, `contract`는 저작인 경우가 흔해 필드 종류가 자동으로 구분함 |
| D2 | 루트 `release-flow.toml` 하나 | 전체 순서를 한눈에 보는 것이 스킬의 가치. 조각이면 그래프마다 모아야 함 |
| D3 | `kind`는 선택 라벨, 매니페스트는 파일명 판별(4종) | `kind`로 정본을 추정하면 틀림. 4종 밖은 `version.file/key` 직접 지정 |
| D4 | 형식은 TOML | 스크립트가 표준 라이브러리(`tomllib`)만으로 읽고 주석이 가능 |
| D5 | `id`와 `path` 분리 | 디렉터리명과 플러그인명이 다른 경우를 이름 변경 없이 흡수 |
| D6 | 암묵 의존은 `implicit_rules`로 옵트인 | 선언된 의존만 기본으로 믿어 범용성과 정확성을 유지 |
| D12 | 단위에 선택적 저작 필드 `why` 추가 (개정) | 분리 근거가 질의 뒤에 사라지면 과분할을 되돌릴 근거가 없음 |
| D20 | 범위 문법은 PEP 440 SpecifierSet(공백→쉼표, `~`→`~=` 정규화). 명세의 읽지 못하는 범위는 `invalid-range`, 매니페스트 선언은 경고 (개정, 구현 후 확정) | `packaging`을 쓰면 직접 구현 없이 정확한 범위 판정. 결정 기록은 `…-skill-layout.md` §8, `^`의 구분은 설계서 A13 |
| A19~A22 | `implicit_rules.pattern`은 `regex`로 실행하고 규칙·파일 쌍마다 2초 상한, 초과 시 `rule-timeout` (개정, 설계서 「구현 후 확정·개정」) | 저장소 파일에 임의 패턴을 돌리므로 ReDoS를 막아야 함 |
| A28·A29 | 버전이 같은 중첩 매니페스트는 상위 단위의 미러로 접고, path에 `/`가 든 중첩 미러는 저작 소유 (개정, 설계서 「실사용 시험 반영 설계」) | 플러그인과 그 안의 패키지가 같은 버전이면 둘로 잡혀 `one-commit-one-unit` 경고가 남. 같은 path 미러는 예전처럼 스캔 소유 |

## 8. 남은 일 (스키마 밖)

- 스킬 구성: SKILL.md + 스크립트(`units`, `graph`, `impact`), 질의 절차(신규 모드).
- 계획표 출력 형식과 `dev-workflow` 작업 분해표와의 호환 확인.
- 2차: 스캐폴딩, bump·커밋·태그 실행. 푸시·게시는 범위 밖.
