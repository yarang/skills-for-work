확인한 스킬: work-standards:code-principles, work-standards:python-standards

## 리뷰 결과 (관점: code)
- 범위: 7개 파일(삭제 1, 신규 3, 수정 3) — `docu-writer/skills/deck-design/scripts/` ([`_deck_layouts2.py` 삭제], [`_deck_layout_items.py`](file:///Volumes/Data02/Users/yarang/working/02_tools_mcp/skills_for_work/docu-writer/skills/deck-design/scripts/_deck_layout_items.py), [`_deck_layout_media.py`](file:///Volumes/Data02/Users/yarang/working/02_tools_mcp/skills_for_work/docu-writer/skills/deck-design/scripts/_deck_layout_media.py), [`_deck_content.py`](file:///Volumes/Data02/Users/yarang/working/02_tools_mcp/skills_for_work/docu-writer/skills/deck-design/scripts/_deck_content.py), [`build_deck.py`](file:///Volumes/Data02/Users/yarang/working/02_tools_mcp/skills_for_work/docu-writer/skills/deck-design/scripts/build_deck.py), [`_deck_layouts.py`](file:///Volumes/Data02/Users/yarang/working/02_tools_mcp/skills_for_work/docu-writer/skills/deck-design/scripts/_deck_layouts.py), [`_deck_text.py`](file:///Volumes/Data02/Users/yarang/working/02_tools_mcp/skills_for_work/docu-writer/skills/deck-design/scripts/_deck_text.py))
- 판정: 통과

### 발견
1. [LOW] [`_deck_layout_media.py:1-405`](file:///Volumes/Data02/Users/yarang/working/02_tools_mcp/skills_for_work/docu-writer/skills/deck-design/scripts/_deck_layout_media.py#L1-L405) — 400줄 이하 목표를 5줄 초과(405줄)
   - 근거: 800줄 상한은 충족하나, 지시서 권장 5개 레이아웃(`image`·`table`·`timeline`·`equation`·`bullets`)을 본문 수정 없이 한 모듈에 묶어 총 405줄이 됨.
   - 고칠 방법: 400줄 이하를 엄격히 맞출 필요가 있다면 `layout_bullets`(39줄) 또는 `layout_equation`(44줄)을 별도 모듈로 분리. 현 3분할 구성을 유지할 경우 그대로 두어도 무방함.
2. [LOW] [`_deck_layout_items.py:259-325`](file:///Volumes/Data02/Users/yarang/working/02_tools_mcp/skills_for_work/docu-writer/skills/deck-design/scripts/_deck_layout_items.py#L259-L325), [`_deck_layout_media.py:254-314`](file:///Volumes/Data02/Users/yarang/working/02_tools_mcp/skills_for_work/docu-writer/skills/deck-design/scripts/_deck_layout_media.py#L254-L314), [`_deck_content.py:28`](file:///Volumes/Data02/Users/yarang/working/02_tools_mcp/skills_for_work/docu-writer/skills/deck-design/scripts/_deck_content.py#L28) — 기존 코드에서 이관된 함수 길이(50줄 초과)와 타입 힌트 누락
   - 근거: `draw_card`(67줄), `layout_timeline`(61줄)이 `code-principles`의 함수 50줄 기준을 넘고, `layout_content` 등 공개 레이아웃 함수에 `slide`·`data`·반환 타입(`-> None`)이 생략됨(`python-standards`). 단, 이번 작업 지시서의 "함수 본문은 고치지 않는다(옮기기만)" 제약상 원본(`4a28f06:_deck_layouts2.py`)에서 그대로 옮긴 기존 상태임.
   - 고칠 방법: 이번 단순 이동 PR에서는 건드리지 않고, 추후 리팩터링 작업에서 타입 힌트 보강 및 긴 레이아웃 함수 분리를 진행.

### 확인 못 함
- 타입 검사기(`mypy`/`pyright`): `python-standards` 기준 항목이나 `docu-writer`에 `pyproject.toml` 및 타입 검사기 설정이 없고 검토 꾸러미 검증 명령에도 포함되지 않아 실행하지 못함.
- `uvx ruff check` 직접 실행: 실행 환경 제약으로 `~/.local/share/uv/tools/` 임시 파일 생성이 거부됨(`os error 1`). 동일 룰셋(`--select F,E9`)과 동일 대상 경로를 `uv run --offline --with ruff ruff check`로 대체 실행해 `All checks passed!`를 확인함.

## 수용 기준 판정 표

| 기준 | 판정 | 근거 |
|---|---|---|
| `_deck_layouts2.py`를 내용별 모듈로 옮기기만 함(동작·함수 본문 변경 없음) | 충족 | `git show --no-ext-diff --no-textconv 4a28f06:docu-writer/skills/deck-design/scripts/_deck_layouts2.py`와 새 3개 파일 대조 결과, 25개 함수 본문과 최상위 바인딩(`CARD_HEAD`, `LAYOUTS`)이 원본과 동일함. [`_deck_layouts.py`](file:///Volumes/Data02/Users/yarang/working/02_tools_mcp/skills_for_work/docu-writer/skills/deck-design/scripts/_deck_layouts.py)와 [`_deck_text.py`](file:///Volumes/Data02/Users/yarang/working/02_tools_mcp/skills_for_work/docu-writer/skills/deck-design/scripts/_deck_text.py)의 수정 3건도 미사용 import(`text_width_pt`, `WIDE_EM`)와 죽은 지역 변수(`rows`) 제거뿐이라 동작 변화 없음. |
| 나누는 기준 준수 및 모듈 docstring 기재 | 충족 | [`_deck_layout_items.py`](file:///Volumes/Data02/Users/yarang/working/02_tools_mcp/skills_for_work/docu-writer/skills/deck-design/scripts/_deck_layout_items.py#L1-L5)(`icon-rows`·`spotlight`·`cards`·`steps` 및 카드 도우미), [`_deck_layout_media.py`](file:///Volumes/Data02/Users/yarang/working/02_tools_mcp/skills_for_work/docu-writer/skills/deck-design/scripts/_deck_layout_media.py#L1-L5)(`image`·`table`·`timeline`·`equation`·`bullets` 및 도우미), [`_deck_content.py`](file:///Volumes/Data02/Users/yarang/working/02_tools_mcp/skills_for_work/docu-writer/skills/deck-design/scripts/_deck_content.py#L1-L4)(`LAYOUTS`, `layout_content`)가 [`p8-deck-layouts-split.md`](file:///Volumes/Data02/Users/yarang/working/02_tools_mcp/skills_for_work/docs/briefs/p8-deck-layouts-split.md#L20-L24)의 분류 및 docstring 요구와 일치함. |
| `_deck_layouts2.py` 삭제, 호환용 미잔존, 숫자 접미사 모듈명 금지 | 충족 | `git status --short`에서 `D docu-writer/skills/deck-design/scripts/_deck_layouts2.py` 확인, 디렉터리 목록에 호환 파일 없음. 신규 파일명(`_deck_content.py`, `_deck_layout_items.py`, `_deck_layout_media.py`) 모두 숫자로 끝나지 않음. |
| 가져오는 쪽 모두 수정, 순환 import 없음, 공통 도우미는 `_deck_layouts.py`에서 import | 충족 | `grep -rn "_deck_layouts2" docu-writer` 결과 0건. [`build_deck.py:35`](file:///Volumes/Data02/Users/yarang/working/02_tools_mcp/skills_for_work/docu-writer/skills/deck-design/scripts/build_deck.py#L35)이 `_deck_content`에서 `layout_content`를 가져옴. 모듈 의존 그래프가 `build_deck → _deck_content → {_deck_layout_items, _deck_layout_media} → _deck_layouts → {_deck_parse, _deck_shapes, _deck_text, _deck_theme}` 단방향 DAG이며 공통 도우미를 `_deck_layouts`에서 가져옴. |
| 파일마다 400줄 이하 목표, 어느 파일도 800줄 초과 없음 | 충족(목표 소폭 초과 1건) | `_deck_content.py` 37줄, `_deck_layout_items.py` 371줄, `_deck_layout_media.py` 405줄. 800줄 상한은 전부 충족하나 `_deck_layout_media.py`가 400줄 목표를 5줄 초과(발견 #1 참조). |
| 린트(ruff F, E9) 및 전체 pytest 통과 | 충족 | `ruff check --select F,E9` 전체 대상 `All checks passed!`. `cd docu-writer && uv run --with pytest --with python-docx --with python-pptx --with pymupdf --with pyyaml --with lxml python -m pytest -q` 실행 결과 `641 passed, 5 warnings`([`test_deck_design.py`](file:///Volumes/Data02/Users/yarang/working/02_tools_mcp/skills_for_work/docu-writer/tests/test_deck_design.py) 41건 포함). |

## 판정 표

- 작업: P8 deck-design 레이아웃 모듈 나누기 (`4a28f06` .. 작업 트리)
- provider: Antigravity (관점: code, `run_agy.sh`)
- 날짜: 2026-11-20
- EXAONE 지연·실패: 해당 없음(`추가 검토: 없음`)

| # | 지적 (심각도) | 판정 | 근거 |
|---|---|---|---|
| 1 | `_deck_layout_media.py` — 405줄로 400줄 목표를 5줄 넘음 (LOW) | 기각 | 지시서는 400줄을 "목표"로, 800줄을 상한으로 둠. 5줄 때문에 레이아웃 하나를 따로 떼면 같은 종류의 레이아웃이 흩어짐 |
| 2 | `draw_card`·`layout_timeline` 50줄 넘음, 타입 힌트 빠짐 (LOW) | 기각(이번 범위 밖) | 지시서가 "함수 본문은 고치지 않는다(옮기기만)"로 정함. 원본 `4a28f06:_deck_layouts2.py` 그대로의 상태 |

- 종합 판정: 통과(code)
