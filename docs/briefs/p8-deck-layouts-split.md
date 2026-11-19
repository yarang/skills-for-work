# 작업 지시서 P8: deck-design 레이아웃 모듈 나누기

> 근거: 2026-11-20 docu-writer 스킬 점검 5번(`_deck_layouts2.py` 783줄, 한도 800줄에 가깝고 이름이 내용을 말하지 않음).
> 맡는 쪽: Z.ai 구현 에이전트. 검토: Antigravity(`shared:review-packet`, 관점 code). 심각도는 `work-standards:reviewer` 표(CRITICAL/HIGH/MEDIUM/LOW).
> 추가 검토: 없음

## 목표

`docu-writer/skills/deck-design/scripts/_deck_layouts2.py`를 **내용별 모듈로 옮기기만** 합니다. 동작은 바꾸지 않습니다.

## 쓸 수 있는 경로 (이 밖은 고치지 않음)

- `docu-writer/skills/deck-design/scripts/`
- `docu-writer/tests/`

다른 파일(특히 `*.md`)은 메인 대화가 같은 작업 트리에서 동시에 고치고 있습니다. 건드리지 마십시오. 커밋하지 마십시오.

## 할 일

1. `_deck_layouts2.py`의 함수를 레이아웃 종류에 따라 새 모듈로 옮깁니다. 나누는 기준(권장):
   - `_deck_layout_items.py`: 항목 나열형 — `layout_icon_rows`, `add_stat_card`, `draw_strip`, `layout_spotlight`, `layout_cards`와 카드 도우미(`card_fit_sizes`, `draw_card_icon`, `draw_card`), `layout_steps`
   - `_deck_layout_media.py`: 그림·표·흐름형 — `estimate_text_h`, `_image_*`, `layout_image`, `column_widths`, `fill_cell`, `_under_*`, `layout_table`, `add_under_table`, `layout_timeline`, `layout_equation`, `layout_bullets`
   - `_deck_content.py`: 선택기 `layout_content`와 레이아웃 이름 → 함수 대응표
   - 모듈 머리 docstring에 무엇이 들어 있는지 적습니다(지금 `_deck_layouts2.py` docstring의 내용을 알맞게 나눔).
2. `_deck_layouts2.py`는 지웁니다(호환용으로 남기지 않음). 숫자로 끝나는 모듈 이름을 새로 만들지 않습니다.
3. 가져오는 쪽을 모두 고칩니다. 먼저 `grep -rn "_deck_layouts2" docu-writer`로 확인합니다(현재 `build_deck.py:38`).
4. 모듈 사이 순환 import가 생기지 않게 합니다. 공통 도우미는 지금처럼 `_deck_layouts.py`에서 가져옵니다.
5. 파일마다 400줄 이하를 목표로 하고, 어느 파일도 800줄을 넘지 않게 합니다. 함수 본문은 고치지 않습니다(옮기기만).

## 완료 조건

- `cd docu-writer && uv run --with pytest --with python-docx --with python-pptx --with pymupdf --with pyyaml --with lxml python -m pytest -q` 전부 통과(현재 638건).
- `uvx ruff check --select F,E9 docu-writer/skills/deck-design/scripts` 통과.
- `grep -rn "_deck_layouts2" docu-writer` 결과 없음.
- 마지막에 보고: 새 파일 목록과 줄 수, 옮긴 함수 대응표, 테스트·ruff 출력 끝 몇 줄.
