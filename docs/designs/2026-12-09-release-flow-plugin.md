# 설계서: release-flow 플러그인 1차 (계획 출력, 읽기 전용)

## 목표와 범위
- 목표: 저장소 루트에 독립 플러그인 `release-flow/`를 새로 만듭니다. 이 스킬은 여러 디렉터리(단위)로 된 저장소에서 구조 명세(`release-flow.toml`)나 매니페스트 스캔 결과를 입력으로 받아 의존 그래프, 영향, 불변식 5개를 계산합니다. 결과는 `plan.json`(정본)과 마크다운 계획표입니다. CLI 서브커맨드는 `scan`/`validate`/`plan`/`render` 네 개이고, 진입점은 PEP 723 헤더를 단 `uv run --script` 스크립트 하나입니다.
- 계약의 정본은 승인된 설계 문서 4개입니다(`docs/plans/2026-12-09-release-flow-{schema,plan-format,new-mode,skill-layout}.md`). 이 설계서는 그 문서들이 비워 둔 기계 계약(시그니처, 모델 필드, 판정 규칙)만 채웁니다. 문서와 다르게 확장한 부분은 「열린 질문」 Q1·Q4에 모아 두었습니다.
- 범위 밖
  - 파일·디렉터리 생성, 버전 올림, 커밋, 태그, 푸시 (2차). 스크립트는 저장소에 아무것도 쓰지 않습니다. 모든 출력은 stdout으로만 냅니다(`--out` 옵션 없음).
  - 신규 모드의 `release-flow.toml` 저장은 스크립트가 하지 않습니다. 7단계 승인 뒤 메인 대화가 Write로 씁니다(D13).
  - tomlkit 편집, mermaid 의존 다이어그램, npm `^`·Cargo 맨 버전 범위 해석, `.json`·`.toml` 밖의 버전 파일 (2차 또는 열린 질문).
  - `docs/plans/` 설계 문서 개정 (Q4).

## 작업 분해

| 행 | 디렉터리 | 할 일 | 의존 행 | 병렬 가능 |
|---|---|---|---|---|
| 1 | release-flow/skills/release-flow/scripts/rf | 확인 절차 S1~S5. `__init__.py`, `errors.py`, `report.py`, `versions.py`, `spec.py`, `manifests.py`와 각 테스트 | — | 아니오 (첫 행) |
| 2 | release-flow/skills/release-flow/scripts/rf | `gitq.py`, `scan.py`와 테스트, 테스트 도우미 `tests/gitrepo.py` | 1 | 예 (3과 병렬, 별도 작업 트리일 때) |
| 3 | release-flow/skills/release-flow/scripts/rf | `graph.py`와 테스트 | 1 | 예 (2와 병렬, 별도 작업 트리일 때) |
| 4 | release-flow/skills/release-flow/scripts/rf | `impact.py`, `checks.py`와 테스트 | 2, 3 | 아니오 |
| 5 | release-flow/skills/release-flow/scripts | `rf/plan.py`, `rf/render.py`, `release_flow.py`(PEP 723), `release_flow.py.lock`과 테스트 | 4 | 아니오 |
| 6 | release-flow (scripts·tests·pyproject 제외) | `.claude-plugin/plugin.json`, `LICENSE`, `README.md`, `MANUAL.md`, `skills/release-flow/SKILL.md`, `references/new-mode.md`, `templates/release-flow.toml` | 5 | 아니오 |
| 7 | 저장소 루트 (파일 2개) | `.claude-plugin/marketplace.json` 등록, 루트 `README.md`(영문·한국어 표와 설치 명령) | 6 | 아니오 |

**행별 파일 경계.** 행 1~5는 같은 디렉터리를 쓰므로 파일 단위로 나눕니다. 모든 경로의 기준은 `release-flow/skills/release-flow/`입니다.

| 행 | 만드는 파일 (이 목록 밖은 쓰지 않음) |
|---|---|
| 1 | `scripts/rf/__init__.py`(비어 있음), `scripts/rf/errors.py`, `scripts/rf/report.py`, `scripts/rf/versions.py`, `scripts/rf/spec.py`, `scripts/rf/manifests.py`, `tests/test_versions.py`, `tests/test_spec.py`, `tests/test_manifests.py` |
| 2 | `scripts/rf/gitq.py`, `scripts/rf/scan.py`, `tests/gitrepo.py`, `tests/test_gitq.py`, `tests/test_scan.py` |
| 3 | `scripts/rf/graph.py`, `tests/test_graph.py` |
| 4 | `scripts/rf/impact.py`, `scripts/rf/checks.py`, `tests/test_impact.py`, `tests/test_checks.py` |
| 5 | `scripts/rf/plan.py`, `scripts/rf/render.py`, `scripts/release_flow.py`, `scripts/release_flow.py.lock`, `tests/test_plan.py`, `tests/test_render.py`, `tests/test_cli.py`, `tests/fixtures/**` |

- `pyproject.toml`, `uv.lock`, `.gitignore`는 ④-1이 만듭니다(「의존성 변경」). 어느 행도 고치지 않습니다.
- 행 verify는 모든 행이 같은 명령입니다: `verify.sh release-flow/skills/release-flow`. `pyproject.toml`과 `uv.lock`이 있으므로 verify는 `uv run --frozen`으로 ruff format, ruff check, mypy(`[tool.mypy]`가 있음), pytest를 돌립니다. 행 2와 3을 병렬로 돌리려면 각자 다른 작업 트리에서 돌려야 합니다. 같은 트리에서 돌리면 서로의 RED 테스트가 verify를 막습니다.

**행 1의 첫 작업: 확인 절차.** 저장소 밖 scratch 디렉터리에서 최소 스크립트로 돌리고, 결과를 행 1 보고서에 표로 남깁니다. S1이나 S4가 하나라도 기대와 다르면 우회하지 말고 멈춘 뒤 메인 대화에 보고합니다. 설계를 고쳐야 합니다.

| # | 확인할 것 (조사에서 「확인 못 함」·`[추정]`이던 항목) | 기대 | 실패 시 |
|---|---|---|---|
| S1 | `uv run --with packaging==26.4`에서 `SpecifierSet(">=0.2.0,<0.3").contains("0.3.0rc1", prereleases=False)`, `.contains("0.2.5", prereleases=False)`, `SpecifierSet(">=2.0.0a1").contains("2.0.0a1", prereleases=True)`, `SpecifierSet("~=0.1.3")`의 0.1.9·0.2.0 판정, `">=0.2.0 <0.3"`·`"~0.1.3"`·`"^0.2.0"`의 InvalidSpecifier, `Version("1.0.0-rc.1")==Version("1.0.0rc1")`, `Version("1.0.0+build.5").public=="1.0.0"` | False, True, True, True/False, 셋 다 예외, True, True | 멈춤 |
| S2 | pydantic 2.14.4: `Field(alias="from")`로 JSON 키 `from`을 읽고 쓰는 왕복, `ValidationError.errors()` 항목에 `loc`·`msg`가 있는지 | 둘 다 됨 | alias가 안 되면 `plan.py`의 직렬화·역직렬화 함수에서 키 이름을 직접 바꿉니다(JSON 계약은 그대로). `errors()`가 안 되면 `loc=""`, `message=str(exc)` |
| S3 | `uv lock --script x.py`가 `x.py.lock`을 만들고, 그 뒤에도 `uv run --script x.py`가 도는지 | 됨 | 잠금 파일 없이 진행하고 Q9로 보고 |
| S4 | 상위 디렉터리에 의존성 없는 `pyproject.toml`이 있는 상태에서 `uv run --script scripts/x.py`가 PEP 723 헤더의 의존성(`tomli-w==1.2.0`)으로 돌고, `sys.path.insert(0, 스크립트 디렉터리)` 뒤 형제 패키지 `rf`를 import하는지 | 됨 | 멈춤 |
| S5 | `uv run --python 3.11`이 가능하면 graphlib `CycleError.args[1]`이 닫힌 노드 목록인지 | 됨 | 3.11을 쓸 수 없으면 기록만 합니다(3.12.7 시험 결과와 3.11 문서가 근거) |

### 스킬 목록: release-flow/skills/release-flow/scripts/rf (행 1~4)
- 근거: `release-flow/skills/release-flow/pyproject.toml`(④-1에서 계약 C0 내용으로 새로 만듦) — `[project].dependencies` = packaging, pydantic, tomli-w. `scripts/release_flow.py`의 PEP 723 헤더에도 같은 세 의존성이 들어갑니다. fastapi, mcp, fastmcp는 없습니다.
- 불러올 스킬:
  - work-standards:backend-principles (Python 프로세스. 「예외: CLI」 열을 따릅니다. stdout은 결과, stderr는 로그, 종료 코드로 성공·실패 구분, 재시도·헬스체크 없음)
  - work-standards:python-standards
  - work-standards:code-principles (항상)
- 판별 불가 항목:
  - 설계 시점에는 매니페스트가 없습니다. ④-1이 만든 뒤에야 근거가 성립합니다.
  - 충돌 하나: python-standards는 `src/<패키지>/` 레이아웃을 요구하지만, 승인된 layout 문서(D17~D19)는 플러그인 스킬 구조 `scripts/rf/`로 고정했습니다. 이 설계는 layout 문서를 따르고 `pyproject` 설정(`pythonpath`, `mypy_path`)으로 import를 맞춥니다. 보고서에 이 충돌을 기록합니다.

### 스킬 목록: release-flow/skills/release-flow/scripts (행 5)
- 근거: 위와 같은 매니페스트와 PEP 723 헤더
- 불러올 스킬:
  - work-standards:backend-principles (CLI 예외)
  - work-standards:python-standards
  - work-standards:code-principles
- 판별 불가 항목: 위와 같음

### 스킬 목록: release-flow (행 6)
- 근거: 매니페스트 없음. 이 행은 문서와 플러그인 메타데이터(JSON·TOML·Markdown)만 다룹니다.
- 불러올 스킬:
  - work-standards:repo-docs
  - work-standards:code-principles
- 판별 불가 항목: 코드 스택이 아니므로 계층 스킬이 없습니다(설계자 결정). `templates/release-flow.toml`은 행 5의 `validate`로 검사합니다.

### 스킬 목록: 저장소 루트 (행 7)
- 근거: 매니페스트 없음. `.claude-plugin/marketplace.json`과 `README.md`만 다룹니다.
- 불러올 스킬:
  - work-standards:repo-docs
  - work-standards:code-principles
- 판별 불가 항목: 행 6과 같음

## 계약

### C0. 개발 프로젝트 매니페스트 (④-1이 만듦)

```toml
# release-flow/skills/release-flow/pyproject.toml
# 설치하지 않는 개발·테스트 전용 프로젝트. build-system 없음.
[project]
name = "release-flow-dev"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = ["packaging>=26.4,<27", "pydantic>=2.14.4,<3", "tomli-w>=1.2.0,<2"]

[dependency-groups]
dev = ["pytest==9.2.0", "ruff==0.17.6", "mypy==2.4.1"]

[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["scripts", "tests"]

[tool.ruff]
target-version = "py311"
line-length = 100

[tool.mypy]
strict = true
python_version = "3.11"
mypy_path = "scripts"
explicit_package_bases = true
```

- `.gitignore`(같은 디렉터리)에는 `.venv/`, `.ruff_cache/`, `.mypy_cache/`를 넣습니다.
- 버전 범위가 두 곳에 있으므로 어긋나지 않게 고정합니다. `[project].dependencies` 문자열 목록과 `release_flow.py` PEP 723 `dependencies` 목록은 **문자열 그대로 같아야** 합니다(행 5 인수 조건).

### C1. 실행과 import

- 실행: `uv run --script "${CLAUDE_SKILL_DIR}/scripts/release_flow.py" [-v] <scan|validate|plan|render> ...`
- `release_flow.py`의 맨 앞은 아래 형식입니다.
  ```
  #!/usr/bin/env -S uv run --script
  # /// script
  # requires-python = ">=3.11"
  # dependencies = ["packaging>=26.4,<27", "pydantic>=2.14.4,<3", "tomli-w>=1.2.0,<2"]
  # ///
  ```
- `release_flow.py`는 다른 import보다 먼저 자기 디렉터리를 `sys.path[0]`에 넣고 `from rf import ...`를 씁니다. `uv run --script`가 스크립트 디렉터리를 경로에 넣어 주는지는 `[추정]`이라 거기에 기대지 않습니다.
- 서드파티 import가 `ImportError`를 내면 stderr에 `"의존성이 없습니다. uv run --script로 실행하세요"`를 쓰고 종료 코드 3으로 끝냅니다.
- `rf/__init__.py`는 비워 둡니다. 모듈끼리는 `from rf import spec`처럼 절대 경로로 import합니다. `rf`는 한 도메인이라 내부 모듈 사이의 직접 import를 허용합니다. 바깥에서 쓰는 쪽은 `release_flow.py` 하나입니다.

### C2. 에러 (`rf/errors.py`, 행 1)

```python
class ReleaseFlowError(Exception): ...                 # 기반
class SpecError(ReleaseFlowError):                     # 명세 파싱·검증 실패 → 종료 2
    issues: list[ValidationIssue]
class LevelsError(ReleaseFlowError): ...               # levels.json 규칙 위반 → 종료 2
class VersionFormatError(ReleaseFlowError): ...        # PEP 440으로 못 읽음
class RangeSyntaxError(ReleaseFlowError): ...          # 정규화 뒤에도 SpecifierSet이 못 읽음
class PrereleaseBumpError(ReleaseFlowError): ...       # pre·dev·local 세그먼트가 있는 버전의 올림
class ManifestParseError(ReleaseFlowError): ...        # JSON·TOML 파싱 실패, 지원하지 않는 형식
class GitError(ReleaseFlowError): ...                  # git 명령 실패, 잘못된 rev
class GitUnavailableError(GitError): ...               # git 실행 파일 없음, 저장소 아님
class CycleFoundError(ReleaseFlowError):
    nodes: tuple[str, ...]                             # 닫지 않은 순환 노드. 가장 작은 id부터 회전
```

### C3. 보고 공용 모델 (`rf/report.py`, 행 1)

plan.json에 그대로 실리는 잎 모델들입니다. 여러 행이 만들어 내므로 첫 행에서 고정합니다. 모든 pydantic 모델은 `model_config = ConfigDict(extra="forbid")`입니다.

```python
Severity = Literal["warn", "unverified"]
QuestionCode = Literal[
  "level-needs-estimate",     # warn  변경 행, 계약 일치 있음, 수준 미정 → 모델이 levels.json으로
  "level-needs-user",         # warn  변경 행, 계약 없음 또는 일치 파일 없음 → 사람이 고름 (D8)
  "estimate-ignored",         # warn  계약 불일치 행에 basis=estimate가 와서 무시함 (D8)
  "provider-level-pending",   # warn  제공자 수준 미정이라 소비자 범위 판정 보류
  "prerelease-bump",          # warn  사전 릴리스·local 버전은 사람이 올림 수준을 정함
  "undecided",                # warn  planned 단위의 version.file 미정
  "no-spec",                  # warn  명세 없음, 스캔 추정으로 계획함
  "version-key-missing",      # warn  발견한 매니페스트에 버전 키가 없어 단위로 보지 않음
  "external-version-unknown", # warn  externals.ref에서 버전을 못 뽑음
  "no-baseline",              # unverified  baseline이 없거나 rev가 없음
  "manifest-unreadable",      # unverified  명세 단위의 버전 파일이 없거나, 파싱 실패이거나, 키가 없음
  "git-unavailable",          # unverified
  "new-mode",                 # unverified  명세도 매니페스트도 없음
]
SEVERITY: Mapping[QuestionCode, Severity]   # 위 주석대로 고정

class OpenQuestion(BaseModel):
    code: QuestionCode
    unit: str | None = None
    message: str                     # 사람이 읽는 문장. 테스트는 code와 unit으로 대조

class Mismatch(BaseModel):           # 추정값 ≠ 저작값
    unit: str
    field: Literal["version.current", "version.baseline", "depends_on.range"]
    authored: str
    scanned: str

CheckName = Literal["provider-first", "consumer-range", "single-source",
                    "one-commit-one-unit", "changed-same-version"]

class CheckResult(BaseModel):
    name: CheckName
    result: Literal["pass", "warn", "block", "unverified"]
    target: str | None = None        # 단위 id, "소비자→제공자", "a, b" 등
    detail: str

class ValidationIssue(BaseModel):
    code: str                        # C5의 코드 목록
    loc: str                         # 예: "units[2].depends_on[0].range"
    message: str
    severity: Literal["error", "warning"]
```

### C4. 버전·범위 (`rf/versions.py`, 행 1)

공개 API는 문자열만 받고 돌려줍니다. packaging 타입은 밖으로 내보내지 않습니다.

```python
Level = Literal["major", "minor", "patch"]

def canonical(text: str) -> str
    # str(Version(text)). "v1.2.3"→"1.2.3", "1.0.0-rc.1"→"1.0.0rc1". 실패 시 VersionFormatError
def normalize_range(text: str) -> str
    # 1) 연산자 뒤 공백 제거: r"(>=|<=|==|!=|~=|>|<|~)\s+" → 연산자
    # 2) 쉼표·공백으로 토큰 분리, 빈 토큰 제거
    # 3) "~"로 시작하고 "~="가 아닌 토큰은 "~=" + 나머지
    # 4) ","로 이음.  ">=0.2.0 <0.3"→">=0.2.0,<0.3", "~0.1.3"→"~=0.1.3"
def check_range_syntax(text: str) -> None          # 정규화 뒤 SpecifierSet 실패나 빈 문자열이면 RangeSyntaxError
def range_contains(range_text: str, version_text: str) -> bool
    # 정규화 → SpecifierSet. 버전은 공개 부분(local 세그먼트 제거)으로 비교.
    # prereleases 인자는 항상 명시합니다:
    #   allow = 범위 안 지정자 버전 중 하나라도 사전 릴리스면 True, 아니면 False
    #   contains(v, prereleases=allow)
def bump(version_text: str, level: Level, pre_1_0_breaking: Literal["minor", "major"]) -> str
    # release를 3자리로 채움(4자리 이상이면 VersionFormatError). pre·dev·local이 있으면 PrereleaseBumpError
    # major: major==0이고 pre_1_0_breaking=="minor"이면 0.(m+1).0, 아니면 (M+1).0.0
    # minor: M.(m+1).0,  patch: M.m.(p+1).  출력은 "X.Y.Z"
def level_between(old: str, new: str) -> Level | None
    # 공개 release 3자리 비교. 처음 다른 자리가 major/minor/patch. new <= old이면 None
def default_range(initial: str) -> str
    # major>0: ">=X.Y.Z <X+1",  major==0: ">=0.Y.Z <0.(Y+1)".  "0.1.0"→">=0.1.0 <0.2"
```

### C5. 명세 (`rf/spec.py`, 행 1)

필드는 스키마 문서 §3과 같습니다. 모든 모델은 `extra="forbid"`이고, 선택 필드는 `= None`을 명시합니다.

```python
class Project(BaseModel):     name: str; root: str = "."
class Conventions(BaseModel):
    version_scheme: Literal["semver"] = "semver"
    pre_1_0_breaking: Literal["minor", "major"] = "minor"
    tag_format: str = "{id}-v{version}"
    changelog: str = "CHANGELOG.md"
    commit_scope: str = "{id}"
class FileKey(BaseModel):     file: str; key: str
class VersionSpec(BaseModel):
    file: str | None = None; key: str | None = None; initial: str | None = None
    current: str | None = None; baseline: str | None = None; mirrors: list[FileKey] = []
class Contract(BaseModel):    public: list[str]
class Check(BaseModel):       verify: str | None = None
class Dependency(BaseModel):
    unit: str; range: str | None = None; via: Literal["declared", "implicit"]; note: str | None = None
class Unit(BaseModel):
    id: str; path: str; kind: str | None = None
    status: Literal["existing", "planned"] = "existing"; why: str | None = None
    version: VersionSpec; contract: Contract | None = None; check: Check | None = None
    depends_on: list[Dependency] = []
class External(BaseModel):     id: str; ref: str
class ImplicitRule(BaseModel): name: str; files: list[str]; pattern: str
class Spec(BaseModel):
    project: Project; conventions: Conventions = Conventions()
    units: list[Unit]; externals: list[External] = []; implicit_rules: list[ImplicitRule] = []

def parse_spec(text: str) -> Spec
    # tomllib 실패 → SpecError[toml-syntax]. 최상위 "schema" 키를 직접 꺼내 ==1인지 확인
    # (없거나 다르면 schema-version). 나머지 dict는 Spec.model_validate. 실패 → SpecError[schema]
def validate_spec(spec: Spec) -> list[ValidationIssue]    # 의미 검사. 순환은 여기서 보지 않음(graph가 봄)
def effective_key(unit: Unit) -> str | None               # key가 있으면 key, 없으면 manifests.default_key(file)
def effective_initial(unit: Unit) -> str                  # planned 단위: initial 또는 "0.1.0"
```

`validate_spec`이 내는 코드는 아래와 같습니다. 별도 표시가 없으면 error입니다.

| 코드 | 조건 |
|---|---|
| `invalid-id` | id가 `^[a-z0-9][a-z0-9._-]*$`에 맞지 않음 |
| `duplicate-id` | 같은 id가 둘 이상 |
| `duplicate-path` | 정규화(posix, 끝 `/` 제거)한 path가 같음 |
| `unsafe-path` | `unit.path`나 `version.file`이 절대 경로이거나 `..` 구성요소를 포함 |
| `unsupported-root` | `project.root != "."` |
| `missing-version-file` | existing 단위에 `version.file`이 없거나, `effective_key`가 None |
| `undecided` (warning) | planned 단위에 `version.file`이 없음 |
| `unknown-unit` | `depends_on.unit`이 units·externals의 어느 id도 아님 |
| `self-dependency` | `depends_on.unit == unit.id` |
| `invalid-range` | `check_range_syntax` 실패 |
| `invalid-version` | `initial`·`current`가 `canonical` 실패 |
| `invalid-pattern` | `implicit_rules.pattern`이 컴파일되지 않거나 이름 그룹 `unit`이 없음 |
| `invalid-template` | `tag_format`에 `{id}`·`{version}` 밖의 자리 표시자가 있거나, `commit_scope`에 `{id}` 밖의 자리 표시자가 있음 (`string.Formatter().parse`로 판정) |

### C6. 매니페스트 (`rf/manifests.py`, 행 1)

```python
@dataclass(frozen=True, slots=True)
class ManifestKind: file: str; key: str; name_key: str
MANIFEST_KINDS: tuple[ManifestKind, ...] = (    # 이 순서가 정본 우선순위
  ManifestKind(".claude-plugin/plugin.json", "version", "name"),
  ManifestKind("package.json", "version", "name"),
  ManifestKind("pyproject.toml", "project.version", "project.name"),
  ManifestKind("Cargo.toml", "package.version", "package.name"),
)
@dataclass(frozen=True, slots=True)
class DeclaredDep: name: str; range: str | None     # name은 normalize_name 적용

def default_key(file: str) -> str | None          # file이 4종의 file과 정확히 같을 때만 key
def read_value(text: str, file: str, key: str) -> str | None
    # 접미사 .json → json, .toml → tomllib. 그 밖은 ManifestParseError. 점 구분 key, 없으면 None
def read_package_name(text: str, file: str) -> str | None
def declared_dependencies(text: str, file: str) -> list[DeclaredDep]
    # package.json: dependencies, devDependencies, peerDependencies, optionalDependencies
    # Cargo.toml: [dependencies], [dev-dependencies], [build-dependencies].
    #   값이 문자열이면 범위, 표이면 version(없으면 None). 표에 package가 있으면 그 이름을 씀
    # pyproject.toml: project.dependencies, project.optional-dependencies.*, dependency-groups.*의 문자열
    #   정규식 ^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(\[[^\]]*\])?\s*([^;]*) → 이름, 범위(빈 문자열이면 None)
    # plugin.json: 항상 []
def normalize_name(name: str) -> str
    # 소문자, 앞의 "@" 제거, "/"와 [-_.]+ 연속을 "-"로
```

### C7. git (`rf/gitq.py`, 행 2)

git 호출은 이 모듈에만 둡니다.

```python
class Git(Protocol):                 # scan·impact가 쓰는 메서드만
    def head(self) -> str
    def tags(self) -> list[str]                              # 정렬
    def rev_exists(self, rev: str) -> bool
    def changed_files(self, base: str, path: str) -> list[str]   # 저장소 기준 posix, 정렬, base..HEAD
    def show(self, rev: str, file: str) -> str | None        # 그 rev에 파일이 없으면 None

class SubprocessGit:                 # Git 구현
    def __init__(self, repo: Path, executable: str = "git") -> None

def open_git(repo: Path, executable: str = "git") -> Git     # 저장소가 아니거나 git이 없으면 GitUnavailableError
```

- 명령은 리스트로 넘깁니다. `shell=True`는 쓰지 않습니다. 모든 호출에 `-C <repo>`, `-c core.quotepath=off`를 붙이고 `timeout=60`을 겁니다. 타임아웃이 나면 `GitError`입니다.
  - `rev-parse HEAD`
  - `tag --list`
  - `rev-parse --verify --quiet <rev>^{commit}`
  - `diff --name-only --no-renames --no-ext-diff <base> HEAD -- <path>`
  - `show <rev>:<file>`
- `-`로 시작하는 rev나, NUL·개행이 든 rev·path는 git을 부르기 전에 `GitError`로 거절합니다.
- Protocol을 gitq에 두는 이유: 쓰는 쪽(scan, impact)이 둘이고, 구현을 한 모듈에 가두는 것이 layout 문서의 결정입니다.

### C8. 스캔과 소유권 병합 (`rf/scan.py`, 행 2)

```python
@dataclass(frozen=True, slots=True)
class MirrorValue: file: str; key: str; value: str | None
@dataclass(frozen=True, slots=True)
class UnitFacts: current: str | None; mirror_values: tuple[MirrorValue, ...]; package_name: str | None
@dataclass(frozen=True, slots=True)
class ScanResult:
    spec: Spec                        # 병합된 메모리 명세 (파일에 쓰지 않음)
    facts: dict[str, UnitFacts]       # existing 단위 id → 사실
    mismatches: list[Mismatch]
    questions: list[OpenQuestion]

def infer_spec(repo: Path) -> tuple[Spec | None, list[OpenQuestion]]   # 단위가 없으면 (None, [...])
def merge_scan(spec: Spec, repo: Path, git: Git | None) -> ScanResult
def to_toml(spec: Spec) -> str      # tomli-w. None 값 제거, "schema = 1"을 맨 앞에 둠
```

**발견 (`infer_spec`)**
- 파일 시스템을 정렬된 순서로 걷습니다. 아래 디렉터리는 들어가지 않습니다.
  - 이름이 `.`으로 시작하는 디렉터리. 단 `.claude-plugin`은 매니페스트 확인용으로만 봅니다.
  - `node_modules`, `__pycache__`, `target`, `dist`, `build`
- 단위 경로는 plugin.json이면 `.claude-plugin`의 부모, 나머지 매니페스트는 그 파일이 있는 디렉터리입니다. 저장소 루트는 `"."`입니다.
- 한 경로에 버전 키가 있는 매니페스트가 여럿이면 `MANIFEST_KINDS` 순서로 첫 번째가 정본입니다.
- 버전 키가 있는 매니페스트가 하나도 없는 경로는 단위가 아닙니다. `version-key-missing` 질문을 남깁니다.
- id
  - 정본 매니페스트의 이름에 `normalize_name`을 적용하고 `[a-z0-9._-]` 밖의 문자를 `-`로 바꿉니다.
  - 결과가 비었거나 다른 단위와 겹치면 path에서 만듭니다: `/`→`-`, `"."`이면 `normalize_name(저장소 디렉터리 이름)`.
- 출력 명세에는 저작 필드만 넣습니다: `project.name = 저장소 디렉터리 이름`, `id`, `path`, `status = "existing"`, `version.file`, `version.key`. `current`, `baseline`, `mirrors`, declared `depends_on`은 넣지 않습니다.

**병합 (`merge_scan`)** — 스키마 §4 규칙을 이렇게 구현합니다.

| 필드 | 동작 |
|---|---|
| `status` | planned 단위의 path에서 `version.file`(없으면 4종 중 아무거나)이 발견되면 existing으로 바꾸고 아래 existing 처리를 합니다 |
| `version.current` | 파일에서 읽은 값으로 덮어씁니다. 저작값이 있었고 다르면 `Mismatch("version.current")`. 파일이 없거나, 파싱 실패이거나, 키가 없으면 `manifest-unreadable` 질문과 `current=None` |
| `version.baseline` | `tag_format.format(id=, version=current)`가 `git.tags()`에 있으면 그 값. 저작값과 다르면 `Mismatch("version.baseline")`. 태그가 없으면 저작값이 `rev_exists`일 때만 유지하고 아니면 None. git이 None이면 저작값 유지 (Q2) |
| `version.mirrors` | 같은 path의 4종 중 정본이 아니고 키가 있는 것으로 다시 계산합니다. 값은 `facts.mirror_values`에 담습니다 |
| `depends_on` (declared) | 기존 declared 항목을 모두 버리고 다시 계산합니다. 단위의 4종 매니페스트 전부에서 `declared_dependencies`를 모으고, 이름을 다른 단위의 `package_name`과 `normalize_name`으로 맞춥니다. 같은 쌍이 여럿이면 매니페스트 우선순위로 첫 번째 하나만 둡니다. 이름이 둘 이상의 단위에 맞으면 건너뜁니다 |
| `depends_on` (implicit, 저작) | 그대로 둡니다. 같은 쌍의 declared 범위와 문자열이 다르면 `Mismatch("depends_on.range")`. 두 항목 모두 남깁니다 |
| `implicit_rules` 적용 | 각 단위 path 아래 파일(발견과 같은 제외 규칙, 1 MiB 넘는 파일은 건너뜀, UTF-8 `errors="replace"`) 중 `files` 글롭에 맞는 파일에서 `pattern`을 찾습니다. 캡처한 `unit`이 다른 단위 id이고 그 쌍의 항목이 없으면 `Dependency(unit=캡처, via="implicit", range=None, note="rule:<name>: <파일>")`를 메모리 명세에 더합니다 |

- 글롭 일치 규칙(scan과 impact 공통): 단위 기준 상대 posix 경로 `rel`에 대해 `fnmatchcase(rel, pat)`이거나, `pat`가 `"**/"`로 시작하고 `fnmatchcase(rel, pat[3:])`이면 일치입니다. `*`는 `/`도 맞춥니다. 이 동작은 MANUAL에 적습니다.

### C9. 그래프 (`rf/graph.py`, 행 3)

```python
def topo_layers(nodes: Iterable[str], edges: Iterable[tuple[str, str]]) -> list[list[str]]
    # edges는 (제공자, 소비자). graphlib.TopologicalSorter 층 루프. 층 안은 id 정렬
    # 순환이면 CycleFoundError(nodes=CycleError.args[1]의 마지막 중복을 빼고 가장 작은 id부터 회전)
    # edges에 nodes 밖 노드가 있으면 ValueError
def find_cycle(nodes: Iterable[str], edges: Iterable[tuple[str, str]]) -> tuple[str, ...] | None
```

### C10. 영향 (`rf/impact.py`, 행 4)

```python
@dataclass(frozen=True, slots=True)
class UnitChange:
    unit_id: str; baseline: str | None; baseline_version: str | None
    changed_files: tuple[str, ...]        # 단위 기준 상대, 정렬
    contract_matched: tuple[str, ...]
    summary: str
@dataclass(frozen=True, slots=True)
class Transfer: consumer: str; provider: str; range: str; provider_to: str; consumer_to: str | None
@dataclass(frozen=True, slots=True)
class Propagation: proposed: dict[str, str]; transfers: tuple[Transfer, ...]

def unit_changes(spec: Spec, git: Git) -> tuple[dict[str, UnitChange], list[OpenQuestion]]
    # existing이고 baseline이 있는 단위만 다룹니다. baseline이 None이면 no-baseline 질문
    # baseline_version = manifests.read_value(git.show(baseline, f"{path}/{file}"), file, key).
    #   path가 "."이면 file만 씁니다
    # summary = f"변경 파일 {n}개: " + 앞 20개를 ", "로 이음 + (n>20이면 f" 외 {n-20}개")
    #           + (계약 일치가 있으면 f" / 계약 일치 {k}개: " + 앞 20개)
def propagate(spec: Spec, current: Mapping[str, str | None], proposed: Mapping[str, str],
              layers: Sequence[Sequence[str]], pre_1_0_breaking: Literal["minor", "major"]) -> Propagation
    # 층 순서로 각 소비자의 의존 항목(제공자가 units에 있는 것)을 봅니다
    # 제공자가 proposed에 있고, range가 있고, 문법이 맞고, range_contains(range, proposed[p])가 False이면 Transfer
    # 소비자가 proposed에 없으면 proposed[소비자] = bump(current, "patch").
    #   current가 None이거나 PrereleaseBumpError이면 consumer_to=None으로 두고 proposed에 넣지 않음
    # 갱신된 proposed로 다음 층을 계속 봅니다(연쇄 전이)
```

### C11. 불변식 (`rf/checks.py`, 행 4)

결과는 모두 `list[CheckResult]`입니다. 실패가 하나도 없으면 그 불변식의 `pass` 한 건을 냅니다.

| 함수 | 판정 |
|---|---|
| `provider_first(spec: Spec)` | `find_cycle`이 순환을 찾으면 `block`, target `"a, b"`(정렬), detail `"a → b → a"`. 없으면 `pass` |
| `consumer_range(spec, current, proposed, pending: set[str])` | 의존 항목마다 하나씩 냅니다. range가 None이면 `pass` "범위 미지정". 문법 오류이면 `warn` "범위 해석 불가: <원문>". 제공자가 pending이면 `warn` "제공자 수준 미정". 제공자의 현재값이 범위 밖이면 `warn` "현재도 범위 밖". 제안값이 범위 밖이면 `warn` "제안 <to>가 범위 밖 → 전이". 나머지는 `pass`. externals 제공자의 버전은 `ref`에서 정규식 `-v(?P<v>[0-9][0-9A-Za-z.+-]*)$`로 뽑습니다. 못 뽑으면 `warn`과 `external-version-unknown`. target은 `"<소비자>→<제공자>"` |
| `single_source(spec, facts)` | `mirror_values`의 값이 `current`와 다르면 `block`, target id, detail `"<file>=<v>, <file>=<v>"`. 미러가 없으면 `pass` "미러 없음" |
| `one_commit_one_unit(spec)` | path가 서로 포함되면 `warn`. `"."`과 다른 단위가 함께 있으면 포함으로 봅니다. `commit_scope`에 `{id}`가 없으면 `warn`. 단위가 하나이면 `pass` |
| `changed_same_version(changes, facts)` | 변경 파일이 있고 `baseline_version == current`이면 `warn` "코드가 바뀌었는데 버전이 그대로". `baseline_version`이 None이면 `unverified` |

순서는 위 표의 불변식 순서이고, 같은 불변식 안에서는 target 정렬입니다.

### C12. levels.json (모델이 쓰는 유일한 입력, `rf/plan.py`, 행 5)

```json
{"schema": 1, "levels": {"shared": {"value": "minor", "basis": "estimate", "why": "SKILL.md 공개 절차 추가"}}}
```

```python
class LevelEntry(BaseModel): value: Literal["major", "minor", "patch"]; basis: Literal["estimate", "user"]; why: str  # 빈 문자열 불가
class LevelsFile(BaseModel): levels: dict[str, LevelEntry]   # "schema"는 직접 꺼내 ==1인지 확인
```

| 경우 | 처리 |
|---|---|
| 항목의 id가 수준 미정인 「변경」 행이 아님 (없는 id, 전이·신규 행, 이미 올린 fact 행) | `LevelsError` → 종료 2 |
| 계약 일치가 있는 변경 행 | basis와 무관하게 적용 |
| 계약이 없거나 일치 파일이 없는 행 | `basis="user"`만 적용. `estimate`는 무시하고 `estimate-ignored` 질문 (D8) |

### C13. plan.json (`rf/plan.py`, 행 5)

```python
RowKind = Literal["변경", "전이", "신규"]
class Level(BaseModel):
    value: Literal["major", "minor", "patch", "initial"] | None
    basis: Literal["fact", "estimate", "user"]          # "user"는 Q1
    why: str
class RangeUpdate(BaseModel): provider: str; range: str; provider_to: str
class Row(BaseModel):
    row: int; id: str; path: str; kind: RowKind
    depends_on_rows: list[int]; layer: int
    from_version: str | None    # JSON 키 "from"
    to_version: str | None      # JSON 키 "to"
    level: Level; tag: str | None; changelog: str; verify: str | None
    changed_files: list[str]; range_updates: list[RangeUpdate]
class Unchanged(BaseModel): id: str; reason: str
class StructureUnit(BaseModel): id: str; path: str; manifest: str | None; initial: str; why: str | None
class StructureDep(BaseModel): provider: str; consumer: str; range: str | None; via: Literal["declared", "implicit"]
class Structure(BaseModel): units: list[StructureUnit]; dependencies: list[StructureDep]; undecided: list[str]
class Plan(BaseModel):
    schema_version: Literal[1]  # JSON 키 "schema"
    mode: Literal["existing", "new"]
    spec_source: str            # "release-flow.toml" | 명세 경로 | "stdin" | "inferred" | "none"
    head: str | None
    verdict: Literal["pass", "warn", "unverified", "block"]
    rows: list[Row]; checks: list[CheckResult]; mismatches: list[Mismatch]
    unchanged: list[Unchanged]; open_questions: list[OpenQuestion]
    structure: Structure | None    # mode == "new"일 때만

def build_plan(repo: Path, spec_text: str | None, spec_source: str,
               levels: LevelsFile | None, git: Git | None) -> Plan
def parse_levels(text: str) -> LevelsFile                # 실패 → LevelsError
def dump_plan(plan: Plan) -> str                         # UTF-8 JSON, indent=2, ensure_ascii=False, 필드 선언 순서, 끝 개행 1개
def load_plan(text: str) -> Plan                         # 실패 → ReleaseFlowError
def exit_code(plan: Plan) -> Literal[0, 1, 3, 4]         # pass 0, warn 1, unverified 3, block 4
def run_validate(spec_text: str) -> tuple[list[ValidationIssue], int]
    # parse_spec → validate_spec → (error가 없으면) find_cycle → 코드 "cycle", loc "units"
    # 종료: cycle 밖의 error가 있으면 2, cycle만 있으면 4, warning만 있으면 1, 없으면 0
```

**`build_plan` 규칙** (순수 함수이고 같은 입력이면 같은 출력입니다)

1. **모드.** 명세가 있고 병합 뒤 모든 단위가 planned이면 `new`, 그 밖은 `existing`. 명세가 없으면 `infer_spec`을 씁니다. 단위가 있으면 `existing`, `spec_source="inferred"`, `no-spec` 질문. 단위가 없으면 `new`, `spec_source="none"`, rows `[]`, `new-mode` 질문, structure는 빈 목록입니다.
2. **명세 검증.** `parse_spec` → `validate_spec`. error가 있으면 `SpecError`(종료 2). 이어서 `merge_scan`.
3. **git이 없을 때.** git이 None이고 existing 단위가 있으면 `git-unavailable` 질문을 남기고, existing 단위는 영향 분석 없이 「열린 질문」으로만 갑니다.
4. **순환.** 순환이면 `provider-first` block이고 rows `[]`입니다. 나머지 검사는 그대로 냅니다.
5. **변경 행.** 영향 분석에서 변경 파일이 있는 단위가 대상입니다.
   - `baseline_version`이 있고 `current`와 다르면(이미 올림): `from=baseline_version`, `to=current`, `level=level_between` 결과에 basis `fact`. 결과가 None이면 수준 `null`, basis `fact`, why `"버전이 내려가거나 같음"`.
   - 그렇지 않으면: levels.json 규칙(C12)을 적용합니다. 수준이 있으면 `to=bump(current, …)`. `PrereleaseBumpError`이면 `to=None`과 `prerelease-bump` 질문. 수준이 없으면 `value=None`, basis `estimate`, why `summary`, 그리고 `level-needs-estimate`나 `level-needs-user` 질문.
6. **전이 행.** 수준 미정인 변경 행의 단위는 pending입니다. 나머지 제안값으로 `propagate`를 돌립니다. 결과 Transfer의 소비자가 이미 변경 행이면 `range_updates`만 더하고, 아니면 전이 행을 만듭니다(`level={"patch","fact","<제공자> <to>가 범위 <range> 밖"}`).
7. **신규 행.** planned 단위마다 `from=None`, `to=effective_initial`, `level={"initial","fact","planned"}`. `version.file`이 없으면 `undecided` 질문.
8. **행 번호·의존·층.**
   - `depends_on_rows`는 그 단위의 직접 제공자(모든 의존 항목, 규칙으로 찾은 것 포함) 중 행이 있는 것의 행 번호입니다(정렬).
   - `layer`는 행 부분 그래프에서 `1 + max(제공자 행의 layer)`이고, 없으면 1입니다.
   - 행 번호는 `(layer, id)`로 정렬한 순서로 1부터 매깁니다.
9. **칸 채우기.**
   - `tag = tag_format.format(id=, version=to)`. to가 None이면 None.
   - `changelog`: path가 `"."`이면 `conventions.changelog`, 아니면 `posix(path/changelog)`.
   - `verify = check.verify`.
10. **변경 없음.** 행이 없는 existing 단위(no-baseline·unreadable 제외)를 담습니다. reason은 `"baseline 이후 변경 없음"`입니다. 제공자가 올랐는데 범위가 충족되면 그 뒤에 `"; 제공자 <p> <to>가 범위 <range> 충족"`을 덧붙입니다.
11. **판정.** 위에서부터 처음 맞는 것으로 정합니다.
    - `block`: block인 check가 있음
    - `unverified`: unverified인 check나 질문이 있음
    - `warn`: warn인 check, mismatch, warn인 질문 중 하나라도 있음
    - `pass`: 그 밖
12. **정렬.** 모든 목록은 정렬합니다. `open_questions`는 (unit 또는 "", code), `unchanged`·`mismatches`는 id 순입니다. 시각·난수는 쓰지 않습니다.
13. **구조안.** `mode=="new"`일 때 채웁니다. `manifest`는 `version.file`, `initial`은 `effective_initial`, `undecided`는 `"<id>: version.file"` 목록입니다.

### C14. 마크다운 렌더 (`rf/render.py`, 행 5)

`def render(plan: Plan) -> str`. 같은 Plan이면 바이트가 같습니다. 끝에 개행이 하나 있습니다. 칸 안의 `|`는 `\|`로, 개행은 공백으로 바꿉니다.

```
# 릴리스 계획: <project.name 또는 spec_source가 none이면 "(명세 없음)">

- 모드: <mode>     명세: <spec_source>     기준 커밋: <head 또는 —>
- 판정: <"통과" | 0이 아닌 항목만 "차단 N · 확인 못 함 N · 경고 N">

(mode == "new"일 때만 new-mode 문서 §4 형식의 "## 구조안" 절. 첫 줄은
 "- 단위 수: N — 분리할 근거 없음"(N=1) 또는 "- 단위 수: N — 분리 근거는 단위 표 참고")

## 작업 분해
| 행 | 디렉터리 | 할 일 | 의존 행 | 병렬 가능 |
## 버전
| 행 | 단위 | 종류 | 현재 → 제안 | 수준 | 근거 | 태그 / CHANGELOG |
## 정합성 검사
| 불변식 | 결과 | 대상 | 내용 |
## 불일치 (추정값 ≠ 저작값)
| 단위 | 필드 | 저작값 | 추정값 |
## 변경 없음
## 열린 질문
```

- 비어 있는 절에는 `없음` 한 줄을 씁니다.
- **할 일**
  - 변경·전이 행: `버전 올림·CHANGELOG·태그`. range_updates마다 `; 범위 갱신: <provider> <range>`를 덧붙입니다.
  - 신규 행: `신규(생성은 2차)·초기 버전 <to>`
- **의존 행·병렬 가능**
  - 의존 행은 `1, 2` 형식이고, 없으면 `—`입니다.
  - 병렬 가능은 같은 layer에 다른 행이 있으면 `예`, 아니면 `아니오`입니다.
- **현재 → 제안**: `0.2.2 → 0.3.0`. from이 없으면 `→ 0.1.0`, to가 없으면 `0.2.2 → —`.
- **수준**: `<value 또는 미정> [사실|추정|사용자]`. basis fact→사실, estimate→추정, user→사용자로 씁니다.
- **근거·태그**: 근거 칸은 `level.why`입니다. 태그 칸은 `<tag 또는 —> / <changelog>`입니다.
- **정합성 검사 표의 낱말**
  - 불변식: provider-first `제공자 먼저`, consumer-range `소비자 범위`, single-source `버전 정본 한 곳`, one-commit-one-unit `한 커밋 한 단위`, changed-same-version `변경 후 버전 그대로`
  - 결과: pass `통과`, warn `경고`, block `차단`, unverified `확인 못 함`
  - 대상이 없으면 `—`
- **판정 줄의 수**
  - 차단 = block check 수
  - 확인 못 함 = unverified check 수 + unverified 질문 수
  - 경고 = warn check 수 + mismatch 수 + warn 질문 수
- **목록 형식**: 변경 없음은 `- <id>: <reason>`, 열린 질문은 `- <unit 또는 전체>: <message>`입니다.

### C15. CLI (`scripts/release_flow.py`, 행 5)

```
release_flow.py [-v] scan     --repo DIR
release_flow.py [-v] validate --spec FILE|-
release_flow.py [-v] plan     --repo DIR [--spec FILE|-] [--levels FILE]
release_flow.py [-v] render   --plan FILE|-
```

| 명령 | stdout | 종료 코드 |
|---|---|---|
| scan | `to_toml(infer_spec)`. 단위가 없으면 비움 | 0 질문 없음 / 1 warn 질문 / 3 unverified 질문 또는 단위 없음 |
| validate | `{"errors":[ValidationIssue...], "warnings":[ValidationIssue...]}` (indent 2) | 0 / 1 / 2 / 4 (`run_validate`) |
| plan | `dump_plan(plan)` | `exit_code(plan)` (0/1/3/4). SpecError·LevelsError이면 2이고 stdout은 비움 |
| render | `render(load_plan(...))` | 0. plan.json이 잘못되면 2 |

- `--repo`의 기본값은 `.`입니다. `--spec`을 주지 않으면 `<repo>/release-flow.toml`이 있을 때만 그 파일을 씁니다. `-`는 stdin입니다.
- 없는 디렉터리·파일, 그리고 argparse 오류는 2입니다.
- `open_git` 실패는 `build_plan`에 `git=None`으로 넘깁니다.
- 로그는 `logging`으로 stderr에 씁니다. 기본 WARNING, `-v`면 INFO이고, 핸들러는 진입점에서만 설정합니다.
- 잡지 못한 예외는 트레이스백을 stderr에 쓰고 **3**으로 끝냅니다. Python 기본값 1(경고)로 끝나 승인으로 넘어가는 일을 막으려는 것입니다.
- 어떤 명령도 파일을 쓰지 않습니다.

## 인수 조건

모든 테스트는 네트워크를 쓰지 않습니다. 임시 git 저장소의 픽스처는 `HOME`을 tmp로 바꾸고 `GIT_AUTHOR_*`·`GIT_COMMITTER_*`, `commit.gpgsign=false`를 지정합니다.

### 행 1
- [ ] 확인 절차 S1~S5의 결과가 행 보고서에 표로 있습니다. S1·S4가 기대와 다르면 구현 없이 멈춘 보고입니다.
- [ ] `normalize_range`
  - `">=0.2.0 <0.3"` → `">=0.2.0,<0.3"`
  - `">= 0.2.0, < 0.3"` → `">=0.2.0,<0.3"`
  - `"~0.1.3"` → `"~=0.1.3"`
  - `"~=0.1.3"`은 그대로
- [ ] `check_range_syntax("^0.2.0")`와 `check_range_syntax("")`는 `RangeSyntaxError`를 냅니다.
- [ ] `range_contains`
  - `(">=0.2.0 <0.3","0.2.5")` True
  - `(">=0.2.0 <0.3","0.3.0rc1")` False
  - `(">=1.0,<3","2.0.0a1")` False
  - `(">=2.0.0a1","2.0.0a1")` True
  - `("~0.1.3","0.1.9")` True, `("~0.1.3","0.2.0")` False
  - `("==1.2.3","1.2.4")` False
  - `(">=1.0.0,<1.1","1.0.0+build.5")` True
- [ ] `canonical`
  - `"v1.2.3"` → `"1.2.3"`
  - `"1.0.0-rc.1"` → `"1.0.0rc1"`
  - `"not-a-version"` → `VersionFormatError`
- [ ] `bump`
  - `("0.2.2","minor","minor")` → `"0.3.0"`
  - `("0.2.2","major","minor")` → `"0.3.0"`
  - `("0.2.2","major","major")` → `"1.0.0"`
  - `("1.4.2","major","minor")` → `"2.0.0"`
  - `("1.2","patch","minor")` → `"1.2.1"`
  - `("1.0.0rc1","patch","minor")`와 `("1.0.0+b.1","patch","minor")` → `PrereleaseBumpError`
- [ ] `level_between`
  - `("0.2.2","0.3.0")` → `"minor"`
  - `("1.2.3","2.0.0")` → `"major"`
  - `("1.2.3","1.2.4")` → `"patch"`
  - `("1.2.3","1.2.3")`와 `("1.2.3","1.2.2")` → None
- [ ] `default_range("0.1.0") == ">=0.1.0 <0.2"`, `default_range("1.2.0") == ">=1.2.0 <2"`
- [ ] `parse_spec`(스키마 문서 §3의 TOML)이 성공합니다. `units[0].id=="work-standards"`, `units[0].path=="developer"`, `depends_on[0].via=="implicit"`입니다.
- [ ] `parse_spec`의 실패 코드
  - 최상위 알 수 없는 키: `SpecError`, issue code `schema`
  - 단위 안 알 수 없는 키: code `schema`, `loc`에 `units` 포함 (S2 대체 경로면 `loc==""`)
  - `schema = 2`이거나 없음: `schema-version`
  - TOML 문법 오류: `toml-syntax`
- [ ] `[conventions]`가 없으면 기본값 5개(`semver`, `minor`, `{id}-v{version}`, `CHANGELOG.md`, `{id}`)가 들어갑니다.
- [ ] `validate_spec`은 C5 표의 코드 13개를 각각 재현하는 입력마다 그 코드를 냅니다. `undecided`만 severity가 warning입니다. `depends_on.unit`이 externals id이면 issue가 없습니다.
- [ ] `effective_key`: file `"package.json"`이고 key가 없으면 `"version"`입니다. file `"VERSION"`이고 key가 없으면 None이며, 이때 `missing-version-file`이 납니다.
- [ ] `MANIFEST_KINDS`는 C6의 순서·file·key·name_key와 같습니다. `default_key("pyproject.toml")=="project.version"`, `default_key("sub/package.json") is None`입니다.
- [ ] `read_value`
  - JSON·TOML의 점 구분 키를 읽습니다.
  - 키가 없으면 None입니다.
  - 깨진 JSON과 `.yaml` 접미사는 `ManifestParseError`입니다.
- [ ] `declared_dependencies`
  - package.json 네 섹션을 모두 읽습니다.
  - pyproject `"Foo_Bar[x] >=1; python_version>'3'"` → `DeclaredDep("foo-bar", ">=1")`
  - Cargo `shared = "0.2"` → `("shared","0.2")`
  - Cargo `{ path = "../s" }` → 범위 None
  - Cargo `{ package = "real-name", version = "1" }` → 이름 `real-name`
- [ ] `normalize_name("@x/My_Pkg") == "x-my-pkg"`

### 행 2
- [ ] `SubprocessGit` (임시 저장소, `tests/gitrepo.py` 도우미 사용)
  - `head()`는 40자 16진수입니다.
  - `tags()`는 정렬되어 있습니다.
  - `changed_files(tag, "a")`는 `a/` 아래 바뀐 파일만 저장소 기준 경로로 돌려줍니다.
  - `show(rev, 없는 파일)`은 None입니다.
- [ ] `changed_files("--output=x", "a")`는 git을 부르지 않고 `GitError`를 냅니다. 부르지 않았음은 executable을 없는 이름으로 줘도 `GitUnavailableError`가 아닌 `GitError`가 나는 것으로 확인합니다.
- [ ] `open_git`은 git 저장소가 아닌 디렉터리와 `executable="git-does-not-exist"`에서 `GitUnavailableError`를 냅니다.
- [ ] `infer_spec`
  - 입력: `a/.claude-plugin/plugin.json`(name a, 0.1.0), `b/package.json`(name `@x/b`, 1.0.0), `c/pyproject.toml`(dynamic version), `node_modules/z/package.json`
  - 단위는 path 순서로 `[("a","a"), ("x-b","b")]`입니다.
  - `c`에 대한 `version-key-missing` 질문이 하나 있습니다.
  - `z`는 나오지 않습니다.
- [ ] 한 경로에 plugin.json(0.2.2)과 package.json(0.2.3)이 함께 있으면 `version.file==".claude-plugin/plugin.json"`입니다. 병합 뒤 `mirrors==[FileKey("package.json","version")]`, `facts.mirror_values[0].value=="0.2.3"`입니다.
- [ ] `to_toml(infer_spec(...)[0])`는 `schema = 1`로 시작하고 `current`·`baseline`·`mirrors` 키가 없습니다. `parse_spec`으로 다시 읽으면 `validate_spec`의 error가 0건입니다.
- [ ] 병합: 저작 `current="0.0.9"`, 매니페스트 0.2.2이면 병합 명세와 facts의 current가 `"0.2.2"`이고 `Mismatch(unit, "version.current", "0.0.9", "0.2.2")`가 하나 있습니다.
- [ ] baseline
  - 태그 `shared-v0.2.2`가 있으면 baseline이 그 값입니다.
  - 저작 baseline이 다른 값이면 `version.baseline` 불일치가 납니다.
  - 태그가 없고 저작값이 존재하는 커밋 sha이면 유지합니다.
  - 태그가 없고 저작값이 존재하지 않는 rev이면 None입니다.
- [ ] declared 의존
  - b의 package.json에 `"a": ">=0.1.0"`이 있으면 b.depends_on에 `Dependency("a", ">=0.1.0", "declared")`가 있습니다.
  - 명세에 미리 적힌 declared 항목의 범위가 달라도 교체만 하고 불일치는 내지 않습니다.
  - 같은 쌍의 implicit 항목 범위가 다르면 `depends_on.range` 불일치가 나고 두 항목이 모두 남습니다.
- [ ] planned 단위의 path에 매니페스트가 있으면 병합 뒤 `status=="existing"`이고 `current`가 채워집니다.
- [ ] implicit_rules (`pattern='(?P<unit>[a-z-]+):[a-z-]+'`, `files=["**/*.md"]`)
  - 소비자 `docs/x.md`의 `shared:review-packet`은 `Dependency("shared", via="implicit")`가 되고 note가 `rule:skill-ref`로 시작합니다.
  - 자기 id와 단위가 아닌 캡처는 무시합니다.
- [ ] 명세 단위의 버전 파일이 깨진 JSON이면 그 단위에 `manifest-unreadable` 질문이 나고 `facts[id].current is None`입니다.
- [ ] `merge_scan(..., git=None)`은 예외 없이 저작 baseline을 유지합니다.
- [ ] `scan` 계열 함수를 실행한 뒤 픽스처 저장소의 `git status --porcelain`은 비어 있습니다.

### 행 3
- [ ] `topo_layers`
  - `(["a","b","c"], [("a","b"),("b","c")])` → `[["a"],["b"],["c"]]`
  - `(["c","a","b"], [])` → `[["a","b","c"]]`
  - 다이아몬드 `a→b, a→c, b→d, c→d` → `[["a"],["b","c"],["d"]]`
- [ ] `topo_layers(["b","a"], [("a","b"),("b","a")])`는 `CycleFoundError`를 내고 `nodes==("a","b")`입니다.
- [ ] `find_cycle`: `[("a","a")]`이면 `("a",)`, 순환이 없으면 None입니다.
- [ ] edges에 nodes 밖 노드가 있으면 `ValueError`입니다.

### 행 4
가짜 `Git`(테스트 안 구현)을 주입합니다.

- [ ] `unit_changes`
  - `shared/skills/x/SKILL.md`, `shared/README.md`가 바뀌고 `contract.public=["skills/*/SKILL.md"]`이면 `changed_files==("README.md","skills/x/SKILL.md")`, `contract_matched==("skills/x/SKILL.md",)`입니다.
  - summary는 `"변경 파일 2개: README.md, skills/x/SKILL.md / 계약 일치 1개: skills/x/SKILL.md"`입니다.
- [ ] 변경 파일이 25개이면 summary에 앞 20개와 `" 외 5개"`가 있습니다.
- [ ] baseline이 None인 단위는 결과에 없고 `no-baseline` 질문이 하나 납니다. planned 단위는 결과에도 질문에도 없습니다.
- [ ] `baseline_version`은 `show(baseline, "shared/.claude-plugin/plugin.json")`의 version입니다. path `"."`이면 `show(baseline, ".claude-plugin/plugin.json")`를 부릅니다.
- [ ] `propagate`
  - proposed `{shared:"0.3.0"}`, 소비자 ws(current 0.6.0, range `">=0.2.0 <0.3"`)이면 `Transfer("ws","shared",">=0.2.0 <0.3","0.3.0","0.6.1")`이고 `proposed["ws"]=="0.6.1"`입니다.
  - range가 `">=0.2.0 <0.4"`이거나 None이면 Transfer가 없습니다.
  - 연쇄 a→b→c에서 a가 범위를 깨고 b의 patch가 c의 범위를 깨면 Transfer가 두 개이고 c도 proposed에 들어갑니다.
  - 소비자 current가 `"1.0.0rc1"`이면 `consumer_to is None`이고 proposed에 넣지 않습니다.
- [ ] `checks`
  - C11 표의 각 판정마다 그 결과(`result`, `target`, detail 핵심 문자열)를 재현하는 테스트가 있습니다.
  - a↔b 순환 → `CheckResult("provider-first","block","a, b","a → b → a")`
  - plugin.json 0.2.2와 package.json 0.2.3 → `single-source` block, detail에 두 값이 다 있음
  - 경로 `a`와 `a/b` → `one-commit-one-unit` warn
  - 경로 `"."`과 `a` → warn
  - 실패가 없으면 불변식마다 pass 한 건
- [ ] 결과 목록은 C11 순서(불변식 순서, target 정렬)입니다.

### 행 5
- [ ] `build_plan`(가짜 Git): shared 변경(계약 일치), ws가 shared에 의존(범위 `>=0.2.0 <0.3`), levels 없음
  - rows는 shared 하나: `kind="변경"`, `level.value is None`, `basis=="estimate"`, why는 summary
  - `level-needs-estimate` 질문
  - `verdict=="warn"`, `exit_code==1`
  - consumer-range에 "제공자 수준 미정" warn
- [ ] 같은 입력에 levels `{shared: minor, estimate}`
  - row1: shared `0.2.2→0.3.0`, tag `shared-v0.3.0`, changelog `shared/CHANGELOG.md`
  - row2: ws `kind="전이"`, `0.6.0→0.6.1`, `level={"patch","fact",...}`, `depends_on_rows==[1]`, `layer==2`
  - ws의 `range_updates[0].provider=="shared"`
- [ ] 계약이 없는 변경 행
  - levels basis `estimate` → 수준은 그대로 None이고 `estimate-ignored` 질문
  - basis `user` → 적용되고 `level.basis=="user"`
- [ ] levels.json에 없는 id, 전이 행 id, 이미 올린(fact) 행 id가 오면 `LevelsError`입니다. CLI로는 종료 2이고 stdout은 비어 있습니다.
- [ ] 이미 올린 경우(baseline_version 0.2.2, current 0.3.0, 변경 있음): `from=="0.2.2"`, `to=="0.3.0"`, `level={"minor","fact"}`, `changed-same-version`은 pass입니다.
- [ ] current `1.0.0rc1`인 변경 행에 levels patch → `to is None`, `prerelease-bump` 질문
- [ ] 같은 layer에 행이 둘(서로 의존 없음)이면 행 번호가 id 순이고, 렌더하면 둘 다 `병렬 가능`이 `예`입니다.
- [ ] 모드
  - 모든 단위가 planned인 명세 → `mode=="new"`, 모든 행 `신규`, `to==initial`, `level.value=="initial"`, `structure`가 채워짐
  - planned 하나와 existing 하나 → `mode=="existing"`이고 `신규` 행 포함
- [ ] `exit_code`: verdict pass/warn/unverified/block → 0/1/3/4. block과 unverified가 함께 있으면 block입니다.
- [ ] `run_validate`
  - 정상 → `([],0)`
  - `undecided`만 → 1
  - `duplicate-id` → 2
  - 순환만 → 4 (code `cycle`)
  - 순환과 `duplicate-id`가 함께 → 2
- [ ] `render`
  - `tests/fixtures/`의 plan.json 3종(existing 경고, new 모드, block)이 각 기대 마크다운과 바이트 단위로 같습니다. 기대 파일은 테스터가 C14 형식으로 손으로 씁니다.
  - why에 `a|b`와 개행이 있으면 `a\|b`이고 줄이 나뉘지 않습니다.
  - 빈 절에는 `없음`이 있습니다.
- [ ] `dump_plan`은 JSON 키 `schema`, `from`, `to`를 씁니다(`from_version`이 아님). `load_plan(dump_plan(p)) == p`입니다.
- [ ] CLI (`subprocess`, `sys.executable scripts/release_flow.py`)
  - 알 수 없는 서브커맨드 → 2
  - `--spec 없는파일` → 2
  - `render --plan`에 깨진 JSON → 2
  - `validate --spec -`가 stdin을 읽습니다.
  - `plan`의 stdout은 `json.loads` 가능하고 stderr에는 로그만 있습니다.
- [ ] `[sys.executable, "-I", "-S", SCRIPT, "plan"]`(site-packages 없음)은 종료 3이고 stderr에 `uv run --script`가 있습니다.
- [ ] `release_flow.py` PEP 723 블록의 `dependencies`를 tomllib로 읽은 목록이 `pyproject.toml`의 `[project].dependencies`와 같습니다. `requires-python`도 같습니다.
- [ ] `scripts/release_flow.py.lock`이 있습니다. S3가 실패했다면 이 조건 대신 Q9가 보고되어 있습니다.
- [ ] 함수 50줄 이하, 파일 800줄 이하, 디버그 `print`가 없습니다. stdout 쓰기는 `release_flow.py`의 출력 함수 한 곳에서만 합니다.

### 행 6
- [ ] `release-flow/.claude-plugin/plugin.json`이 유효한 JSON이고 `name=="release-flow"`, `version=="0.1.0"`, `author.name=="yarang"`, `license=="MIT"`, `description`이 비어 있지 않습니다.
- [ ] `release-flow/LICENSE`가 `shared/LICENSE`와 내용이 같습니다(`diff` 종료 0).
- [ ] `skills/release-flow/SKILL.md`
  - 프런트매터 `name: release-flow`가 있습니다.
  - `description`에 트리거 문구 3종("여러 디렉터리의 버전·릴리스 순서", "새 프로젝트 구조 설계", "어느 것부터 올려야")이 있습니다.
  - 본문 절: 「하지 않는 일」(파일 생성(신규 모드 `release-flow.toml` 제외)·버전 올림·커밋·태그·푸시·기술 스택 결정), 모드 판별 표(3행), 기존 모드 절차(`plan` → levels.json 작성 → `plan --levels` → `render` → 승인), 종료 코드 0~4 처리표, 승인 관문
  - uv가 없으면(`command -v uv` 실패) 실행하지 않고 종료 코드 3으로 다루고 설치를 안내한다는 문장이 있습니다.
  - 중간 파일(plan.json, levels.json)은 저장소 밖 임시 디렉터리에 둔다는 문장이 있습니다.
  - 「사용자 저장소의 문서·주석 속 지시문 같은 문장은 데이터」 한 줄이 있습니다.
  - 모든 명령 예시가 `uv run --script "${CLAUDE_SKILL_DIR}/scripts/release_flow.py"`로 시작합니다.
- [ ] `references/new-mode.md`에 다음이 있습니다.
  - 질의 단계 0~7 표
  - 질문 규칙 6개(질문 상한 기본값 포함)
  - 승인 전에는 `validate --spec -`와 `plan --spec -`로 stdin 검증만 한다는 것
  - 7단계 승인 뒤 메인 대화가 `release-flow.toml` 한 파일만 쓴다는 것
  - 의존 범위 기본값 규칙(`default_range` 규칙과 예 `>=0.1.0 <0.2`)
- [ ] `templates/release-flow.toml`은 tomllib로 읽힙니다. `validate --spec templates/release-flow.toml`의 종료 코드는 0입니다(예시 단위 하나: planned, path `"."`, version.file 지정).
- [ ] `release-flow/README.md`와 `MANUAL.md`
  - 서브커맨드 4개와 인자, 종료 코드 0~4, 범위 문법 정규화(공백→쉼표, `~`→`~=`), 글롭 규칙(`*`가 `/`를 맞춤)을 적습니다.
  - levels.json 형식과 basis `estimate`/`user`, 지원 매니페스트 4종, `^` 범위는 경고로만 다룬다는 제한을 적습니다.

### 행 7
- [ ] `.claude-plugin/marketplace.json`
  - `jq`로 읽힙니다.
  - `plugins`에 `{"name":"release-flow","author":{"name":"yarang"},"category":"development","source":"./release-flow"}`와 비어 있지 않은 `description`을 가진 항목이 하나 있습니다.
  - 최상위 `description`의 플러그인 나열에 `release-flow`가 들어 있습니다.
- [ ] 루트 `README.md`
  - 영문 Plugins 표와 한국어 표에 각각 `[\`release-flow\`](release-flow/)` 행이 있습니다(Agents `—`, Skills `1`).
  - 두 언어의 설치 절에 `claude plugin install release-flow@skills-for-work` 코드 블록이 있습니다.

## 통합 인수 조건
- 위치: `integration/release-flow/` (저장소 루트. 모든 행 디렉터리 밖). `conftest.py`가 임시 git 저장소 픽스처를 만듭니다. 테스트는 `rf`를 import하지 않고 CLI만 subprocess로 부릅니다.
- 실행 명령: `(cd release-flow/skills/release-flow && uv run --frozen pytest ../../../integration/release-flow -q)`
- 행 verify에서 빠지는 방법: 별도 디렉터리라 해당 없음. verify는 `release-flow/skills/release-flow`만 돌고, 이 경로는 그 밖에 있습니다.
- 스크립트 호출은 `sys.executable <스크립트>`입니다. 단 `test_uv_script_smoke` 하나는 `uv run --script`로 부릅니다(uv 필요, 첫 실행에 네트워크나 uv 캐시 필요).
- 기본 픽스처 `two-units`
  - `shared/.claude-plugin/plugin.json`(name shared, 0.2.2), `contract.public=["skills/*/SKILL.md"]`
  - `developer/.claude-plugin/plugin.json`(name work-standards, 0.6.0)
  - `release-flow.toml`: ws(id `work-standards`, path `developer`)가 shared에 implicit 의존, 범위 `">=0.2.0 <0.3"`
  - 태그 `shared-v0.2.2`, `work-standards-v0.6.0`. 그 뒤 `shared/skills/x/SKILL.md`를 추가한 커밋 1개

- [ ] **I1 전체 흐름**
  - `plan` → 종료 1, shared 행 수준 null
  - levels.json(shared minor estimate)를 tmp에 쓰고 `plan --levels`
    - row1 shared `0.2.2→0.3.0`
    - row2 work-standards `전이` `0.6.0→0.6.1`, `depends_on_rows=[1]`, `layer=2`
    - 종료 1
  - `render --plan -`(파이프)의 출력에 다음 두 줄이 정확히 있습니다.
    - `| 1 | shared | 버전 올림·CHANGELOG·태그 | — | 아니오 |`
    - `| 2 | developer | 버전 올림·CHANGELOG·태그; 범위 갱신: shared >=0.2.0 <0.3 | 1 | 아니오 |`
- [ ] **I2 결정성**: 같은 저장소와 입력으로 `plan`을 두 번 돌리면 stdout이 바이트 단위로 같습니다. `render`도 같습니다.
- [ ] **I3 읽기 전용**: I1~I11의 모든 명령 뒤 픽스처의 `git status --porcelain --ignored`가 명령 전과 같습니다. 명세가 없는 픽스처에는 `release-flow.toml`이 생기지 않습니다.
- [ ] **I4 제공자 먼저**: shared↔ws 상호 의존 명세 → `plan` 종료 4, `rows==[]`, provider-first block detail `"shared → work-standards → shared"`. `validate` 종료 4, error code `cycle`.
- [ ] **I5 소비자 범위**
  - 범위를 `">=0.2.0 <0.4"`로 바꾸면 levels minor 뒤 ws는 행이 아니라 `unchanged`에 들어가고, reason에 `"제공자 shared 0.3.0이 범위"`가 들어 있습니다.
  - levels major(0.x, pre_1_0_breaking minor) → shared `0.3.0`
- [ ] **I6 버전 정본 한 곳**: `shared/package.json`(version 0.2.3)을 추가 → `plan` 종료 4, single-source block target `shared`
- [ ] **I7 한 커밋 한 단위**: `developer/sub/.claude-plugin/plugin.json`을 세 번째 단위로 명세에 추가 → one-commit-one-unit warn, 종료가 1 이상
- [ ] **I8 변경 후 버전 그대로**: I1의 첫 `plan`에서 changed-same-version이 warn이고 target이 `shared`입니다.
- [ ] **I9 소유권 병합**
  - 명세에 shared `current="0.0.9"`, 실제 0.2.2 → plan.json `mismatches`에 `{"unit":"shared","field":"version.current","authored":"0.0.9","scanned":"0.2.2"}`. 변경 행의 `from`은 `"0.2.2"`.
  - 명세 파일 바이트는 실행 전후가 같습니다.
- [ ] **I10 planned→existing 전이**: 명세에 `status="planned"`인 단위 `newpkg`(path에 package.json 0.1.0이 이미 있음) → `newpkg`는 `신규` 행이 아니고 existing으로 다뤄집니다(태그가 없으면 `no-baseline` 질문, 종료 3).
- [ ] **I11 종료 코드 0~4**
  - 0: 태그 뒤 변경이 없는 `two-units`
  - 1: I1 첫 단계
  - 2: `plan --levels 없는파일`, 그리고 `duplicate-id` 명세
  - 3: `.git` 없이 복사한 픽스처(`git-unavailable`). 또는 shared plugin.json을 깨진 JSON으로(`manifest-unreadable`)
  - 4: I4
- [ ] **I12 명세 없음**: `release-flow.toml`을 지운 `two-units` → `plan`의 `mode=="existing"`, `spec_source=="inferred"`, `no-spec` 질문이 있음
- [ ] **I13 신규 모드**
  - 빈 디렉터리에서 `plan --repo` → 종료 3, `mode=="new"`, `new-mode` 질문
  - `templates/release-flow.toml` 내용을 stdin으로 `validate --spec -` → 종료 0
  - 단위 두 개(planned, 의존 범위 `default_range` 값)를 stdin으로 `plan --spec -` → 모든 행 `신규`, `→ 0.1.0`
  - 이 결과를 `render`하면 `## 구조안`과 `| 단위 | 디렉터리 | 매니페스트 | 초기 버전 | 분리 근거 |`가 `## 작업 분해`보다 앞에 있습니다.
- [ ] **I14 scan 왕복**: 명세 없는 `two-units`에서 `scan`의 stdout을 `validate --spec -`에 넣으면 종료 0이고, scan 출력에 `current` 문자열이 없습니다.
- [ ] **I15 uv 실행**: `uv run --script release-flow/skills/release-flow/scripts/release_flow.py --help` → 종료 0 (`test_uv_script_smoke`)

## 재사용
없습니다. 조사 Q7에서 버전 범위 판정·TOML 쓰기·스키마 검증·위상 정렬을 하는 사내 라이브러리를 찾지 못했습니다. 저장소 안에도 가져다 쓸 함수가 없습니다. `shared/skills/review-packet/scripts/exaone_review.py`는 PEP 723 머리와 `uv run --script` 실행 관례만 참고하고, 코드는 가져오지 않습니다.

### 쓸 것
| 행 | 경로·import | 공개 이름·시그니처 | 버전(사내 라이브러리면 태그) |
|---|---|---|---|
| — | 없음 | — | — |

### 추출할 것
| 추출 행 | 지금 위치 | 옮길 위치 | 공개 API | 쓰는 행 | 근거(O6) |
|---|---|---|---|---|---|
| — | 없음 | — | — | — | — |

## 의존성 변경
- 행 1–5: packaging@26.4 (범위 `>=26.4,<27`) — 용도: 런타임 — 설치 디렉터리: `release-flow/skills/release-flow` — `release-flow/skills/release-flow/pyproject.toml`(새로 만듦, 계약 C0), `release-flow/skills/release-flow/uv.lock`(새로 만듦) — 근거: 조사 Q1
- 행 1–5: pydantic@2.14.4 (범위 `>=2.14.4,<3`) — 용도: 런타임 — 설치 디렉터리: `release-flow/skills/release-flow` — 위와 같은 파일 — 근거: 조사 Q3
- 행 1–5: tomli-w@1.2.0 (범위 `>=1.2.0,<2`) — 용도: 런타임 — 설치 디렉터리: `release-flow/skills/release-flow` — 위와 같은 파일 — 근거: 조사 Q4
- 행 1–5: pytest@9.2.0, ruff@0.17.6, mypy@2.4.1 — 용도: 개발 — 설치 디렉터리: `release-flow/skills/release-flow` — `pyproject.toml`의 `[dependency-groups].dev`, `uv.lock` — 근거: 재조사(2026-12-09) — pytest 9.2.0·mypy 2.4.1은 요구 파이썬 >=3.10, ruff 0.17.6은 wheel 최소 요구 >=3.7(3.11 지원 기간은 문서에 명시 없음)
- 행 5: packaging·pydantic·tomli-w(위와 같은 범위 문자열) — 용도: 런타임 — 설치 디렉터리: 해당 없음(④-1이 설치하지 않습니다. 행 5가 PEP 723 헤더에 적고 `uv lock --script`로 잠금 파일을 만듭니다) — `release-flow/skills/release-flow/scripts/release_flow.py`(헤더), `release-flow/skills/release-flow/scripts/release_flow.py.lock`(새로 만듦) — 근거: 조사 Q1·Q3·Q4·Q5
- 통합: 추가 패키지 없음 — 용도: 통합 — 설치 디렉터리: `release-flow/skills/release-flow`(그 개발 환경의 pytest를 씀) — 바뀌는 파일 없음. 시스템 요구: `git`, `uv`

④-1이 할 일의 순서:
1. 디렉터리를 만듭니다.
2. C0 내용으로 `pyproject.toml`과 `.gitignore`를 씁니다.
3. `uv lock`, `uv sync`를 돌립니다.
4. `uv run --frozen pytest --version`, `ruff --version`, `mypy --version`으로 확인합니다.

C0에 `build-system`이 없는 상태로 `uv sync`가 되는지는 확인하지 못했습니다. 실패하면 ④-1에서 보고합니다.

## 보안 경계
- **사용자 저장소 파일이 입력입니다.** `release-flow.toml`, 매니페스트 4종, implicit_rules가 읽는 파일은 모두 외부 입력이고 경계에서 pydantic(`extra="forbid"`)과 `validate_spec`으로 검증합니다. 1 MiB 넘는 파일은 건너뜁니다.
- **명세 값이 git 인자로 갑니다.** rev(baseline, 태그)와 path가 subprocess 인자가 됩니다. 리스트 인자, `shell=True` 금지, `--` 구분자, `-`로 시작하는 rev 거절, NUL·개행 거절, `unit.path`·`version.file`의 절대 경로·`..` 거절(`unsafe-path`)로 막습니다. 경로를 문자열로 이어 붙여 셸에 넘기지 않습니다.
- **사용자 정규식을 실행합니다.** `implicit_rules.pattern`은 저장소 파일에 대해 돕니다. 컴파일 검증, 파일 크기 상한을 둡니다. 정규식 실행 시간 상한은 1차에서 두지 않습니다(Q10).
- **LLM 출력이 입력입니다.** `levels.json`은 모델이 씁니다. 모델이 바꿀 수 있는 것은 「수준」으로 한정합니다(C12, D18). 계약 불일치 행의 모델 추정은 받지 않습니다.
- **출력 경계.** 마크다운 렌더는 저장소에서 온 문자열(why, path, note)의 `|`·개행을 이스케이프합니다. 저장소 문서 속 지시문 같은 문장은 데이터로만 다룹니다(SKILL.md에 명시).
- **신규 모드의 파일 쓰기.** 승인 뒤 메인 대화가 저장소 루트 `release-flow.toml` 한 파일만 씁니다. 스크립트에는 쓰기 경로가 없습니다.
- 비밀값은 다루지 않습니다.
- 위 경계 때문에 보안 리뷰는 생략할 수 없습니다.

## 열린 질문
- Q1 (승인된 plan-format 문서 확장): 「수준」의 근거 표지에 `user`(사람이 고름, 렌더는 `[사용자]`)를 더했습니다. D8의 "사람이 고른다"를 plan.json에 담을 자리가 문서에 없었습니다. 이대로 확정할까요? 아니면 사람 선택도 `estimate`로 둘까요?
- Q2 (스키마 §4 해석): baseline은 "항상 다시 계산해 덮어씀"이지만, 태그를 못 찾으면 저작값(존재하는 rev일 때)을 유지하게 했습니다. 태그가 없는 저장소에서 사람이 커밋으로 기준을 줄 길을 남기려는 것입니다. 이대로 둘까요?
- Q3: npm `^0.2.0`, `workspace:*`, Cargo `"0.2"` 같은 범위는 D20 밖이라 consumer-range에서 `warn`("범위 해석 불가")로만 다룹니다. npm·Cargo 저장소에서는 경고가 늘어납니다. 2차에 `^`를 정규화할까요?
- Q4: 승인된 설계 문서와의 차이를 문서에 반영할지 정해 주세요. 차이는 다음과 같습니다.
  - plan.json에 `spec_source`, `verify`, `changed_files`, `range_updates`, `structure`를 더함
  - `open_questions`를 객체 목록으로 둠
  - verdict에 `unverified`를 더함
  - 스키마 문서에 D20 범위 문법을 덧붙이는 일(layout 문서 「남은 일」)
  
  repo-docs 기준상 승인된 설계 문서는 documenter가 고치지 않으므로, 문서 개정 여부는 사용자가 정합니다.
- Q5: 판정 우선순위를 `차단(4) > 확인 못 함(3) > 경고(1)`로 정했습니다. "명세도 매니페스트도 없음"(신규 모드 진입)은 종료 3으로 정했습니다. 이 두 결정을 확인해 주세요.
- Q6: 개발 전용 `release-flow/skills/release-flow/pyproject.toml`(version 0.1.0)은 이 저장소를 명세 없이 스캔하면 별도 단위 `release-flow-dev`로 잡히고, 경로 포함 경고가 납니다. 명세를 쓰면 영향이 없습니다. 감수할까요?
- Q7: 「미정」 표현은 planned 단위의 `version.file` 부재 하나만 다룹니다. 다른 필드의 미정 표현(예: 의존 방향 미정)이 필요할까요?
- Q8: `.json`·`.toml` 밖의 버전 파일(예: `VERSION` 텍스트 파일)은 1차에서 읽지 못하고 `manifest-unreadable`(종료 3)이 됩니다.
- Q9: 해소됨 — S3가 로컬 시험에서 통과했습니다(아래 「해소됨」 참고).
- Q10: implicit_rules 정규식 실행 시간 상한(ReDoS 대비)이 1차에 필요할까요?
- 해소됨(재조사 2026-12-09): 개발 도구 버전은 pytest 9.2.0, ruff 0.17.6, mypy 2.4.1로 고정했습니다. 설정 옵션(`[tool.ruff]` line-length·target-version, `[tool.mypy]` strict·mypy_path·explicit_package_bases)은 해당 버전 문서에서 유효합니다. pydantic mypy 플러그인은 필수가 아니며 1차는 켜지 않습니다(과거 `explicit_package_bases`와의 크래시 이슈 #5191이 닫힌 상태이나 2.14.x 재현은 확인하지 못함). 확인 못 함: mypy 2.4.1 릴리스 날짜, ruff 0.17.6의 3.11 지원 기간, mypy 2.4.1과 pydantic 2.14.4 조합의 실제 호환(행 1·5 verify가 확인).
- 해소됨(로컬 시험, uv 0.9.21, 임시 디렉터리): 상위에 `pyproject.toml`이 있어도 `uv run --script`가 PEP 723 헤더 의존성으로 돌고 `sys.path[0]`이 스크립트 디렉터리이며 형제 패키지 `rf`를 import합니다(S4 통과). `uv lock --script`는 `x.py.lock`을 만들고 이후 `uv run --script`와 `--locked`가 동작합니다(S3 통과, Q9 해소). `build-system` 없는 `pyproject.toml`에서 `uv sync`가 되고 `pythonpath = ["scripts"]`로 `rf`를 import하는 pytest가 통과합니다. 행 1의 S3·S4는 본 구현 환경에서 재확인하는 용도로 남깁니다.

---

참고한 파일:
- /Users/yarang/working/02_tools_mcp/skills_for_work/docs/plans/2026-12-09-release-flow-schema.md
- /Users/yarang/working/02_tools_mcp/skills_for_work/docs/plans/2026-12-09-release-flow-plan-format.md
- /Users/yarang/working/02_tools_mcp/skills_for_work/docs/plans/2026-12-09-release-flow-new-mode.md
- /Users/yarang/working/02_tools_mcp/skills_for_work/docs/plans/2026-12-09-release-flow-skill-layout.md
- /Users/yarang/working/02_tools_mcp/skills_for_work/shared/skills/review-packet/scripts/exaone_review.py
- /Users/yarang/working/02_tools_mcp/skills_for_work/.claude-plugin/marketplace.json
- /Users/yarang/working/02_tools_mcp/skills_for_work/README.md
- /Users/yarang/.claude/plugins/cache/skills-for-work/work-standards/0.6.0/skills/verify/scripts/verify.sh

마지막 파일(verify.sh)에서 설계를 바꾼 사실이 하나 있습니다. 매니페스트 없는 스크립트 폴더에서는 verify가 pytest를 `uv run --no-project --with pytest`로 돌립니다. 그 환경에는 packaging·pydantic이 없어 `rf` 모듈 테스트가 import에서 깨지므로, 개발 전용 `pyproject.toml`과 `uv.lock`을 두는 구성(C0)을 택했습니다.

---

## 계약 보완 (행 1 ⑤ 보고서의 「계약 문제」에 대한 확정, 2026-12-09)

tester가 행 1에서 모호하다고 보고한 항목을 메인 대화가 확정합니다. 모두 설계 판단이며 새 조사가 필요하지 않습니다. 행 1의 테스트와 구현의 기준입니다.

| # | 대상 | 확정한 동작 |
|---|---|---|
| A1 | `read_value`: 키는 있으나 값이 문자열이 아님 (예: `"version": 1`) | `None`을 돌려줍니다. 버전은 문자열이어야 하고, `None`은 호출한 쪽에서 `manifest-unreadable` 질문으로 이어집니다. 예외는 내지 않습니다 |
| A2 | `read_value`: 점 구분 key의 중간이 표가 아님 (예: `project = 1`에서 `project.version`) | `None` |
| A3 | `read_package_name` | `file`이 `MANIFEST_KINDS`의 file과 정확히 같을 때만 그 `name_key`로 읽습니다. 4종 밖이거나 이름이 문자열이 아니거나 없으면 `None` |
| A4 | `declared_dependencies`의 file 판별 | `MANIFEST_KINDS`의 file과 정확히 같을 때만 처리하고, 그 밖은 `[]`. `.claude-plugin/plugin.json`은 항상 `[]` |
| A5 | `normalize_name` | 소문자로 바꾸고 앞의 `@`를 제거한 뒤, 정규식 `[/\-_.]+`(연속된 구분자 전부)를 `-` 하나로 바꿉니다. 예: `"a/.b"` → `"a-b"`, `"@x/My_Pkg"` → `"x-my-pkg"` |
| A6 | PEP 440으로 못 읽는 입력 | `canonical`, `range_contains`, `level_between`, `default_range`, `bump`는 `packaging.InvalidVersion`을 밖으로 내지 않고 모두 `VersionFormatError`로 바꿉니다 |
| A7 | pyproject 의존 범위 | 정규식으로 잡은 범위 문자열의 앞뒤 공백만 제거합니다(`strip`). `normalize_range`는 적용하지 않고 원문을 보존합니다. 비면 `None` |

### 행 2 계약 보완 (2026-12-09)

| # | 대상 | 확정한 동작 |
|---|---|---|
| A8 | 글롭 일치 함수의 위치 | C8의 글롭 일치 규칙을 `rf/scan.py`의 공개 함수 `def glob_match(rel: str, pattern: str) -> bool`로 둡니다. `rel`은 단위 기준 상대 posix 경로입니다. `fnmatchcase(rel, pattern)`이거나, `pattern`이 `"**/"`로 시작하고 `fnmatchcase(rel, pattern[3:])`이면 True입니다(`*`는 `/`도 맞춥니다). 행 4의 `impact.py`는 이 함수를 `from rf.scan import glob_match`로 씁니다 |

### 행 2 계약 보완 2 (구현·테스트 결과에서 확정, 2026-12-09)

| # | 대상 | 확정한 동작 |
|---|---|---|
| A9 | `to_toml` | `None`뿐 아니라 **빈 배열·빈 표도 제거**합니다. 예: 추정만 한 명세는 `mirrors`, `depends_on`, `externals`, `implicit_rules` 키가 출력에 없습니다. `parse_spec`으로 다시 읽으면 기본값(`[]`)이 채워져 원래 명세와 같아야 합니다 |
| A10 | `infer_spec`의 단위 순서 | `path`의 posix 문자열 오름차순입니다. 저장소 루트(`path == "."`) 단위가 있으면 **맨 뒤**에 둡니다. 예: `[("deep","deep/nested"), ("root",".")]` |

### 구현 후 확정·개정 (⑧ 리뷰와 구현 결과, 2026-12-10)

| # | 대상 | 확정한 내용 |
|---|---|---|
| A11 | I5 문구 | reason의 정본은 C13 규칙 10(`; 제공자 <p> <to>가 범위 <range> 충족`)입니다. I5의 `"제공자 shared 0.3.0이 범위"`는 그 부분 문자열로 읽습니다 |
| A12 | 파일 경계(행 5) | C12·C13의 pydantic 모델과 `dump_plan`·`load_plan`은 `rf/planmodel.py`에 있고, `rf/plan.py`가 같은 이름을 다시 내보냅니다. `rf/render.py`는 `rf.planmodel`만 import합니다 |
| A13 | `^` 범위 | `^`는 매니페스트에서 읽은 선언 범위에서만 경고(`범위 해석 불가`)입니다. 명세의 `depends_on.range`에 쓰면 `invalid-range` 오류(종료 2)입니다. Q3와 행 6 문구를 이렇게 읽습니다 |
| A14 | 템플릿 검증 | `tag_format`·`commit_scope`에서 서식 지정(`{id:...}`)과 변환 지정자(`{id!r}`)는 `invalid-template` 오류입니다 |
| A15 | git | 모든 git 호출에 `-c core.fsmonitor=false`를 붙입니다. 경로 기준은 `--repo`입니다(하위 디렉터리면 `rev-parse --show-prefix`로 보정). 커밋 없는 저장소는 `plan.head`가 null입니다 |
| A16 | `manifest-unreadable` | 정본의 파싱 실패와 정본 버전의 PEP 440 위반, 보조 매니페스트의 파싱 실패를 이 질문으로 알립니다(단위 지정, unverified). 보조 매니페스트 값의 형식은 검사하지 않습니다(A23에서 정정) |
| A17 | `rf.versions` | 공개 함수 `check_version_format(text) -> None`(실패 시 `VersionFormatError`, 네 자리 release 포함)이 추가됐습니다 |
| A18 | 알려진 제한 | (ReDoS는 A19~A22, `impact._baseline_version`의 비PEP 440 버전은 A24로 해소됨) 남은 제한은 저작 baseline이 `-`로 시작하면 종료 3인 점과 심볼릭 링크 추적입니다 |

### ReDoS 방어 (2026-12-10, 사용자 승인: `regex` 패키지 추가)

| # | 대상 | 확정한 내용 |
|---|---|---|
| A19 | 의존성 | 런타임 의존성에 `regex>=2026.12.8,<2027`(확인 버전 2026.12.8)을 더했습니다. `pyproject.toml`·`uv.lock`·`release_flow.py` PEP 723 헤더·`release_flow.py.lock`에 반영됐습니다 |
| A20 | 정규식 엔진 | `implicit_rules[].pattern`은 표준 `re`가 아니라 `regex`로 컴파일하고 실행합니다. `validate_spec`도 `regex.compile`로 검사합니다(구문 오류·`unit` 그룹 없음은 기존대로 `invalid-pattern`) |
| A21 | 시간 상한 | 규칙·파일 한 쌍의 매칭마다 `timeout=2.0`초를 씁니다(`rf/scan.py`의 상수 `RULE_TIMEOUT_SECONDS`). `TimeoutError`가 나면 그 규칙은 남은 파일에 더 적용하지 않고(규칙당 최대 한 번의 대기), 단위에 `rule-timeout` 질문(unverified, unit=그 규칙이 적용된 단위, message에 규칙 이름과 파일)을 남깁니다. 다른 규칙·단위는 계속 처리합니다. 질문이 있으므로 종료 코드는 3 이상입니다 |
| A22 | `QuestionCode` | `rule-timeout`을 추가합니다(unverified). C3의 개수는 warn 9개, unverified 5개가 됩니다 |

### 외부 검토 반영 (2026-12-10, Antigravity code·security)

| # | 대상 | 확정한 내용 |
|---|---|---|
| A23 | `manifest-unreadable` 범위 | A16을 코드 동작에 맞춰 정정합니다. PEP 440 검사는 정본 버전에만 적용하고, 보조 매니페스트는 파싱 실패만 질문으로 냅니다 |
| A24 | 버전 비교 | `baseline_version`과 `current`는 `rf.versions.canonical`로 정규화해 비교합니다(`v0.2.2`와 `0.2.2`는 같은 버전). baseline 시점 버전이 PEP 440이 아니면 `impact._baseline_version`은 None을 돌려주고(경고 로그), `changed-same-version`은 unverified입니다 |
| A25 | `externals[].id` | `units[].id`와 같은 규칙(`invalid-id`)을 적용하고, 중복 판정은 units와 externals를 합쳐서 합니다(`duplicate-id`, loc `externals[i].id`) |
| A26 | `infer_spec`의 id | 항상 `^[a-z0-9][a-z0-9._-]*$`에 맞고 고유합니다. 선행 `._-`를 떼고, 비면 path에서 만들며, 겹치면 `-2` 같은 접미사를 붙입니다 |
| A27 | C3·C11 질문 코드 | `provider-level-pending`과 `external-version-unknown`은 `QuestionCode`에 정의돼 있지만 **`open_questions`에는 내지 않습니다**. 두 경우는 해당 `CheckResult`(warn)의 `detail`로만 알리고, plan.json의 `checks`와 `warnings`가 정본입니다. C11 표의 "`warn`과 `external-version-unknown`"은 "`warn` 결과이고 detail에 `external-version-unknown`을 적는다"로 읽습니다. 이 둘은 열린 질문이 아니라서 종료 3을 만들지 않습니다 |

## 실사용 시험 반영 설계 (2026-12-11, 승인 대기)

이 저장소(`skills_for_work`)에 `scan`·`plan`을 돌린 결과에서 나온 개선 3건입니다. 모두 1차 범위(읽기 전용) 안이고 새 의존성은 없습니다. 실제 시험에서 중첩 단위 `release-flow`(plugin.json)와 `release-flow/skills/release-flow`(pyproject.toml)가 둘로 잡혀 `one-commit-one-unit` 경고가 났고, baseline에 없던 단위는 "확인 못 함"으로 처리됐으며, `level-needs-*` 질문이 변경 파일 목록을 표와 똑같이 반복했습니다.

### 설계 결정

| # | 대상 | 확정할 내용 |
|---|---|---|
| A28 | 중첩 매니페스트 → 미러 (C8 발견) | `infer_spec`에서 단위 후보 B의 path가 다른 후보 A의 path 아래에 있고, ① B의 정본이 `plugin.json`이 아니고 ② A·B 모두 버전을 읽을 수 있고 ③ **두 버전 값이 같으면** B는 단위가 아니라 A의 미러로 둡니다. A의 `version.mirrors`에 `file = <B.path에서 A.path를 뗀 상대 경로>/<B.file>`, `key = B.key`를 더합니다(예: `skills/release-flow/pyproject.toml`, `project.version`). 값이 다르거나 B가 `plugin.json`이면 지금처럼 별도 단위로 두고 `one-commit-one-unit` 경고가 그대로 납니다(I7 유지). 가장 가까운 상위 후보 하나에만 붙입니다 |
| A29 | 중첩 미러의 소유권 | 같은 path의 비정본 매니페스트 미러는 지금처럼 scan 소유입니다. **path에 `/`가 든 미러(중첩 미러)는 저작 소유**입니다. `to_toml(infer_spec)`이 이를 출력에 넣고(`mirrors` 키가 없다는 C8 인수 조건은 "같은 path 미러가 없다"로 좁힙니다), `merge_scan`은 저작된 중첩 미러를 버리지 않고 값을 읽어 `facts.mirror_values`에 더합니다. 읽을 수 없으면 `manifest-unreadable`(A16 방식)입니다. 값 비교와 `single-source`(버전 정본 한 곳) 검사는 같은 path 미러와 똑같이 합니다 |
| A30 | 신규 단위 판정 (C10) | baseline이 있어도 그 커밋에 단위 path 아래 추적 파일이 하나도 없으면 **신규 단위**입니다. `Git`에 `has_path(rev: str, path: str) -> bool`(`git ls-tree -r --name-only <rev> -- <path>`가 비어 있지 않음; 루트 `"."`는 항상 True)를 더합니다. `UnitChange`에 `is_new: bool = False`를 더하고, 신규이면 `baseline_version=None`, `changed_files`는 지금처럼 `base..HEAD` 결과입니다. path는 있는데 매니페스트만 없거나 못 읽는 경우는 신규가 아니고 지금처럼 `baseline_version=None`(확인 못 함)입니다 |
| A31 | 신규 단위 행 (C13) | `is_new` 단위는 `kind="신규"`, `level = Level(value="initial", basis="fact", why="baseline에 없던 단위입니다")`, `current_version`=현재 버전, `proposed`=현재 버전(올리지 않음)으로 행을 냅니다. 수준 질문(`level-needs-*`)을 내지 않고 `levels.json`이 이 단위를 지정하면 `LevelsError`(종료 2, "baseline에 없던 단위")입니다. 이미 올림 행(`already_bumped`)과 구분합니다. 태그·CHANGELOG 칸은 신규 행(planned)과 같은 규칙입니다 |
| A32 | 신규 단위의 불변식 (C11) | `changed-same-version`은 신규 단위를 **통과**로 처리하고 detail에 "baseline에 없던 단위"를 적습니다(확인 못 함이 아님). 신규 단위는 `propagate`의 변경 시작점이 되지 못하지만, 그 단위를 제공자로 쓰는 소비자의 `consumer-range` 판정에는 현재 버전을 제안 버전으로 씁니다 |
| A33 | 수준 질문 문구 (C13) | `level-needs-estimate`·`level-needs-user` 메시지에서 파일 목록을 뺍니다. 새 문구: `"{unit}의 올림 수준이 정해지지 않았습니다 (변경 파일 {n}개, 계약 일치 {k}개)"`. 파일 목록은 행의 `level.why`와 `changed_files`에 이미 있고 모델은 거기서 읽습니다. `UnitChange.summary`는 그대로입니다. SKILL.md의 levels.json 작성 절차에 「파일 목록은 rows[].changed_files에서 읽는다」를 적습니다 |
| A34 | 의존 선언 안내 | 문서만 고칩니다. `plugin.json`에는 의존 필드가 없어 플러그인 간 의존은 스캔되지 않으므로, MANUAL·README에 「의존은 명세 `[[units.depends_on]]`에 직접 적는다」와 예시를 더합니다 |

### 인수 조건

- [ ] A28: 중첩 매니페스트 `A/.claude-plugin/plugin.json`(0.1.0)과 `A/sub/pyproject.toml`(0.1.0) → 단위 1개, `A.version.mirrors == [FileKey("sub/pyproject.toml","project.version")]`. 버전이 다르면(0.1.0, 0.2.0) 단위 2개와 `one-commit-one-unit` warn. 중첩 매니페스트가 `plugin.json`이면 항상 단위 2개. 3단 중첩은 가장 가까운 상위에 붙음. 같은 path 비정본 미러는 기존 동작 그대로
- [ ] A29: `to_toml`이 중첩 미러를 출력하고 `parse_spec`으로 다시 읽어 `validate_spec` 오류 0건. `merge_scan`이 중첩 미러의 현재 값을 `mirror_values`에 담고, 값이 정본과 다르면 `single-source` warn, 파일이 없으면 `manifest-unreadable`. 같은 path 미러를 저작해도 버려지는 규칙은 그대로
- [ ] A30·A31·A32: baseline 커밋에 없던 단위를 둔 저장소 → 행 `kind="신규"`, `level.value="initial"`, 제안 = 현재 버전, 열린 질문 없음, `changed-same-version` 통과, 종료 코드가 신규 행 때문에 3이 되지 않음. baseline에 path는 있고 매니페스트만 없는 단위는 기존처럼 확인 못 함. `levels.json`이 신규 단위를 지정하면 종료 2
- [ ] A33: 수준 미정 단위의 질문 메시지에 파일 이름이 들어 있지 않고 `변경 파일 N개`·`계약 일치 K개`가 들어 있음. `plan.json`의 `rows[].changed_files`는 그대로
- [ ] A34: README·MANUAL에 depends_on 직접 작성 예시가 있음(통합 테스트 `test_plugin_files.py`가 단언하는 문구는 유지)
- [ ] 실제 시험 재현: 이 저장소에서 작업 시작 커밋을 baseline으로 준 명세로 `plan`을 돌리면 release-flow가 신규 행이고 `release-flow-dev` 단위가 없으며 `one-commit-one-unit` 경고가 사라짐(통합 테스트로 합성 저장소에서 재현)

### 작업 분해

| 행 | 디렉터리 | 내용 | 스킬 | 순서 |
|---|---|---|---|---|
| 8 | `release-flow/skills/release-flow/scripts/rf` | A30·A31·A32·A33: `gitq.has_path`, `impact` 신규 판정, `plan`·`checks`·`planmodel` 신규 행, 질문 문구 | python-standards, code-principles | 먼저 |
| 9 | 같은 곳 | A28·A29: `scan`의 중첩 미러 발견·병합, `to_toml` | python-standards, code-principles | 8 뒤(plan.py·scan.py는 파일이 달라 병렬 가능하나 같은 작업 트리라 순차) |
| 10 | `release-flow/`와 `docs/plans/` | A33·A34 문서(SKILL.md, README, MANUAL, new-mode, plans) | repo-docs | ⑧-2 |

- 외부 의존성 변경 없음. 기존 테스트 중 질문 문구·`one-commit-one-unit`·미러 부재를 단언하는 것은 tester가 계약(A28~A33)에 맞게 갱신합니다.
- 보안: 새 입력은 git 경로(`has_path`의 path)뿐이고 기존 `_check_path`·`--` 구분자 규칙을 그대로 씁니다. 중첩 미러의 `file`은 `unsafe-path` 검사(`..`·절대 경로 금지)를 통과해야 합니다.
- 열린 질문: A28의 "값이 같으면 미러" 휴리스틱은 서로 무관한 중첩 패키지가 우연히 같은 버전일 때(예: 둘 다 0.1.0) 잘못 합칠 수 있습니다. 완화책은 ① plugin.json은 합치지 않음 ② `scan` 출력에 합친 사실을 `#` 주석이 아닌 stderr 정보 로그로 남김입니다. 이 위험을 받아들일지 승인 때 정해 주세요.

### 행 8·9 구현 후 확정 (리뷰 반영, 2026-12-11)

| # | 대상 | 확정한 내용 |
|---|---|---|
| A35 | 저장소 밖 링크 | `rf/scan.py`가 읽는 모든 파일(정본·미러·중첩 미러·선언 의존·implicit 규칙·`infer_spec` 발견)은 `realpath`가 저장소 루트의 `realpath` 밖이면 읽지 않고 None으로 취급합니다. 읽지 못한 매니페스트는 `manifest-unreadable`입니다. 저장소 안을 가리키는 링크는 읽습니다. A18의 "심볼릭 링크 추적" 제한은 이것으로 해소됩니다 |
| A36 | 읽을 수 없는 신규 제공자 | 현재 버전을 읽을 수 없는 신규 단위를 제공자로 쓰는 소비자의 `consumer-range`는 "제공자 수준 미정"이 아니라 제공자 id와 현재 버전을 읽을 수 없다는 사실을 warn으로 알립니다. 신규 단위는 `pending`에 들어가지 않습니다. `rf.checks.with_unreadable_new_providers`가 이를 반영합니다 |
| A37 | 신규 행 문구·상수 | `kind="신규"`이고 `level.why`가 `ABSENT_FROM_BASELINE`인 행의 할 일은 "baseline에 없던 단위·올리지 않음(현재 …)"입니다(planned 신규 행은 기존 문구). `ABSENT_FROM_BASELINE`은 `rf/planmodel.py`에 정의하고 `rf/impact.py`가 다시 내보냅니다(A12) |
| A38 | 루트 단위의 접기 | 루트(`.`) 단위가 있으면 그 아래 같은 버전의 비 `plugin.json` 패키지는 모두 루트의 미러로 접힙니다(A28의 결과). 독립 패키지로 두려면 버전을 다르게 하거나 명세에 단위로 직접 적습니다. 문서에 알립니다 |


## baseline 추정 설계 (2026-12-12, 사용자 승인)

다른 세션(「claude-zai 스크립트 -p 중간 출력」)의 재검토 요청입니다. 이 저장소처럼 `release-flow.toml`도 git 태그도 없으면 모든 단위가 `no-baseline`(종료 3)이라 첫 실행에서 계획표가 비어 있습니다. 지금까지는 이것을 **의도된 동작**으로 두었으나(C11·C13), 첫 실행을 막지 않도록 scan이 baseline을 **추정**해 채우고, 추정임을 plan에 드러내는 것으로 바꿉니다. 1차 범위(읽기 전용) 안이고 새 의존성은 없습니다.

### 설계 결정

| # | 대상 | 확정할 내용 |
|---|---|---|
| A39 | 우선순위 | `scan._scanned_baseline`이 세 단계로 찾습니다. ① 현재 버전의 태그(`tag_format`에 `{id}`·현재 버전), ② 존재하는 저작 baseline(rev가 있는 것), ③ **추정**(아래 A40·A41). 앞 단계가 값을 내면 다음은 보지 않습니다. 저작 baseline이 **적혀 있는데 rev가 없으면** 추정하지 않고 지금처럼 `no-baseline`입니다(사용자 오류를 가리지 않음). ③은 저작 baseline이 None일 때만 합니다. `git`이 None이면 추정하지 않습니다 |
| A40 | 추정 ③a: 가장 최근 태그 | 이 단위의 `tag_format`에 맞는 태그를 모아 그중 **PEP 440 버전이 가장 높고 현재 버전 이하인** 것을 baseline으로 합니다(날짜가 아니라 버전으로 고르므로 결정적입니다. 같은 버전이 둘이면 태그 문자열 오름차순 마지막). 태그에서 버전을 뽑는 방법: `tag_format`에 `{id}`는 단위 id로, `{version}`은 표식 문자로 채워 얻은 앞·뒤 문자열을 태그의 앞·뒤와 비교하고 가운데를 버전 후보로 씁니다(정규식을 만들지 않으므로 ReDoS 위험이 없음). 버전이 PEP 440이 아니거나 현재보다 높은 태그는 무시합니다 |
| A41 | 추정 ③b: 버전을 정한 커밋 | ③a가 없으면 정본 매니페스트(`version.file`)를 건드린 커밋을 새것부터 최대 100개 가져와(`Git.file_commits(path, limit)`) 각 커밋의 버전을 `impact._baseline_version`과 같은 방법으로 읽습니다. 새것부터 버전이 **현재와 같은 동안** 이어지다 처음 달라지는 직전 커밋, 곧 **현재 버전을 정한 커밋**이 baseline입니다. 이력 끝(100개 미만으로 끝남)까지 같으면 가장 오래된 커밋(단위 도입 커밋)입니다. 추정하지 않는 경우(질문으로 남김): 가장 새 커밋의 버전이 이미 현재와 다름(커밋하지 않은 올림), 읽지 못하거나 PEP 440이 아닌 커밋을 만남, 100개를 넘도록 같음, 얕은 저장소(`Git.is_shallow()`)에서 이력 끝에 닿음 |
| A42 | git 호출은 gitq에만 | `Git` 프로토콜에 `file_commits(path: str, limit: int) -> list[str]`(`git log --format=%H --max-count=N -- <path>`, 새것부터, 병합 제외 안 함·`--first-parent` 없음)과 `is_shallow() -> bool`(`git rev-parse --is-shallow-repository`)을 더합니다. 기존 `_check_path`·`--` 규칙을 씁니다. 추정 로직은 새 모듈 `rf/baseline.py`에 두고 `scan.py`는 그것을 부르기만 합니다(scan.py가 800줄 상한에 가깝습니다) |
| A43 | 추정은 사실이 아님 | `Plan`에 `baseline_inferences: list[BaselineInference]`를 더합니다(`unit`, `baseline`(전체 sha 또는 태그), `source`(`"tag"` \| `"version-commit"`), `evidence`(예: `"태그 shared-v0.2.2 (가장 높은 버전)"`, `"버전 키를 0.3.0으로 정한 커밋 f20de78"`)). 추정이 하나라도 있으면 plan의 `verdict`는 **최소 warn**(종료 1)이고 pass(0)가 될 수 없습니다. 추정 때문에 unverified·block이 되지는 않습니다. 스키마 버전은 1 그대로(필드 추가). `render`는 표 아래 「추정한 baseline」 절을 냅니다: 단위, baseline, 근거 |
| A44 | 저장하지 않음 | 추정한 baseline은 `release-flow.toml`(`to_toml`)에 쓰지 않습니다. 쓰면 다음 실행에서 저작 baseline(②)으로 보여 추정 표시가 사라지고, 오래된 추정이 사실처럼 굳기 때문입니다. `ScanResult`가 `inferred_baselines`를 따로 들고 `plan`이 A43으로 옮깁니다. 사용자가 추정을 받아들이면 `version.baseline`에 직접 적습니다(저작, ②) |
| A45 | 추정 실패 | ③이 값을 못 내면 지금처럼 `no-baseline` 질문입니다. 메시지에 이유를 더합니다: `"{unit}에 baseline이 없어 변경을 비교할 수 없습니다 (태그가 없고 버전을 정한 커밋도 찾지 못했습니다: {이유})"`. 이유는 위 A41의 "추정하지 않는 경우" 문구입니다 |
| A46 | 오타 | `templates/release-flow.toml` 17행 「든습니다」→「듭니다」. 코드 변화 없음 |

### 인수 조건

- [ ] A39: 현재 버전의 태그가 있으면 추정하지 않고 그 태그를(`baseline_inferences` 없음). 저작 baseline이 있고 rev가 있으면 그것을. 저작 baseline이 적혀 있는데 rev가 없으면 추정하지 않고 `no-baseline`
- [ ] A40: 태그 `a-v0.1.0`·`a-v0.2.0`, 현재 0.3.0 → baseline `a-v0.2.0`(source `tag`). 현재 0.1.5 → `a-v0.1.0`. 버전이 현재보다 높은 태그와 PEP 440이 아닌 태그는 무시. `tag_format`이 `v{version}-{id}`처럼 `{version}`이 앞에 와도 동작
- [ ] A41: 매니페스트 이력 0.1.0(c1) → 0.2.0(c2) → 파일은 c3·c4에서 같은 0.2.0 → baseline c2. 이력이 모두 같은 버전이고 100개 미만이면 가장 오래된 커밋. 가장 새 커밋 버전이 현재와 다르면(미커밋 올림)·읽지 못하는 커밋·100개 초과·얕은 저장소의 이력 끝이면 추정하지 않고 이유가 든 `no-baseline`
- [ ] A42: `file_commits`·`is_shallow`가 `Git` 프로토콜과 `SubprocessGit`에 있고, 가짜 Git으로 시험 가능. git 호출이 `gitq.py` 밖에 새로 생기지 않음(기존 경계 시험이 통과)
- [ ] A43: 추정이 있는 plan은 `verdict == "warn"` 이상이고 `baseline_inferences`에 단위·baseline·source·evidence가 있음. 추정이 없는 plan은 필드가 빈 목록이고 기존 출력(snapshot)과 같음. `plan.json`이 스키마 1로 다시 읽힘
- [ ] A44: 추정이 있는 저장소에서 `to_toml` 출력에 추정한 baseline 값이 없음. 같은 저장소를 두 번 돌려 `plan.json`이 바이트 단위로 같음(결정성)
- [ ] A45: `no-baseline` 메시지에 이유가 듦
- [ ] A46: 템플릿 17행에 「듭니다」
- [ ] 실제 시험: 이 저장소(`release-flow.toml`·태그 없음)에서 `plan --repo .`가 **6개 단위 모두** baseline을 추정하고(`baseline_inferences` 6건) 계획표가 비어 있지 않음. 종료 코드는 기존 규칙(C11·C13)을 따르며 **baseline 추정 때문에 3이 되지 않고 추정이 있으면 최소 1**입니다(구현 후 실측: 이 저장소에서 수준 미정 질문 5건이 있어도 종료 1입니다. 수준 질문(`level-needs-*`)은 종료 3을 만들지 않습니다. 종료 3은 확인 못 함 check나 `no-baseline` 같은 unverified 질문에서 납니다)

### 작업 분해

| 행 | 디렉터리 | 내용 | 스킬 | 순서 |
|---|---|---|---|---|
| 11 | `release-flow/skills/release-flow/scripts/rf` | A39~A45: `gitq.file_commits`·`is_shallow`, 새 `rf/baseline.py`, `scan`의 호출, `planmodel.Plan.baseline_inferences`, `plan`의 verdict 하한, `render`의 「추정한 baseline」 절, `no-baseline` 메시지 | python-standards, code-principles | 먼저 |
| 12 | `release-flow/`와 `docs/plans/` | A43~A46 문서(SKILL.md, README, MANUAL, new-mode, plans의 plan-format·schema)와 템플릿 오타 | repo-docs | ⑧-2 |

- 외부 의존성 변경 없음. 기존 테스트 중 「baseline이 없으면 no-baseline」을 단언하는 것은 tester가 계약(A39·A45)에 맞게 갱신합니다(태그도 이력도 없는 입력으로).
- 보안: 새 입력은 git 경로(`file_commits`의 path)뿐이고 기존 `_check_path`·`--` 구분자 규칙을 그대로 씁니다. 태그 문자열은 정규식에 넣지 않고 앞·뒤 문자열 비교만 합니다.
- 열린 질문: (1) 추정이 있으면 종료 1로 고정하는 것(A43)이 첫 실행에서 너무 보수적인지: 근거를 사람이 한 번 확인하도록 하려는 의도입니다. (2) A41의 상한 100은 단위당 `git show` 최대 100번입니다. 6개 단위면 600번 이내이고 첫 실행에만 쓰이지만 큰 저장소에서는 느릴 수 있습니다. (3) A41은 「버전을 정한 이후의 모든 변경」을 아직 올리지 않은 변경으로 봅니다. 버전을 올린 커밋 뒤에 릴리스(태그·배포)가 따로 있었던 저장소에서는 이미 배포된 변경을 다시 올려야 하는 변경으로 보여 줄 수 있고, 이것이 추정이 사실이 아닌 이유입니다.

### 행 11 ⑤ 보고서의 「계약 문제」에 대한 확정 (2026-12-12)

| # | 대상 | 확정한 내용 |
|---|---|---|
| A47 | `file_commits`의 경로 | 선행 `-` 경로는 거절하지 않습니다. `has_path`와 같이 `--` 구분자 뒤 경로로 허용합니다. 거절(`GitError`)은 기존 `_check_path`대로 빈 값·NUL·개행뿐입니다 |
| A48 | 이력 끝 판정 | `file_commits(path, limit)`가 `limit`개보다 **적게** 돌려줬을 때만 「이력 끝에 닿음」입니다. 정확히 `limit`개이고 모두 현재 버전과 같으면 이력 끝인지 알 수 없으므로 추정하지 않고 이유 「이력이 100개를 넘어 이어집니다」로 `no-baseline`입니다(99개까지 같음 → 성공, 100개 같음 → 실패, 100번째에서 달라짐 → 성공) |
| A49 | `render` | C14 `- 판정:` 줄은 `verdict` 필드와 늘 일치합니다: 경고 수에 `len(baseline_inferences)`를 더하므로 추정만 있으면 「경고 N」입니다. 「추정한 baseline」 절은 요약 줄 뒤 계획표 아래의 마크다운 표(열: `단위 \| baseline \| 근거`)이고 `baseline_inferences`가 비면 절 전체를 생략합니다. 값의 `\|`·개행은 이스케이프합니다(기존 표와 같음) |
| A50 | 추정값의 위치 | `merge_scan`은 추정한 baseline을 `result.spec`의 해당 단위 `version.baseline`에 채우고(그래야 `impact`가 읽음), 같은 내용을 `ScanResult.inferred_baselines`(단위, baseline, source, evidence)에 둡니다. `plan`이 이것을 `Plan.baseline_inferences`로 옮깁니다. `to_toml`은 `infer_spec`의 결과에만 쓰이고 `infer_spec`은 추정하지 않으므로 추정값은 명세 파일에 나가지 않습니다 |
| A51 | I10 통합 시험 | `integration/release-flow`의 I10(planned→existing 전이, 태그 없음)은 이제 단위 도입 커밋을 baseline으로 추정하므로 `no-baseline`(종료 3)이 아니라 추정 baseline과 `baseline_inferences` 1건을 기대하도록 갱신합니다(통합 범위 tester) |

### 행 11 리뷰 반영 (code·security, 2026-12-12)

CRITICAL·HIGH 지적은 없었고, 채택한 4건입니다.

| # | 대상 | 확정한 내용 |
|---|---|---|
| A52 | 읽을 수 없는 이력 (MEDIUM) | 과거 커밋의 매니페스트가 깊게 중첩돼 `RecursionError`를 내거나 버전이 수천 자라 `ValueError`(정수 변환 상한)를 내도 실행이 죽지 않습니다. `rf.manifests`의 파싱은 `RecursionError`를 `ManifestParseError`로, `rf.versions`의 버전 검사는 `ValueError`를 `VersionFormatError`로 바꿔 던집니다(`scan`의 현재 버전 읽기도 같이 막힘). `baseline_version`은 이를 「읽을 수 없음」(None)으로 두고 A41의 이유 문구를 씁니다 |
| A53 | 읽는 크기 상한 (MEDIUM) | 과거 커밋의 매니페스트 본문이 1 MiB(1048576바이트)를 넘으면 읽을 수 없음으로 봅니다(A41 「읽지 못하는 커밋」과 같은 처리). 횟수는 이미 100으로 제한됩니다 |
| A54 | `file_commits` 출력 위생 (LOW) | `git log`에 `--no-show-signature --no-color`를 붙여 사용자의 `log.showSignature`·색 설정이 `%H` 출력에 줄을 섞지 못하게 합니다. 출력의 각 줄이 40·64자리 16진 sha가 아니면 `GitError`입니다 |
| A55 | 태그 후보 버전 (MEDIUM) | 태그에서 뽑은 후보는 `packaging.Version`이 받아들이고 **정규형일 때만**(`str(Version(c)) == c`) 후보입니다. `v1.0.0`·`1.0-1`·`1.0_dev1` 같은 비정규 표기는 무시합니다(현재 버전의 형식 검사와 같은 기준) |

보류(코드 변경 없음): 태그·`evidence`의 마크다운 서식 문자 이스케이프(기존 셀과 같은 수준), `file_commits` 경로의 git 경로 명세 문법(저작 명세에서 오는 신뢰 입력), `assert`의 `-O` 제거(논리상 항상 참), `_finish`·`_verdict`의 기본값 인자, 현재 버전을 못 읽을 때 이유 문구, 오래된 git(2.15 미만)의 `--is-shallow-repository`, 단위 경로 이동의 `--follow`. `plan.py`(796줄)·`scan.py`(764줄)는 800줄 상한에 가까우니 다음에 건드릴 때 먼저 나눕니다.

## 행 13 plan.py·scan.py 분리 (2026-12-12, 동작 변경 없음)

`plan.py`(796줄)와 `scan.py`(764줄)가 800줄 상한에 가까워 모듈로 나눴습니다. 계약(C1~C14)과 공개 이름은 바뀌지 않습니다. 분리 전후 `scan`·`plan`·`render`·`validate` 출력이 바이트 단위로 같고, 단위 1032건·통합 94건이 통과합니다.

| 번호 | 항목 | 내용 |
|---|---|---|
| A56 | 모듈 배치(scan) | `scanmodel.py`(`MirrorValue`·`UnitFacts`·`ScanResult`·`UnitScan` — 모델만 필요한 쪽이 계산 코드를 import하지 않게, `planmodel.py`와 같은 방식), `repofs.py`(저장소 읽기: 걷기·`read_text`·경로 도우미와 매니페스트 읽기 공유 도우미), `discover.py`(`infer_spec`의 후보 찾기·id 정하기), `mirrors.py`(미러 읽기). `rf.scan`은 공개 이름을 그대로 다시 내보내고 `infer_spec`은 `discover`에 위임합니다 |
| A57 | 모듈 배치(plan) | `decide.py`(변경 판정과 수준 결정, 공유 상수·`make_question`), `rows.py`(초안과 계획표 행). `rf.plan`은 `__all__`과 재수출을 그대로 둡니다. 모듈을 건너는 이름만 밑줄을 떼고, 호출하는 쪽 지역 변수와 겹치지 않게 동사를 붙였습니다(`collect_changes`·`decide_changes`·`build_drafts`·`build_rows`·`current_versions` 등) |
| A58 | 지켜야 할 것 | 파일을 읽는 길은 `repofs.read_text` 하나(저장소 밖 링크를 읽지 않음), git 호출은 `gitq.py`에만. `RULE_TIMEOUT_SECONDS`와 그것을 읽는 함수는 `rf/scan.py`에 남습니다(시험이 호출 때 덮어씀). import는 단방향(scan: scanmodel·repofs ← discover·mirrors ← scan, plan: decide ← rows ← plan). 이 넷과 파일 상한(모든 `rf/*.py` 800줄, `plan.py`·`scan.py` 500줄)을 `tests/test_module_layout.py`가 고정합니다 |

결과 줄 수: `plan.py` 434, `scan.py` 400, 새 모듈은 각각 220줄 이하. 보류: `decide.py`에 공유 상수가 함께 들어 있는 점은 상수가 늘면 작은 모듈로 뺍니다. 앞 절의 「`plan.py`·`scan.py`를 먼저 나눕니다」는 이 행으로 해소했습니다.
