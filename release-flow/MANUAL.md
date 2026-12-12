# release-flow 사용 설명서

`scripts/release_flow.py`의 사용법입니다. 스크립트는 저장소를 읽기만 하고 계획을 계산합니다. 결과는 stdout, 로그는 stderr로 나오고 어떤 명령도 파일을 쓰지 않습니다. 저장소와 입력이 같으면 언제나 같은 계획이 나옵니다.

## 준비

- `uv`가 있어야 합니다. 스크립트 머리의 PEP 723 블록에 적힌 의존성(`packaging`, `pydantic`, `regex`, `tomli-w`)을 `uv run --script`가 받아 씁니다. Python 3.11 이상입니다.
- `git`이 있어야 baseline 뒤의 변경과 태그를 읽습니다. git을 쓸 수 없는 저장소에서도 계획은 나오지만 영향 분석을 건너뛰고 종료 코드 3이 됩니다. 커밋이 하나도 없는 저장소에서도 `plan`은 동작하며, 이때 `plan.json`의 `head`는 `null`입니다(계획표의 기준 커밋은 `—`).
- 명세 `release-flow.toml`은 저장소 루트에 둡니다. 없어도 스캔 추정으로 계획을 냅니다.

아래 예시는 저장소 클론의 루트에서 직접 실행하는 형태입니다. 플러그인으로 설치했을 때는 스킬이 같은 스크립트를 `"${CLAUDE_SKILL_DIR}/scripts/release_flow.py"`로 부릅니다.

## 기본 흐름

기존 저장소의 계획은 다음 순서로 만듭니다. 중간 파일(`plan.json`, `levels.json`)은 저장소 밖 임시 디렉터리에 둡니다.

1. `plan`으로 1차 계획을 냅니다. 올림 수준이 정해지지 않은 변경 행은 수준이 비어 있고 근거에 diff 요약이 들어 있습니다(종료 코드 1).
2. 수준이 비어 있는 행마다 `levels.json` 항목을 씁니다. 바뀐 파일 목록은 `plan.json`의 `rows[].changed_files`에서 읽습니다(질문 메시지에는 개수만 있습니다). baseline에 없던 단위의 신규 행은 수준이 비어 있지 않으니 적지 않습니다.
3. `plan --levels`로 최종 계획을 냅니다.
4. `render`로 마크다운 계획표를 만듭니다.
5. 계획표를 보여 주고 사용자 승인을 받습니다.

## 명령

```
release_flow.py [-v] scan     --repo DIR
release_flow.py [-v] validate --spec FILE|-
release_flow.py [-v] plan     --repo DIR [--spec FILE|-] [--levels FILE]
release_flow.py [-v] render   --plan FILE|-
```

| 인자 | 뜻 |
|---|---|
| `--repo DIR` | 저장소 경로. 기본값은 현재 디렉터리입니다. git 저장소의 하위 디렉터리여도 되며, 이때 단위 경로와 변경 파일 경로는 `--repo` 기준으로 계산합니다 |
| `--spec FILE` 또는 `-` | 명세 파일. `-`는 stdin입니다. `validate`에서는 필수이고 `plan`에서는 생략하면 `<repo>/release-flow.toml`이 있을 때만 씁니다 |
| `--levels FILE` | 모델이 작성한 `levels.json`. 있어야 하는 일반 파일이고 `-`는 쓸 수 없습니다 |
| `--plan FILE` 또는 `-` | `plan.json`. `-`는 stdin입니다 |
| `-v` | stderr에 INFO 로그를 남깁니다. 기본은 WARNING입니다 |

`--spec`·`--levels`·`--plan`으로 준 파일이나 stdin이 UTF-8 텍스트가 아니면 종료 코드 2이고 stdout은 비어 있습니다.

### scan

매니페스트 4종에서 단위를 추정해 명세 초안을 TOML으로 냅니다. 저장은 하지 않으므로 필요하면 리다이렉트합니다. 이미 있는 명세를 덮어쓰지 않도록 저장소 밖으로 내보낸 뒤 검토합니다.

```bash
uv run --script release-flow/skills/release-flow/scripts/release_flow.py scan --repo . > "$TMP/release-flow.toml"
```

- 단위 경로는 `.claude-plugin/plugin.json`이면 그 부모 디렉터리이고, 나머지 3종은 파일이 있는 디렉터리입니다. 저장소 루트는 `.`입니다.
- 이름이 `.`으로 시작하는 디렉터리와 `node_modules`, `__pycache__`, `target`, `dist`, `build`는 들어가지 않습니다.
- 한 경로에 버전 키가 있는 매니페스트가 여럿이면 4종 표의 순서로 첫 번째가 정본입니다.
- 버전 키가 있는 매니페스트가 하나도 없는 경로는 단위가 아닙니다. 그 경로는 질문으로 남고, 다른 단위가 있으면 종료 코드 1입니다.
- 출력에는 저작 필드만 있습니다. `version.current`, `version.baseline`, 매니페스트에 적힌 의존, 같은 경로의 미러는 넣지 않습니다. 중첩 미러는 저작 필드라서 출력합니다(다음 항목).
- 단위가 하나도 없으면 출력이 비어 있고 종료 코드 3입니다.

**중첩 매니페스트.** 한 단위 경로 아래에 다른 매니페스트가 있고 둘의 버전이 같으면, `scan`은 안쪽을 단위로 두지 않고 바깥 단위의 미러로 합칩니다. 플러그인과 그 안의 패키지가 같은 버전으로 검나는 일이 많아서, 둘을 단위로 두면 「한 커밋 한 단위」 경고가 나는 것을 막습니다. 합친 미러는 바깥 단위 경로 기준의 상대 경로입니다.

```toml
[[units]]
id = "release-flow"
path = "release-flow"
status = "existing"

[units.version]
file = ".claude-plugin/plugin.json"
key = "version"
mirrors = [
    { file = "skills/release-flow/pyproject.toml", key = "project.version" },
]
```

- 안쪽의 정본이 `plugin.json`이면 합치지 않습니다. 플러그인은 따로 배포·설치하는 단위이고 그 안의 패키지와 버전이 우연히 같을 수 있기 때문입니다.
- 버전이 다르면 합치지 않습니다. 비교는 표기까지 봅니다(`0.1.0`과 `v0.1.0`은 다릅니다). 합치지 않은 둘은 단위로 남고 「한 커밋 한 단위」 경고가 납니다.
- 가장 가까운 상위 단위 하나에만 붙습니다. 3단 중첩이면 중간 것이 접혔을 때 그것이 속한 단위에 이어 붙습니다.
- 저장소 루트(`.`) 단위가 있으면 그 아래 같은 버전의 `plugin.json` 아닌 패키지가 모두 접힙니다. 독립 패키지로 다루려면 버전을 다르게 하거나 명세에 단위로 직접 적습니다.
- 상위 디렉터리가 버전을 읽지 못해 단위가 아니면 그 위의 단위를 봅니다. 합칠 상위 단위가 없으면 단위로 남습니다.
- "버전이 같으면 미러"는 추정입니다. 서로 무관한 중첩 패키지가 우연히 같은 버전일 수 있습니다. 합친 사실은 `-v`를 붙여야 stderr의 정보 로그(`INFO`)로 보입니다.

### validate

명세를 검증하고 `{"errors": [...], "warnings": [...]}`를 JSON으로 냅니다. 항목은 `code`, `loc`, `message`, `severity`입니다. 출력의 한글은 유니코드 이스케이프(`\uXXXX`)로 나옵니다.

```bash
uv run --script release-flow/skills/release-flow/scripts/release_flow.py validate --spec release-flow.toml
```

모르는 키가 있을 때의 예시입니다. 입력은 `[project]`에 `foo = 1`이 있고 단위가 없는 명세입니다(종료 코드 2).

```json
{
  "errors": [
    {
      "code": "schema",
      "loc": "project.foo",
      "message": "Extra inputs are not permitted",
      "severity": "error"
    },
    {
      "code": "schema",
      "loc": "units",
      "message": "Field required",
      "severity": "error"
    }
  ],
  "warnings": []
}
```

| 코드 | 조건 |
|---|---|
| `toml-syntax` | TOML을 읽을 수 없음 |
| `schema-version` | `schema`가 정수 1이 아님 |
| `schema` | 스키마에 맞지 않음(모르는 키, 필수 필드 누락, 잘못된 값) |
| `invalid-id` | id가 `^[a-z0-9][a-z0-9._-]*$`에 맞지 않음 |
| `duplicate-id` | 같은 id가 둘 이상 |
| `duplicate-path` | 정규화한 path가 같음 |
| `unsafe-path` | `path`나 `version.file`이 절대 경로이거나 `..`가 들어 있음 |
| `unsupported-root` | `project.root`가 `.`가 아님 |
| `missing-version-file` | existing 단위에 `version.file`이 없거나 키를 정할 수 없음 |
| `undecided` (경고) | planned 단위에 `version.file`이 없음 |
| `unknown-unit` | `depends_on.unit`이 단위·externals 어느 id도 아님 |
| `self-dependency` | 자기 자신에게 의존 |
| `invalid-range` | 범위 문법이 맞지 않음 |
| `invalid-version` | `initial`·`current`가 PEP 440 버전이 아님 |
| `invalid-pattern` | `implicit_rules.pattern`이 `regex` 패키지(표준 `re`가 아님)로 컴파일되지 않거나 이름 그룹 `unit`이 없음 |
| `invalid-template` | `tag_format`·`commit_scope`에 쓸 수 없는 자리 표시자가 있음. `tag_format`은 `{id}`·`{version}`만, `commit_scope`은 `{id}`만 쓸 수 있고, 서식 지정(`{id:>6}`)이나 변환 지정자(`{id!r}`)가 붙으면 오류. 중괄호가 맞지 않아 읽을 수 없는 템플릿도 오류 |
| `cycle` | 단위 사이에 순환 |

오류가 있으면 2, 순환만 있으면 4, 경고만 있으면 1, 없으면 0입니다.

### plan

의존 그래프·영향·불변식을 계산해 `plan.json`을 냕니다. 명세를 주지 않으면 저장소 루트의 `release-flow.toml`을 쓰고, 그것도 없으면 스캔 추정으로 계획합니다.

```bash
uv run --script release-flow/skills/release-flow/scripts/release_flow.py plan --repo . --levels "$TMP/levels.json" > "$TMP/plan.json"
```

`plan.json`의 윗부분 예시입니다. 단위 `shared`가 minor로 올고, 그것에 의존하는 `work-standards`가 전이 행으로 추가되었습니다.

```json
{
  "schema": 1,
  "mode": "existing",
  "spec_source": "release-flow.toml",
  "head": "929d0f25a133404347ea48f884ba1906d0450fe0",
  "verdict": "warn",
  "rows": [
    {
      "row": 1,
      "id": "shared",
      "path": "shared",
      "kind": "변경",
      "depends_on_rows": [],
      "layer": 1,
      "from": "0.2.2",
      "to": "0.3.0",
      "level": {
        "value": "minor",
        "basis": "estimate",
        "why": "SKILL.md 공개 절차 추가"
      },
      "tag": "shared-v0.3.0",
      "changelog": "shared/CHANGELOG.md",
      "verify": null,
      "changed_files": [
        "skills/x/SKILL.md"
      ],
      "range_updates": []
    },
    {
      "row": 2,
      "id": "work-standards",
      "path": "developer",
      "kind": "전이",
      "depends_on_rows": [1],
      "layer": 2,
      "from": "0.6.0",
      "to": "0.6.1",
      "level": {
        "value": "patch",
        "basis": "fact",
        "why": "shared 0.3.0가 범위 >=0.2.0 <0.3 밖"
      },
      "tag": "work-standards-v0.6.1",
      "changelog": "developer/CHANGELOG.md",
      "verify": null,
      "changed_files": [],
      "range_updates": [
        {"provider": "shared", "range": ">=0.2.0 <0.3", "provider_to": "0.3.0"}
      ]
    }
  ],
  "checks": [
    {
      "name": "provider-first",
      "result": "pass",
      "target": null,
      "detail": "순환이 없습니다"
    },
    {
      "name": "consumer-range",
      "result": "warn",
      "target": "work-standards→shared",
      "detail": "제안 0.3.0가 범위 밖 → 전이"
    },
    {
      "name": "single-source",
      "result": "pass",
      "target": null,
      "detail": "미러 없음"
    },
    {
      "name": "one-commit-one-unit",
      "result": "pass",
      "target": null,
      "detail": "경로가 서로 포함하지 않고 commit_scope에 {id}가 있습니다"
    },
    {
      "name": "changed-same-version",
      "result": "warn",
      "target": "shared",
      "detail": "코드가 바뀌었는데 버전이 그대로"
    }
  ],
  "mismatches": [],
  "unchanged": [],
  "open_questions": [],
  "structure": null,
  "baseline_inferences": []
}
```

(실제 출력에서는 `depends_on_rows`, `changed_files`, `range_updates`의 값도 한 줄에 하나씩 나옵니다. 여기에서는 둘째 행의 배열을 한 줄로 줄여 적었습니다.)

| 키 | 뜻 |
|---|---|
| `mode` | `existing` 또는 `new` |
| `spec_source` | `release-flow.toml`, 명세 경로, `stdin`, `inferred`(스캔 추정), `none`(명세 없음) |
| `verdict` | `pass`, `warn`, `unverified`, `block`. 종료 코드 0·1·3·4에 대응합니다 |
| `rows` | 계획에 오르는 단위의 행. `kind`는 `변경`, `전이`, `신규`입니다 |
| `checks` | 불변식 5개의 결과 |
| `mismatches` | 스캔 추정값과 저작값이 어긋난 필드 |
| `unchanged` | 행이 되지 않은 단위와 이유 |
| `open_questions` | 사람이 결정해야 하거나 확인하지 못한 항목. 항목은 `code`, `unit`, `message`입니다 |
| `structure` | 신규 모드(`mode`가 `new`)일 때만 있는 구조안 |
| `baseline_inferences` | 추정한 baseline 목록(기본값 `[]`, 스키마 1 유지). 항목은 `unit`, `baseline`(태그 또는 전체 sha), `source`(`tag` 또는 `version-commit`), `evidence`입니다. 하나라도 있으면 `verdict`는 최소 `warn`(종료 코드 1)입니다 |

- 행 종류: `변경`은 baseline 뒤에 단위 경로에 바뀐 파일이 있는 것이고, `전이`는 제공자가 올라서 소비자의 의존 범위가 깨진 것이고, `신규`는 `status = "planned"`인 단위이거나 baseline 커밋에 단위 경로 아래 파일이 하나도 없던 기존 단위입니다.
- baseline에 없던 단위의 신규 행은 올리지 않습니다. 현재 버전과 제안 버전이 같고 수준은 `initial [사실]`이며 근거 칸은 `baseline에 없던 단위입니다`입니다. 수준을 정할 일이 없어 `level-needs-*` 질문을 내지 않고, 그 단위가 제공자여도 소비자를 올리는 전이의 시작점이 되지 않습니다. 「변경 후 버전 그대로」 검사는 그 단위를 통과로 처리합니다. 신규 단위를 제공자로 쓰는 소비자의 「소비자 범위」 판정에는 신규 단위의 현재 버전을 제안 버전으로 씁니다. 신규 단위의 현재 버전을 읽지 못했으면(그 단위에 `manifest-unreadable` 질문) 그 제공자를 쓰는 소비자의 「소비자 범위」 항목은 통과 대신 경고가 됩니다.
- 판정은 차단(4) > 확인 못 함(3) > 경고(1) > 통과(0) 순서로 가장 심각한 것 하나입니다.
- 명세나 `levels.json`이 거절되면 종료 코드 2이고 stdout은 비어 있습니다. 이유는 stderr의 로그에 있습니다.
- 순환 의존이 있으면 `verdict`가 `block`이고 `rows`가 비어 있습니다(종료 코드 4). 신규 모드(단위가 모두 `planned`)에서도 같습니다.

`open_questions`의 `code`와 수준은 다음 14개입니다. 경고는 종료 코드 1, 확인 못 함은 종료 코드 3으로 이어집니다.

| 코드 | 수준 | 뜻 |
|---|---|---|
| `level-needs-estimate` | 경고 | 계약과 일치하는 변경 파일이 있는 변경 행의 수준이 비어 있음. 모델이 `levels.json`으로 정함 |
| `level-needs-user` | 경고 | 계약이 없거나 일치 파일이 없는 변경 행의 수준이 비어 있음. 사람이 정함 |
| `estimate-ignored` | 경고 | 계약과 일치하는 변경 파일이 없는 행에 `basis`가 `estimate`인 항목이 와서 무시함 |
| `provider-level-pending` | 경고 | 제공자 수준이 미정이라 소비자 범위 판정을 보류함 |
| `prerelease-bump` | 경고 | 올리려는 버전이 사전 릴리스·dev·local이라 올림 수준을 사람이 정함 |
| `undecided` | 경고 | planned 단위의 `version.file`이 정해지지 않음 |
| `no-spec` | 경고 | `release-flow.toml`이 없어 스캔 추정으로 계획함 |
| `version-key-missing` | 경고 | 발견한 매니페스트에 버전 키가 없어 단위로 보지 않음 |
| `external-version-unknown` | 경고 | `externals.ref`에서 버전을 못 뽑음 |
| `no-baseline` | 확인 못 함 | 저작 `version.baseline`의 rev가 저장소에 없거나, 태그·정본 매니페스트 이력으로 baseline을 추정하지 못함(추정 실패 시 메시지에 이유 포함) |
| `manifest-unreadable` | 확인 못 함 | 단위의 버전 파일이 없거나, 파싱에 실패했거나, 키가 없거나, 버전을 쓸 수 없음. 파싱에 실패한 보조 매니페스트, 읽지 못한 중첩 미러, 저장소 밖을 가리키는 심볼릭 링크도 포함 |
| `git-unavailable` | 확인 못 함 | git을 사용할 수 없어 영향 분석을 하지 않음 |
| `new-mode` | 확인 못 함 | 명세도 매니페스트도 없음 |
| `rule-timeout` | 확인 못 함 | 암묵 규칙(`implicit_rules`)이 시간 상한을 넘겨 그 단위의 남은 파일에 적용하지 못함 |

`provider-level-pending`과 `external-version-unknown`은 위 표에 있는 코드이지만, 지금 `plan`은 이 두 조건을 「소비자 범위」 검사의 경고(`제공자 수준 미정`, `externals.ref에서 버전을 못 뽑았습니다`)로 알리고 `open_questions`에는 싣지 않습니다.

`level-needs-estimate`와 `level-needs-user`의 `message`는 `<단위>의 올림 수준이 정해지지 않았습니다 (변경 파일 N개, 계약 일치 K개)`입니다. 파일 목록은 `message`에 없습니다. 바뀐 파일은 행의 `changed_files`에, 변경 요약은 행의 `level.why`에 있으므로 거기서 읽습니다.

### render

`plan.json`을 마크다운 계획표로 바꿉니다. 같은 `plan.json`이면 출력도 같습니다.

```bash
uv run --script release-flow/skills/release-flow/scripts/release_flow.py render --plan - < "$TMP/plan.json"
```

위 `plan.json`을 렌더한 결과입니다.

```
# 릴리스 계획: release-flow.toml

- 모드: existing     명세: release-flow.toml     기준 커밋: 929d0f25a133404347ea48f884ba1906d0450fe0
- 판정: 경고 2

## 작업 분해
| 행 | 디렉터리 | 할 일 | 의존 행 | 병렬 가능 |
|---|---|---|---|---|
| 1 | shared | 버전 올림·CHANGELOG·태그 | — | 아니오 |
| 2 | developer | 버전 올림·CHANGELOG·태그; 범위 갱신: shared >=0.2.0 <0.3 | 1 | 아니오 |

## 버전
| 행 | 단위 | 종류 | 현재 → 제안 | 수준 | 근거 | 태그 / CHANGELOG |
|---|---|---|---|---|---|---|
| 1 | shared | 변경 | 0.2.2 → 0.3.0 | minor [추정] | SKILL.md 공개 절차 추가 | shared-v0.3.0 / shared/CHANGELOG.md |
| 2 | work-standards | 전이 | 0.6.0 → 0.6.1 | patch [사실] | shared 0.3.0가 범위 >=0.2.0 <0.3 밖 | work-standards-v0.6.1 / developer/CHANGELOG.md |

## 정합성 검사
| 불변식 | 결과 | 대상 | 내용 |
|---|---|---|---|
| 제공자 먼저 | 통과 | — | 순환이 없습니다 |
| 소비자 범위 | 경고 | work-standards→shared | 제안 0.3.0가 범위 밖 → 전이 |
| 버전 정본 한 곳 | 통과 | — | 미러 없음 |
| 한 커밋 한 단위 | 통과 | — | 경로가 서로 포함하지 않고 commit_scope에 {id}가 있습니다 |
| 변경 후 버전 그대로 | 경고 | shared | 코드가 바뀌었는데 버전이 그대로 |

## 불일치 (추정값 ≠ 저작값)
| 단위 | 필드 | 저작값 | 추정값 |
|---|---|---|---|

## 변경 없음
없음

## 열린 질문
없음
```

`baseline_inferences`가 비어 있지 않으면 「불일치 (추정값 ≠ 저작값)」 아래(「변경 없음」 위)에 `## 추정한 baseline` 표(열: `단위 | baseline | 근거`)가 나옵니다. 비어 있으면 절 전체를 생략합니다. `- 판정:` 줄의 경고 수에는 `baseline_inferences` 건수도 더해집니다(추정만 있어도 `경고 N`).

`plan.json`이 형식에 맞지 않으면 종료 코드 2입니다.

## 종료 코드

| 종료 코드 | 뜻 | 할 일 |
|---|---|---|
| `0` | 통과 | 사용자 승인으로 |
| `1` | 경고 있음 | 경고를 보여 주고 승인 요청 |
| `2` | 사용법 오류 | 인자·명세 경로·`levels.json`·`plan.json`을 고침 |
| `3` | 확인 못 함 (git 없음, 매니페스트 파싱 실패, 정규식 규칙 시간 초과) | 해당 단위를 「열린 질문」에 올림 |
| `4` | 차단 (순환 의존, 정본 불일치로 버전을 못 정함) | 명세를 고친 뒤 다시 실행 |

| 명령 | 종료 코드 |
|---|---|
| `scan` | 0 질문 없음 · 1 경고 질문 · 3 단위 없음 |
| `validate` | 0 없음 · 1 경고만 · 2 오류 · 4 순환만 |
| `plan` | 0 · 1 · 3 · 4. 명세나 `levels.json`이 거절되면 2 |
| `render` | 0. `plan.json`이 잘못되었으면 2 |

없는 디렉터리·파일, UTF-8 텍스트가 아닌 입력 파일·stdin, 인자 오류는 2입니다. 잡지 못한 예외와 uv 없음으로 의존성을 못 불러온 경우는 3입니다.

## 구조 명세 (`release-flow.toml`)

저장소 루트에 하나만 둡니다. 주석이 달린 뼈대는 `skills/release-flow/templates/release-flow.toml`에 있습니다. 모르는 키는 오류입니다.

| 키 | 뜻 |
|---|---|
| `schema` | 정수 1 |
| `[project]` `name` | 프로젝트 이름. `root`는 `.`만 지원합니다 |
| `[conventions]` | 저장소 전체 규칙. 기본값은 `version_scheme = "semver"`, `pre_1_0_breaking = "minor"`, `tag_format = "{id}-v{version}"`, `changelog = "CHANGELOG.md"`, `commit_scope = "{id}"`입니다 |
| `[[units]]` `id`, `path` | `id`는 태그·스코프·의존 참조의 논리 이름이고 `path`는 실제 디렉터리입니다. `kind`는 표시용 라벨입니다 |
| `status`, `why` | `status`는 `existing` 또는 `planned`이고 `why`는 단위를 분리한 근거입니다 |
| `[units.version]` | `file`은 버전 정본 파일(path 기준 상대)이고 `key`는 그 안의 버전 키입니다. `initial`은 planned 단위의 초기 버전(기본값 `0.1.0`)이고 `current`, `baseline`, `mirrors`는 선택입니다 |
| `[units.contract]` `public` | 공개 경로 글롭. 이 글롭과 맞는 파일이 바뀌면 수준을 모델이 추정합니다 |
| `[units.check]` `verify` | `plan.json`에 실리는 검증 명령 |
| `[[units.depends_on]]` | `unit`(제공자 id), `range`, `via`(`declared` 또는 `implicit`), `note` |
| `[[externals]]` | 저장소 밖 의존의 `id`와 `ref`. 올림 대상이 아니라 소비자 범위 검사에만 쓰며, 버전은 `ref` 끝의 `-v<버전>`에서 읽습니다 |
| `[[implicit_rules]]` | `name`, `files`(글롭), `pattern`. 이름 그룹 `unit`이 다른 단위의 id이면 의존으로 더합니다 |

### 단위와 버전 정본

버전 정본으로 읽는 매니페스트 4종입니다. 이 순서가 한 디렉터리에 여럿 있을 때의 정본 우선순위입니다.

| 매니페스트 | 버전 키 |
|---|---|
| `.claude-plugin/plugin.json` | `version` |
| `package.json` | `version` |
| `pyproject.toml` | `project.version` |
| `Cargo.toml` | `package.version` |

- `version.file`에 4종 중 하나를 적으면 `key`는 생략할 수 있습니다.
- 4종 밖의 버전 파일은 `version.file`과 `key`를 직접 적입니다. 스크립트가 읽는 것은 `.json`과 `.toml`뿐입니다.
- 한 단위 경로에 정본 밖의 매니페스트에도 버전 키가 있으면 미러로 봅니다. 미러 값이 정본과 다르면 「버전 정본 한 곳」이 차단(종료 코드 4)입니다.
- 미러의 주인은 둘입니다. 같은 경로의 미러는 스캔이 다시 계산하므로 명세에 적어도 스캔이 버립니다. 경로에 `/`가 든 중첩 미러(`skills/x/pyproject.toml`처럼 단위 경로 아래의 매니페스트)는 저작값입니다. `scan`이 같은 버전의 중첩 매니페스트를 발견해 미러로 만들어 출력하고, `plan`은 명세에 적힌 중첩 미러를 그대로 두고 값을 읽습니다. 읽지 못하면 `manifest-unreadable` 질문입니다.
- 버전은 PEP 440으로 읽습니다. `1.0.0-rc.1`은 `1.0.0rc1`로 정규화됩니다.

### 의존과 범위 문법

**플러그인 사이의 의존은 직접 적습니다.** 스캔이 읽는 선언 의존은 `package.json`, `pyproject.toml`, `Cargo.toml`에 적힌 것뿐입니다. `plugin.json`에는 의존을 적는 필드가 없어 플러그인 사이의 의존은 스캔되지 않습니다. 플러그인이 다른 플러그인을 쓰면 명세의 `[[units.depends_on]]`에 직접 적습니다. `via`는 필수이고 직접 적은 항목은 `implicit`입니다. 적으면 「소비자 범위」 검사와 전이 계산에 쓰입니다.

```toml
[[units]]
id   = "review-packet"
path = "shared"

  [units.version]
  file = ".claude-plugin/plugin.json"
  key  = "version"

[[units]]
id   = "dev-workflow"
path = "developer"

  [units.version]
  file = ".claude-plugin/plugin.json"
  key  = "version"

  # plugin.json에는 의존을 적는 필드가 없어 스캔되지 않으므로 직접 적습니다.
  [[units.depends_on]]
  unit  = "review-packet"
  range = ">=0.1.0 <0.2"
  via   = "implicit"
  note  = "dev-workflow ⑧-1이 review-packet 스킬을 참조"
```

의존 범위(`depends_on.range`)는 PEP 440 지정자 집합입니다. 편의를 위해 두 가지를 정규화해 받습니다. 연산자 뒤의 공백을 지우고, 쉼표와 공백으로 나눈 조각을 쉼표로 다시 잇습니다. `>= 0.2.0, < 0.3`은 `>=0.2.0,<0.3`이 됩니다. `~0.1.3`처럼 `~`로 시작하는 조각은 `~=0.1.3`으로 바꿉니다. 빈 범위는 읽을 수 없는 범위입니다.

npm의 `^0.2.0`, `workspace:*`, Cargo의 `"0.2"`는 PEP 440 범위가 아니어서 해석하지 못합니다. 명세의 `depends_on.range`에 직접 쓰면 `invalid-range` 오류(종료 코드 2)로 거절합니다. 매니페스트에서 읽은 선언 의존 범위라면 계획의 「소비자 범위」 검사가 "범위 해석 불가" 경고로만 알리고 전이 계산에서는 건너뜁니다. 범위는 신규 프로젝트에서 묻지 않고 초기 버전으로 계산한 기본값(`0.1.0`이면 `>=0.1.0 <0.2`)을 씁니다.

### 글롭 규칙

`contract.public`과 `implicit_rules.files`의 글롭 패턴은 단위 디렉터리 기준 상대 경로에 대소문자를 구분해 비교합니다. `*`은 `/`도 맞춥니다. 그래서 `skills/*/SKILL.md`는 `skills/x/SKILL.md`에 맞습니다. `**/`로 시작하는 패턴은 그 부분을 떼고도 비교하므로 `**/*.md`는 모든 하위 디렉터리의 `.md` 파일에 맞습니다.

- `contract.public`에 맞는 파일이 바뀐 변경 행은 모델이 수준을 추정할 수 있습니다. 맞는 파일이 없으면 사람이 고릅니다.
- `implicit_rules`는 옵트인입니다. 각 단위 경로 아래에서 `files` 글롭에 맞는 파일(1 MiB까지)을 읽고 `pattern`을 찾습니다. 캡처한 `unit`이 다른 단위의 id이고 그 의존 항목이 아직 없으면 의존으로 더합니다.

### 암묵 규칙의 정규식과 시간 상한

`implicit_rules[].pattern`은 표준 `re`가 아니라 `regex` 패키지로 컴파일하고 실행합니다. `validate`의 `invalid-pattern`도 같은 엔진으로 검사하므로 `re`에서는 컴파일되지 않는 패턴도 통과할 수 있습니다. 명세의 패턴은 신뢰하지 않은 입력이고 저장소에서 읽은 파일에 그대로 돌리므로, 규칙과 파일 쌍 하나마다 2초 상한을 둡니다(ReDoS 방어).

- 규칙 하나가 파일 하나를 2초 안에 다 검사하지 못하면 그 단위에서는 그 규칙을 남은 파일에 적용하지 않습니다. 시간을 넘기며 기다리는 것은 그 단위·규칙에서 한 번뿐입니다. 다른 규칙과 다른 단위는 계속 처리합니다.
- 시간을 넘기기 전에 찾은 의존은 그대로 둡니다.
- 「열린 질문」에 `rule-timeout`(확인 못 함)을 올리므로 종료 코드 3입니다. `unit`는 그 단위의 id이고 `message`에 규칙 이름과 파일 경로가 있습니다.
- `validate`는 패턴의 문법과 `unit` 그룹만 보므로 위험한 패턴도 통과합니다. 시간 초과는 `plan`에서만 드러납니다.
- `rule-timeout`이 나오면 규칙의 패턴을 단순하게 고치거나 규칙을 줄인 뒤 다시 실행합니다.

### 스캔이 다시 계산하는 필드

`plan`은 명세와 저장소를 합칩니다. 필드의 종류가 주인을 정합니다.

| 주인 | 필드 | 다시 계산할 때 |
|---|---|---|
| 스캔(추정) | `version.current`, `version.baseline`, 같은 경로의 `version.mirrors`, 매니페스트에 선언된 `depends_on`(`via = "declared"`) | 값을 덮어씁니다(`version.baseline`은 아래 순서를 따름) |
| 저작(사람) | `id`, `path`, `kind`, `why`, `version.file`, `version.key`, 경로에 `/`가 든 `version.mirrors`(중첩 미러), `contract`, `check`, `via = "implicit"`인 `depends_on`, `implicit_rules`, `conventions` | 건드리지 않습니다. 중첩 미러는 값을 읽어 정본과 비교합니다 |

- 추정값과 저작값이 어긋나면 덮어쓰지 않고 계획의 「불일치」에 실습니다. 대상은 `version.current`, `version.baseline`, `depends_on.range`입니다.
- `baseline`은 세 단계 순서로 정합니다(앞 단계가 값을 내면 다음은 보지 않고, `git`을 쓸 수 없으면 저작값을 유지합니다).
  1. **현재 버전 태그**: `conventions.tag_format`에 단위 `id`와 현재 버전을 넣은 태그(기본 `{id}-v{version}`)가 저장소에 있으면 그 태그입니다.
  2. **존재하는 저작 baseline**: 명세의 `version.baseline`이 적혀 있고 그 rev가 저장소에 있으면 그 값을 씁니다.
  3. **추정**(저작 `version.baseline`이 비어 있을 때만):
     - **최근 태그**(`source`: `tag`): 이 단위의 `tag_format`에 맞는 태그 중 PEP 440 정규형(`str(Version(v)) == v`)이고 현재 버전 이하인 가장 높은 버전 태그를 고릅니다(같은 버전이 둘이면 태그 문자열 오름차순 마지막).
     - **버전을 정한 커밋**(`source`: `version-commit`): 맞는 태그가 없으면 정본 매니페스트(`version.file`)를 건드린 커밋을 새것부터 최대 100개 읽어, 현재 버전과 같은 동안 이어지다 처음 달라지는 직전 커밋을 고릅니다. 이력이 100개 미만으로 끝까지 같고 얕은 저장소가 아니면 가장 오래된 커밋(단위 도입 커밋)입니다.
- **추정 baseline은 사실이 아닙니다.** 명세(`release-flow.toml`, `scan` 출력)에는 쓰지 않고, `plan.json`의 `baseline_inferences`(`unit`, `baseline`, `source`, `evidence`)와 `render`의 「추정한 baseline」 표로만 드러냅니다. 추정이 하나라도 있으면 `verdict`는 최소 `warn`(종료 코드 1)이며 `pass`(0)가 되지 않습니다(추정 때문에 `unverified`나 `block`이 되지는 않습니다). 사용자가 근거를 확인해 추정을 받아들이려면 `release-flow.toml`의 `version.baseline`에 직접 적습니다(2단계 저작값으로 처리되어 다음 실행부터 추정 표시가 사라집니다).
- **추정하지 않는 경우**에는 `no-baseline` 질문(확인 못 함, 종료 코드 3)을 남깁니다.
  - 저작 `version.baseline`이 적혀 있는데 가리키는 rev가 저장소에 없음(사용자 오류를 가리지 않으려고 추정하지 않으며 기본 `no-baseline` 메시지만 냄).
  - 정본 매니페스트나 커밋 이력이 없음, 가장 새 커밋의 버전이 이미 현재 버전과 다름(미커밋 올림), 이력 중 매니페스트를 읽지 못하거나 쓸 수 없는 형식인 커밋을 만남(파싱 실패·본문 1 MiB 초과·PEP 440 비형식·네 자리 이상), 이력이 100개 이상 모두 현재 버전과 같음(100개를 넘어 이어짐), 얕은 저장소에서 이력 끝에 닿음. 이때 `no-baseline` 메시지에는 `(태그가 없고 버전을 정한 커밋도 찾지 못했습니다: <이유>)`가 붙습니다.
- `status = "planned"`인 단위의 경로에서 매니페스트를 발견하면 `existing`으로 바꾸고 추정 필드를 채웁니다.

## levels.json

모델이 쓰는 유일한 입력입니다. 변경 행마다 올림 수준과 근거를 적습니다.

```json
{
  "schema": 1,
  "levels": {
    "shared": {"value": "minor", "basis": "estimate", "why": "SKILL.md 공개 절차 추가"}
  }
}
```

| 필드 | 뜻 |
|---|---|
| `value` | `major`, `minor`, `patch` |
| `basis` | `estimate`(모델이 diff 요약으로 추정) 또는 `user`(사람이 고름). 계획표에 `[추정]`, `[사용자]`로 표시됩니다 |
| `why` | 근거. 빈 문자열은 쓸 수 없습니다 |

| 경우 | 처리 |
|---|---|
| 항목의 id가 수준 미정인 「변경」 행이 아님(없는 id, 전이·신규 행, 이미 올린 행) | 오류, 종료 코드 2. 신규 행 가운데 baseline에 없던 단위는 `levels.json 항목이 baseline에 없던 단위입니다`로 따로 알립니다 |
| 계약과 일치하는 파일이 있는 변경 행 | `basis`와 무관하게 적용 |
| 계약이 없거나 일치 파일이 없는 변경 행 | `basis`가 `user`일 때만 적용. `estimate`는 무시하고 경고로 남김 |
| `schema`가 1이 아니거나 모르는 키가 있음 | 형식 오류, 종료 코드 2 |

올림 규칙은 다음과 같습니다. major는 major가 0이고 `pre_1_0_breaking`이 `minor`이면 `0.(m+1).0`, 아니면 `(M+1).0.0`입니다. minor는 `M.(m+1).0`, patch는 `M.m.(p+1)`입니다. 사전 릴리스·dev·local 버전은 올리지 않고 사람이 정합니다(경고).

## 계획표 읽는 법

- **작업 분해**: `행 | 디렉터리 | 할 일 | 의존 행 | 병렬 가능`. 같은 층에 다른 행이 있으면 병렬 가능이 `예`입니다. 행 번호는 층, id 순서로 매깁니다. 신규 행의 할 일은 둘입니다. `planned` 단위는 `신규(생성은 2차)·초기 버전 <초기 버전>`이고, baseline에 없던 단위는 `baseline에 없던 단위·올리지 않음(현재 <현재 버전>)`입니다(현재 버전을 읽지 못했으면 `<현재 버전>` 자리는 `—`입니다).
- **버전**: `행 | 단위 | 종류 | 현재 → 제안 | 수준 | 근거 | 태그 / CHANGELOG`. 수준은 `<수준 또는 미정> [사실|추정|사용자]`입니다. `planned` 단위의 신규 행은 `→ 0.1.0`처럼 제안만 있습니다. baseline에 없던 단위의 신규 행은 올리지 않으므로 `0.1.0 → 0.1.0`처럼 둘이 같고 수준은 `initial [사실]`입니다.
- **정합성 검사**: 불변식 5개(제공자 먼저, 소비자 범위, 버전 정본 한 곳, 한 커밋 한 단위, 변경 후 버전 그대로)의 결과가 `통과`, `경고`, `차단`, `확인 못 함`으로 나옵니다.
- **추정한 baseline**: `단위 | baseline | 근거`. baseline을 추정한 단위가 있을 때만 「불일치」 아래에 나옵니다(없으면 절 전체를 생략합니다). 추정은 사실이 아니므로 근거를 확인하고, 받아들이려면 `release-flow.toml`의 `version.baseline`에 직접 적습니다.
- **불일치, 변경 없음, 열린 질문**: 비어 있으면 `없음`입니다. 내용이 있으면 그대로 사용자에게 보여 주고 요약으로 대체하지 않습니다.
- **구조안**: 신규 계획(`mode`가 `new`)일 때만 계획표 위에 붙습니다. 단위 표, 의존 방향 표, 미정 항목으로 이루어집니다.

## 한계

- 1차는 계획 출력까지입니다. 파일 생성, 버전 올림, 커밋, 태그, 푸시는 하지 않습니다. 계획표의 태그는 붙일 이름의 제안일 뿐입니다. 유일한 예외는 신규 모드의 `release-flow.toml` 한 파일입니다.
- 저장소에서 파일을 읽을 때 심볼릭 링크 따라 해석한 실제 경로가 저장소 밖이면 읽지 않습니다. 저장소 안을 가리키는 링크는 읽습니다. 저장소 밖을 가리키는 파일은 없는 파일과 같게 다룹니다. 단위의 정본이나 중첩 미러라면 `manifest-unreadable` 질문(확인 못 함, 종료 코드 3)이고, `scan`이 발견한 경로라면 버전 키를 읽은 매니페스트가 없어 `version-key-missing` 질문으로 남습니다. 링크된 매니페스트·문서의 내용이 값·의존·질문으로 새어 나가지 않습니다.
- 플러그인 사이의 의존은 스캔되지 않습니다. `plugin.json`에 의존을 적는 필드가 없기 때문입니다. 명세의 `[[units.depends_on]]`에 직접 적습니다(「의존과 범위 문법」 참고).
- "버전이 같으면 중첩 매니페스트를 미러로"는 추정입니다. 서로 무관한 중첩 패키지가 우연히 같은 버전이면 합쳐집니다. 독립 패키지로 다루려면 버전을 다르게 하거나 명세에 단위로 직접 적습니다.
- 계획을 확정하는 것은 사람입니다. 종료 코드 0과 1만 승인을 요청하고 2·3·4는 원인을 먼저 해결합니다.
