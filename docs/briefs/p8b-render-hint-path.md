# 작업 지시서 P8b: render_svgs.sh 안내 경로를 절대 경로로

> 근거: P8 Antigravity spec 검토 발견 1(MEDIUM, `docs/reviews/p8-antigravity-spec-2026-11-20.md`).
> 맡는 쪽: Z.ai 구현 에이전트.

## 문제

`docu-writer/skills/deck-design/scripts/_deck_parse.py:33`의 `RENDER_SCRIPT = "skills/deck-design/scripts/render_svgs.sh"`는 플러그인 루트를 작업 디렉터리로 가정합니다. 사용자 작업 폴더에서 `build_deck.py`를 돌리다 PNG가 없으면, 86줄이 안내하는 `bash skills/deck-design/scripts/render_svgs.sh <자산폴더>`를 그대로 실행할 수 없습니다.

## 쓸 수 있는 경로 (이 밖은 고치지 않음, 커밋하지 않음)

- `docu-writer/skills/deck-design/scripts/_deck_parse.py`
- `docu-writer/tests/test_deck_design.py`

## 할 일

1. `RENDER_SCRIPT`가 이 파일 옆의 `render_svgs.sh` 절대 경로를 가리키게 합니다(`Path(__file__).resolve().parent / "render_svgs.sh"`).
2. 86줄 안내문은 경로와 자산폴더를 `shlex.quote`로 감싸서, 공백이 든 경로도 복사해 그대로 실행할 수 있게 합니다. 문구의 나머지는 그대로 둡니다.
3. `tests/test_deck_design.py`에 회귀 테스트를 하나 더합니다. PNG가 없을 때 stderr의 안내 명령에 든 스크립트 경로가 절대 경로이고 실제로 있는 파일인지 확인합니다. 435줄 근처의 기존 PNG 누락 테스트를 참고합니다.

## 완료 조건

- `cd docu-writer && uv run --with pytest --with python-docx --with python-pptx --with pymupdf --with pyyaml --with lxml python -m pytest -q tests/test_deck_design.py` 통과
- `uvx ruff check --select F,E9 docu-writer/skills/deck-design/scripts docu-writer/tests` 통과
- 보고: 바꾼 줄(diff), 새 테스트 이름, 테스트·ruff 출력 끝 몇 줄
