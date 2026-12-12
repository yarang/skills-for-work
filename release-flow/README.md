# release-flow

여러 단위(디렉터리)로 된 저장소에서 **어느 것부터 어떤 수준으로 올릴지** 정리하는 릴리스 계획 플러그인입니다. 저장소 루트의 구조 명세(`release-flow.toml`)나 매니페스트 스캔 결과에서 의존 그래프·영향·불변식 5개를 계산해 `plan.json`(정본)과 마크다운 계획표를 냅니다. 저장소는 읽기만 하고, 버전 올림·커밋·태그·푸시는 하지 않습니다. 기존 저장소의 릴리스 순서 정리와 새 프로젝트의 구조 설계에 씁니다.

## 구성

| 이름 | 종류 | 하는 일 |
|---|---|---|
| `release-flow:release-flow` | 절차 스킬 | 모드 판별(기존·신규) → 계획 → 계획표 → 사용자 승인. 신규 모드 질의 절차는 `references/new-mode.md`에, 신규 모드가 채우는 명세 뼈대는 `templates/release-flow.toml`에 있습니다 |

훅과 에이전트는 없습니다. 메인 대화에서 도는 스킬이고, 다른 플러그인에 의존하지 않습니다.

## 필요한 도구

| 도구 | 쓰는 곳 | 비고 |
|---|---|---|
| `uv` | `scripts/release_flow.py` | 스크립트 머리의 PEP 723 블록에 적힌 의존성(`packaging`, `pydantic`, `regex`, `tomli-w`)을 `uv run --script`가 받아 씁니다. 개발·테스트용 `skills/release-flow/pyproject.toml`에도 같은 의존성이 있습니다. 설치: https://docs.astral.sh/uv/ |
| `git` | `scan`, `plan` | baseline 뒤의 변경 파일과 태그를 읽습니다. git을 쓸 수 없으면 영향 분석을 건너뛰고 종료 코드 3이 됩니다 |

## 사용

```
claude plugin marketplace add <이 저장소>
claude plugin install release-flow@skills-for-work
```

시험 삼아 띄울 때는 `--plugin-dir <이 저장소>/release-flow`로 가리킵니다.

## 두 모드

모드는 사용자에게 묻지 않고 저장소 상태로 정합니다.

| `release-flow.toml` | 매니페스트 | 모드 | 하는 일 |
|---|---|---|---|
| 있음 | — | 기존 | 명세를 씁니다. 단위가 모두 `planned`이면 신규 계획을 냅니다 |
| 없음 | 있음 | 기존 | 스캔으로 추정 명세를 메모리에만 만들고 "명세 없음" 경고를 남깁니다 |
| 없음 | 없음 | 신규 | 질의(0~7단계)로 명세를 저작하고, 승인 뒤 `release-flow.toml` 한 파일만 씁니다 |

신규 모드에서도 단위 사이에 순환이 있으면 행 없이 차단(종료 코드 4)입니다.

## 명령

스크립트는 `uv run --script "${CLAUDE_SKILL_DIR}/scripts/release_flow.py"`로 실행합니다. 어떤 명령도 파일을 쓰지 않고 결과는 stdout으로만 나옵니다. 자세한 사용법은 [MANUAL.md](MANUAL.md)에 있습니다.

| 명령 | 인자 | 하는 일 | stdout |
|---|---|---|---|
| `scan` | `--repo DIR` | 매니페스트에서 단위를 추정해 명세 초안을 만듭니다 | 추정 명세(TOML) |
| `validate` | `--spec FILE` 또는 `-` | 명세를 검증합니다(스키마, id, 범위 문법, 순환) | `{"errors": [...], "warnings": [...]}` |
| `plan` | `--repo DIR`, `--spec FILE`, `--levels FILE` | 의존 그래프·영향·불변식을 계산합니다 | `plan.json` |
| `render` | `--plan FILE` 또는 `-` | `plan.json`을 마크다운 계획표로 바꿉니다 | 마크다운 |

`plan`의 세 인자는 모두 생략할 수 있습니다. `--repo`의 기본값은 현재 디렉터리이고, `--spec`을 생략하면 `<repo>/release-flow.toml`이 있을 때만 그 파일을 씁니다. `--spec`과 `--plan`의 `-`는 stdin입니다.

- `--repo`는 git 저장소의 하위 디렉터리여도 됩니다. 단위 경로와 변경 파일 경로는 `--repo` 기준으로 계산합니다.
- 커밋이 없는 저장소에서도 `plan`이 동작하고 `plan.json`의 `head`는 `null`입니다(계획표의 기준 커밋은 `—`).
- `--spec`·`--levels`·`--plan`으로 준 파일이나 stdin이 UTF-8 텍스트가 아니면 종료 코드 2이고 stdout은 비어 있습니다.

## 종료 코드

| 종료 코드 | 뜻 | 할 일 |
|---|---|---|
| `0` | 통과 | 사용자 승인으로 |
| `1` | 경고 있음 | 경고를 보여 주고 승인 요청 |
| `2` | 사용법 오류 | 인자·명세·`levels.json`을 고침 |
| `3` | 확인 못 함 (git 없음, 매니페스트 파싱 실패, 정규식 규칙 시간 초과) | 해당 단위를 「열린 질문」에 올림 |
| `4` | 차단 (순환 의존, 버전 정본 불일치) | 명세를 고친 뒤 다시 실행 |

`scan`은 0·1·3, `validate`는 0·1·2·4, `plan`은 0·1·2·3·4, `render`는 0·2입니다.

## 명세와 범위 문법

명세는 저장소 루트 `release-flow.toml` 하나입니다. 필드마다 주석이 달린 뼈대는 `skills/release-flow/templates/release-flow.toml`에 있습니다. 모르는 키는 오류입니다.

**범위 정규화.** 의존 범위(`depends_on.range`)는 PEP 440 지정자 집합이고, 두 가지를 정규화해 받습니다. 연산자 뒤의 공백을 지우고, 쉼표와 공백으로 나눈 조각을 쉼표로 다시 잇습니다. `>= 0.2.0 < 0.3`은 `>=0.2.0,<0.3`이 됩니다. `~0.1.3`처럼 `~`로 시작하는 조각은 `~=0.1.3`으로 바꿉니다.

**읽지 못하는 범위.** npm의 `^0.2.0`, `workspace:*`, Cargo의 `"0.2"`는 PEP 440 범위가 아니어서 해석하지 못합니다. 명세의 `depends_on.range`에 직접 쓰면 오류(`invalid-range`, 종료 코드 2)로 거절합니다. 매니페스트에서 읽은 선언 의존 범위라면 「소비자 범위」 검사가 "범위 해석 불가" 경고로만 알리고 전이 계산에서는 건너뜁니다.

**플러그인 사이의 의존.** 스캔이 읽는 선언 의존은 `package.json`, `pyproject.toml`, `Cargo.toml`에 적힌 것뿐입니다. `plugin.json`에는 의존을 적는 필드가 없어 플러그인 사이의 의존은 스캔되지 않습니다. 플러그인이 다른 플러그인을 쓰면 명세의 `[[units.depends_on]]`에 직접 적습니다. `via`는 필수이고, 직접 적은 항목은 `implicit`입니다.

```toml
[[units.depends_on]]
unit  = "shared"          # 제공자 단위의 id
range = ">=0.2.0 <0.3"    # PEP 440 범위
via   = "implicit"
note  = "공용 단위의 스킬을 참조"
```

**템플릿.** `conventions.tag_format`은 `{id}`·`{version}`, `commit_scope`는 `{id}`만 자리 표시자로 쓸 수 있습니다. 이름만 쓸 수 있고 서식 지정(`{id:>6}`)이나 변환 지정자(`{id!r}`)가 붙으면 `invalid-template` 오류(종료 코드 2)입니다.

**암묵 규칙의 정규식.** `implicit_rules[].pattern`은 표준 `re`가 아니라 `regex` 패키지로 컴파일하고 실행합니다. 저장소에서 온 파일에 임의의 패턴을 돌리므로 규칙·파일 쌍마다 2초 상한을 둡니다(ReDoS 방어). 상한을 넘으면 그 규칙은 그 단위의 남은 파일에 적용하지 않고(규칙당 한 번만 기다립니다) 「열린 질문」에 `rule-timeout`(확인 못 함, 종료 코드 3)을 올립니다. 그때까지 찾은 의존은 그대로 두고 다른 규칙과 단위는 계속 처리합니다.

**글롭.** `contract.public`과 `implicit_rules.files`의 패턴은 단위 디렉터리 기준 상대 경로에 대소문자를 구분해 비교합니다. `*`은 `/`도 맞춥니다. 그래서 `skills/*/SKILL.md`는 `skills/x/SKILL.md`에 맞고, `**/*.md`는 모든 하위 디렉터리의 `.md` 파일에 맞습니다(`**/`로 시작하면 그 부분을 떼고도 비교합니다).

## 매니페스트와 levels.json

버전 정본으로 읽는 매니페스트 4종입니다. 한 디렉터리에 여럿 있으면 표의 위쪽이 정본입니다.

| 매니페스트 | 버전 키 |
|---|---|
| `.claude-plugin/plugin.json` | `version` |
| `package.json` | `version` |
| `pyproject.toml` | `project.version` |
| `Cargo.toml` | `package.version` |

`version.file`에 이 4종 중 하나를 적으면 `version.key`는 생략할 수 있습니다.

**중첩 매니페스트.** 한 단위 경로 아래에 다른 매니페스트가 있고 둘의 버전이 같으면, `scan`은 안쪽을 단위로 두지 않고 바깥 단위의 `version.mirrors`로 합칩니다. 플러그인과 그 안의 패키지가 같은 버전으로 검나는 일이 많아서입니다. 합친 미러는 경로에 `/`가 들어간 형태입니다. 아래는 이 플러그인 디렉터리(`release-flow/`)를 `scan`한 결과의 단위 하나입니다.

```toml
[units.version]
file = ".claude-plugin/plugin.json"
key = "version"
mirrors = [
    { file = "skills/release-flow/pyproject.toml", key = "project.version" },
]
```

- 안쪽의 정본이 `plugin.json`이거나 버전이 다르면(표기만 달라도) 단위로 두고 「한 커밋 한 단위」 경고가 납니다.
- 저장소 루트(`.`) 단위가 있으면 그 아래 같은 버전의 `plugin.json` 아닌 패키지가 모두 접힙니다. 독립 패키지로 다루려면 버전을 다르게 하거나 명세에 단위로 직접 적습니다.
- 합친 사실은 `-v`를 붙여야 stderr의 정보 로그로 보입니다.
- 같은 경로의 미러(정본 옆의 다른 매니페스트)는 스캔이 다시 계산하므로 명세에 적어도 스캔이 버립니다. 중첩 미러는 저작값이라 `scan` 출력에 들어가고 `plan`이 그대로 두고 값을 읽습니다. 미러 값이 정본과 다르면 「버전 정본 한 곳」이 차단(종료 코드 4)이고, 읽지 못하면 `manifest-unreadable` 질문입니다.

**baseline 추정.** 태그와 저작 `version.baseline`이 모두 없어도 첫 실행에서 계획이 나옵니다. 현재 버전 태그 → 존재하는 저작 `version.baseline` → 추정(이 단위의 `tag_format`에 맞는 현재 이하 가장 높은 태그, 없으면 정본 매니페스트 이력에서 현재 버전을 정한 커밋) 순서로 찾습니다. 추정은 사실이 아니므로 명세에 쓰지 않고 `plan.json`의 `baseline_inferences`와 계획표의 「추정한 baseline」 표로 드러내며 종료 코드가 최소 1(경고)이 됩니다. 근거를 확인한 뒤 받아들이려면 `release-flow.toml`의 `version.baseline`에 직접 적습니다. 추정할 수 없거나(미커밋 올림·읽지 못하는 이력·100개 초과·얕은 저장소 등) 저작 `version.baseline`의 rev가 없으면 `no-baseline`(종료 코드 3)입니다.

**baseline에 없던 단위.** baseline 커밋에 단위 경로 아래 파일이 하나도 없었으면 그 단위는 신규 단위입니다. `plan`은 신규 단위를 올리지 않고 `신규` 행(수준 `initial`, 현재 → 제안이 같음)으로 내며 열린 질문을 남기지 않습니다. 계획표의 할 일은 `baseline에 없던 단위·올리지 않음(현재 <현재 버전>)`입니다(예: `현재 0.1.0`). baseline에 경로는 있는데 매니페스트만 읽지 못한 단위는 신규가 아니고 확인 못 함(종료 코드 3)입니다.

모델이 쓰는 유일한 입력이 `levels.json`입니다. 변경 행의 올림 수준과 근거를 적습니다.

```json
{
  "schema": 1,
  "levels": {
    "shared": {"value": "minor", "basis": "estimate", "why": "SKILL.md 공개 절차 추가"}
  }
}
```

`basis`는 `estimate`(모델이 diff 요약으로 추정) 또는 `user`(사람이 고름)입니다. 계약과 일치하는 파일이 바뀐 행은 둘 다 적용되고, 계약이 없거나 일치 파일이 없는 행은 `user`만 적용됩니다(`estimate`는 무시하고 경고).

수준이 비어 있는 행의 질문(`level-needs-estimate`, `level-needs-user`)에는 변경 파일과 계약 일치의 개수만 적습니다(예: `변경 파일 3개, 계약 일치 1개`). 파일 목록은 `plan.json`의 `rows[].changed_files`에서 읽습니다. baseline에 없던 단위는 수준을 정할 일이 없으므로 `levels.json`에 적지 않습니다(적으면 종료 코드 2).

## 한계

- 1차는 계획 출력까지입니다. 파일 생성, 버전 올림, 커밋, 태그, 푸시는 하지 않습니다. 예외는 신규 모드의 `release-flow.toml` 한 파일입니다.
- 버전 파일은 `.json`과 `.toml`만 읽습니다. 그 밖은 확인 못 함(종료 코드 3)이 됩니다.
- 정본 매니페스트를 읽지 못하거나 그 버전이 PEP 440이 아니거나(release가 네 자리 이상 포함), 파싱에 실패한 보조 매니페스트가 있으면 `manifest-unreadable` 질문(확인 못 함, 종료 코드 3)입니다.
- 심볼릭 링크 따라 해석한 실제 경로가 저장소 밖이면 읽지 않습니다. 저장소 안을 가리키는 링크는 읽습니다. 저장소 밖을 가리키는 정본은 `manifest-unreadable` 질문(확인 못 함, 종료 코드 3)으로 알립니다.
- 사전 릴리스·dev·local 버전은 올림 수준을 사람이 정합니다.

## 설명서

명령별 사용법, 명세 필드, 계획표 읽는 법은 [MANUAL.md](MANUAL.md)에 있습니다.

## 테스트 실행

```
cd release-flow/skills/release-flow && uv run --frozen pytest -q
```

통합 테스트는 같은 디렉터리에서 돌립니다.

```
cd release-flow/skills/release-flow && uv run --frozen pytest ../../../integration/release-flow -q
```

테스트는 임시 git 저장소를 씁니다. `test_uv_script_smoke` 하나는 `uv run --script`로 스크립트를 띄우므로 uv가 필요하고, uv 캐시가 비어 있으면 첫 실행에 패키지를 받습니다.
