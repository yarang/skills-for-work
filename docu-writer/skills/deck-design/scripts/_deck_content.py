"""내용 슬라이드 레이아웃 선택기와 레이아웃 이름 → 함수 대응표.

layout을 적지 않으면 그림 → 표 → 글머리 순서로 고른다.
"""

from __future__ import annotations

from _deck_layout_items import (
    layout_cards,
    layout_icon_rows,
    layout_spotlight,
    layout_steps,
)
from _deck_layout_media import (
    layout_bullets,
    layout_equation,
    layout_image,
    layout_table,
    layout_timeline,
)
from _deck_layouts import DeckContext


LAYOUTS = {
    "icon-rows": layout_icon_rows,
    "spotlight": layout_spotlight,
    "cards": layout_cards,
    "steps": layout_steps,
    "image": layout_image,
    "table": layout_table,
    "timeline": layout_timeline,
    "equation": layout_equation,
    "bullets": layout_bullets,
}


def layout_content(slide, data, ctx: DeckContext):
    visual = data.visual
    name = visual.get("layout")
    if name is None:  # visual 없는 슬라이드: 그림 → 표 → 글머리 순
        name = (
            "image"
            if data.image is not None
            else ("table" if data.table is not None else "bullets")
        )
    fn = LAYOUTS.get(name)
    if fn is None:
        raise ValueError(f"[{data.title}] 알 수 없는 layout: {name}")
    fn(slide, data, ctx)
