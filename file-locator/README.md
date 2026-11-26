# file-locator

프롬프트에 `@@이름` 표식을 쓰면 저장소 안에서 관련 파일을 찾아 경로를 맥락으로 넘기는 플러그인입니다. `UserPromptSubmit` hook 하나로 이루어져 있고 에이전트와 스킬은 없습니다.

## 하는 일

프롬프트를 보내기 전에 hook이 표식을 찾아 두 부류로 나눕니다. 경로는 모두 루트(git 저장소면 toplevel, 아니면 현재 디렉터리) 기준 상대 경로입니다. 파일 내용은 넘기지 않고 경로만 넘깁니다.

- **이름 일치**: 파일 이름이 표식과 같은 파일, 확장자를 뺀 이름이 같은 파일, 이름이 표식으로 시작하는 파일, 이름에 표식이 들어 있는 파일의 순서입니다.
- **본문 언급**: 내용에 표식이 대소문자 구분 없이 그대로 들어 있는 파일입니다. 이름 일치에 이미 보인 파일은 뺍니다.

## 표식 쓰기

| 쓰기 | 검색어 | 비고 |
|---|---|---|
| `@@calc` | `calc` | 공백 전까지가 검색어입니다 |
| `@@calc,` | `calc` | 끝의 `, ; : ! ? ) .`는 뗍니다 |
| `@@"my file"` | `my file` | 공백을 넣으려면 큰따옴표로 감쌉니다 |
| `@@src/calc` | `src/calc` | `/`가 있으면 경로의 부분 문자열로도 찾습니다 |

- 한 부류에 최대 10개이고, 더 있으면 `외 N개`를 적습니다.
- 표식은 앞에서부터 최대 5개입니다. 대소문자만 다른 표식은 한 번만 검색합니다.
- 조사는 떼지 않습니다. `@@calc을`은 `calc을` 전체가 검색어이므로 공백을 두고 `@@calc`으로 쓰십시오.
- 표식이 없으면 hook은 아무것도 출력하지 않습니다.

## 예시

프롬프트가 `@@calc 설명해줘`일 때 hook이 맥락으로 넘기는 글입니다.

```
[file-locator] 프롬프트의 @@ 표식으로 찾은 파일입니다. 루트: /abs/project
표식 'calc'
- 이름 일치: src/calc.py, src/calculator.py
- 본문 언급: docs/notes.md
```

결과가 없으면 `- 결과 없음`이고, 한 부류만 비어 있으면 `- 이름 일치: 없음` 또는 `- 본문 언급: 없음`입니다.

## 한계

- **검색 범위**: git 저장소면 `git ls-files`(추적 파일과 `.gitignore`에 걸리지 않는 파일)이고, git을 쓸 수 없으면 디렉터리 순회입니다(`.git`, `node_modules`, `.venv`, `venv`, `__pycache__`, `.mypy_cache`, `.pytest_cache`, `dist`, `build`, `.tox`는 건너뛰고 최대 20000개). 심볼릭 링크와 실제 경로가 루트 밖으로 나가는 항목은 뺍니다.
- **본문 검색**: git이 없으면 1 MB 넘는 파일과 처음 8 KB에 NUL 바이트가 있는 파일은 건너뜁니다. git 저장소에서는 대소문자 무시가 ASCII 글자에만 적용됩니다.
- **시간**: 검색 전체에 5초 예산을 둡니다. 못 다 하면 멈추고 `(시간 제한으로 일부만 검색)`을 적습니다. hook timeout은 10초입니다.
- **오류**: 내부 오류는 fail-open입니다. stderr에 한 줄만 남기고 exit 1로 끝나며 세션을 막지 않습니다.

## 필요한 도구

`python3`(3.9 이상, 표준 라이브러리만). git 저장소를 검색할 때는 `git`도 필요합니다.

## 설치

```
claude plugin marketplace add yarang/skills-for-work
claude plugin install file-locator@skills-for-work
```

시험 삼아 띄울 때는 `--plugin-dir <이 저장소>/file-locator`로 가리킵니다.

## 테스트

```
python3 -m unittest discover -s file-locator/hooks/tests -v
```

hook을 직접 돌려 보려면 저장소 루트에서 아래를 실행합니다.

```
echo '{"hook_event_name":"UserPromptSubmit","cwd":"'"$PWD"'","prompt":"@@write_guard 설명"}' \
  | python3 -B file-locator/hooks/locate_files.py
```
