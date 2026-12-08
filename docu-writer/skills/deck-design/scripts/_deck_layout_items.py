"""항목 나열형 내용 레이아웃: icon-rows, spotlight, cards, steps.

항목을 줄·카드·단계로 놓는 레이아웃에 카드·통계 카드·단계 띠 도우미가 따른다.
spotlight 단계 이름(strip)은 문서 주석 또는 config에서 온다(둘 다 없으면 오류).
"""

from __future__ import annotations

import math
import re

from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

from _deck_layouts import (
    DeckContext,
    centered_cell,
    check_icons,
    draw_bullets,
    draw_chips,
    split_bullets,
    stack_bubbles,
    take_chips,
)
from _deck_shapes import (
    add_circle,
    add_icon_circle,
    add_rect,
    add_round_rect,
    add_runs,
    add_textbox,
    set_font,
    set_shape_text,
)
from _deck_text import (
    fit_font_size,
    fit_one_line_pt,
    parse_inline,
    pill_width_in,
    unified_min,
    visible_text,
    wrap_lines,
)
from _deck_theme import (
    CARD_BODY_PT,
    CARD_BODY_SOLO_PT,
    CARD_GAP_IN,
    CARD_HEAD_PT,
    CARD_ICON_D_IN,
    CARD_PAD_IN,
    CHIPS_TOP_GAP_IN,
    CONTENT_BOTTOM_IN,
    CONTENT_R_IN,
    CONTENT_TOP_IN,
    CONTENT_W_IN,
    COUNT_BADGE_D_IN,
    COUNT_BADGE_PT,
    FIT_STEP_PT,
    HEADLESS_BODY_W_IN,
    HEADLESS_CARD_MAX_H_IN,
    LINE_GAP,
    MARGIN_L_IN,
    PILL_LABEL_PT,
    SPOTLIGHT_MIN_PT,
    STEP_BUBBLE_GAP_IN,
    STEP_CIRCLE_D_IN,
    STEP_NUM_PT,
    STEP_TEXT_PT,
    TEXT_INSET_IN,
)

CARD_HEAD = re.compile(r"^\*\*(.+?)\*\*:\s*(.*)$")


# ── 레이아웃: icon-rows ────────────────────────────────────────


def layout_icon_rows(slide, data, ctx: DeckContext):
    visual = data.visual
    where = data.title
    theme = ctx.theme
    items, examples = split_bullets(data.bullets)
    chips, items = take_chips(visual, items, where)
    icons = check_icons(where, visual, len(items))
    bottom = CONTENT_BOTTOM_IN
    if chips:
        bottom -= draw_chips(slide, ctx, chips, bottom) + CHIPS_TOP_GAP_IN
    if examples:
        ex_h = min(2.0, 1.15 * len(examples))
        stack_bubbles(
            slide, examples, ctx, MARGIN_L_IN, bottom - ex_h, CONTENT_W_IN, ex_h
        )
        bottom -= ex_h + 0.15
    stat = visual.get("stat")
    n = len(items)
    if not n:
        raise ValueError(f"[{where}] icon-rows 레이아웃에는 글머리 항목이 필요합니다")
    # 예 블록·알약 줄을 뺀 나머지 높이를 행마다 나눠 각 행의 상자로 삼는다.
    row_h = (bottom - CONTENT_TOP_IN) / n
    circle_d = 0.62
    text_l = MARGIN_L_IN + circle_d + 0.25
    text_r = 7.9 if stat else CONTENT_R_IN
    # 행마다 자기 상자(행 높이×안쪽 글 폭)로 맞춘 뒤 최솟값으로 통일(SKILL 조건 1·3).
    size = unified_min(
        fit_font_size([t], text_r - text_l - 2 * TEXT_INSET_IN, row_h, 22, 15)
        for t in items
    )
    for i, (text, icon) in enumerate(zip(items, icons)):
        y = CONTENT_TOP_IN + i * row_h
        add_icon_circle(
            slide,
            ctx.assets,
            theme,
            icon,
            Inches(MARGIN_L_IN),
            Inches(y + (row_h - circle_d) / 2),
            Inches(circle_d),
            theme.secondary,
        )
        box, tf = add_textbox(
            slide, Inches(text_l), Inches(y), Inches(text_r - text_l), Inches(row_h)
        )
        box.name = "bullet-body"
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        add_runs(
            tf.paragraphs[0], text, theme, size, theme.text, bold_color=theme.primary
        )
    if stat:
        add_stat_card(slide, ctx, stat, bottom)


def add_stat_card(slide, ctx: DeckContext, stat: dict, bottom: float):
    theme = ctx.theme
    left, w = 8.9, 3.83
    t, h = CONTENT_TOP_IN, bottom - CONTENT_TOP_IN
    add_round_rect(
        slide,
        Inches(left),
        Inches(t),
        Inches(w),
        Inches(h),
        theme.card,
        line=theme.card_line,
    )
    box, tf = add_textbox(
        slide, Inches(left + 0.25), Inches(t + 0.5), Inches(w - 0.5), Inches(h - 1.0)
    )
    box.name = "stat"
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    rows = [
        (stat.get("value", ""), 54, theme.primary, True),
        (stat.get("label", ""), 18, theme.text_sub, False),
        (stat.get("note", ""), 12, theme.text_faint, False),
    ]
    for i, (text, size, color, bold) in enumerate(rows):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = PP_ALIGN.CENTER
        p.space_before = Pt(0 if i == 0 else 8)
        run = p.add_run()
        run.text = visible_text(text)
        set_font(run, theme.font, size, bold=bold, color=color)


# ── 레이아웃: spotlight ────────────────────────────────────────


def draw_strip(slide, ctx: DeckContext, active, where: str) -> float:
    """단계 띠: active 번째는 주색+흰 굵게, 나머지는 옅은 색+회색, 사이 '›'.

    알약은 등분 폭이 아니라 라벨에 맞는 폭(pill_width_in)으로 그리고
    줄 전체를 내용 폭 가운데에 둔다. 폭이 넘으면 13pt까지 0.5pt씩 줄인다.
    """
    theme = ctx.theme
    names = ctx.strip or []
    n = len(names)
    h, sep_w = 0.42, 0.3
    size = PILL_LABEL_PT
    while True:
        widths = [pill_width_in(name, size) for name in names]
        total = sum(widths) + sep_w * (n - 1)
        if total <= CONTENT_W_IN:
            break
        size -= FIT_STEP_PT
        if size < SPOTLIGHT_MIN_PT:
            raise ValueError(
                f"[{where}] spotlight 단계 띠가 내용 폭({CONTENT_W_IN}in)을 넘습니다 "
                f"— 크기를 {SPOTLIGHT_MIN_PT}pt까지 줄여도 모자랍니다(단계 {n}개)"
            )
    x = MARGIN_L_IN + (CONTENT_W_IN - total) / 2
    for i, (name, w) in enumerate(zip(names, widths)):
        on = i == active
        shape = add_round_rect(
            slide,
            Inches(x),
            Inches(CONTENT_TOP_IN),
            Inches(w),
            Inches(h),
            theme.primary if on else theme.tint,
        )
        shape.adjustments[0] = 0.5
        set_shape_text(
            shape, name, theme, size, theme.white if on else theme.text_sub, bold=on
        )
        shape.name = "pill"
        x += w
        if i < n - 1:
            box, tf = add_textbox(
                slide, Inches(x), Inches(CONTENT_TOP_IN), Inches(sep_w), Inches(h)
            )
            tf.vertical_anchor = MSO_ANCHOR.MIDDLE
            p = tf.paragraphs[0]
            p.alignment = PP_ALIGN.CENTER
            run = p.add_run()
            run.text = "›"
            set_font(run, theme.font, 16, color=theme.text_sub)
            x += sep_w
    return CONTENT_TOP_IN + h


def layout_spotlight(slide, data, ctx: DeckContext):
    visual = data.visual
    theme = ctx.theme
    if not ctx.strip:
        raise ValueError(
            f"[{data.title}] spotlight 레이아웃에는 단계 이름(strip)이 필요합니다"
            ' — 문서 주석 {"strip": [...]} 또는 config spotlight_strip'
        )
    strip_bottom = draw_strip(slide, ctx, visual.get("active"), data.title)
    icon = visual.get("icon")
    circle_top = 2.4
    if icon:
        add_icon_circle(
            slide,
            ctx.assets,
            theme,
            icon,
            Inches(0.9),
            Inches(circle_top),
            Inches(2.4),
            theme.primary,
        )
    items, examples = split_bullets(data.bullets)
    chips, items = take_chips(visual, items, data.title)
    left, top, width = 4.0, max(circle_top, strip_bottom + 0.4), 8.7
    bottom = CONTENT_BOTTOM_IN
    if chips:
        bottom -= draw_chips(slide, ctx, chips, bottom) + CHIPS_TOP_GAP_IN
    if examples:
        ex_h = min(2.0, 1.15 * len(examples))
        stack_bubbles(slide, examples, ctx, left, bottom - ex_h, width, ex_h)
        bottom -= ex_h + 0.15
    draw_bullets(slide, ctx, items, left, top, width, bottom - top, 22, 15)


# ── 레이아웃: cards ────────────────────────────────────────────


def layout_cards(slide, data, ctx: DeckContext):
    visual = data.visual
    where = data.title
    items, examples = split_bullets(data.bullets)
    chips, items = take_chips(visual, items, where)
    icons = check_icons(where, visual, len(items))
    cols = int(visual.get("cols", 2))
    rows = math.ceil(len(items) / cols)
    bottom = CONTENT_BOTTOM_IN
    if chips:
        bottom -= draw_chips(slide, ctx, chips, bottom) + CHIPS_TOP_GAP_IN
    if examples:
        ex_h = min(1.8, 1.1 * len(examples))
        stack_bubbles(
            slide, examples, ctx, MARGIN_L_IN, bottom - ex_h, CONTENT_W_IN, ex_h
        )
        bottom -= ex_h + 0.15
    card_w = (CONTENT_W_IN - CARD_GAP_IN * (cols - 1)) / cols
    full_h = (bottom - CONTENT_TOP_IN - CARD_GAP_IN * (rows - 1)) / rows
    # 머리 없는 카드 묶음은 카드가 길쭉해지지 않게 높이를 제한하고 세로 가운데에 둔다.
    card_h = (
        full_h
        if any(CARD_HEAD.match(i) for i in items)
        else min(full_h, HEADLESS_CARD_MAX_H_IN)
    )
    grid_h = rows * card_h + CARD_GAP_IN * (rows - 1)
    grid_top = CONTENT_TOP_IN + (bottom - CONTENT_TOP_IN - grid_h) / 2
    highlight = set(visual.get("highlight") or [])
    # 같은 슬라이드의 같은 역할은 최솟값 하나로 통일해 함께 쓴다(SKILL 조건 3).
    fits = [card_fit_sizes(item, card_w, card_h) for item in items]
    head_pt = unified_min([f[0] for f in fits])
    body_pt = unified_min([f[1] for f in fits])
    for i, (item, icon) in enumerate(zip(items, icons)):
        r, c = divmod(i, cols)
        x = MARGIN_L_IN + c * (card_w + CARD_GAP_IN)
        y = grid_top + r * (card_h + CARD_GAP_IN)
        draw_card(
            slide,
            ctx,
            item,
            icon,
            x,
            y,
            card_w,
            card_h,
            highlighted=i in highlight,
            dark=bool(visual.get("dark")),
            count_badge=bool(visual.get("count_badge")),
            head_pt=head_pt,
            body_pt=body_pt,
        )


def card_fit_sizes(item: str, w: float, h: float) -> tuple[float | None, float | None]:
    """카드 하나의 (머리글, 본문) 글자 크기를 fit해서 돌려준다(없는 쪽은 None).

    fit 폭은 글상자 폭에서 좌우 안쪽 여백(2×TEXT_INSET_IN)을 뺀 안쪽 폭이다.
    """
    pad, d = CARD_PAD_IN, CARD_ICON_D_IN
    inset_w = 2 * TEXT_INSET_IN
    m = CARD_HEAD.match(item)
    head, body = (m.group(1), m.group(2)) if m else (None, item)
    if head:
        head_w = (
            w - pad * 2 - d - 0.2
        )  # 아이콘 오른쪽 0.2in부터 카드 안쪽 오른쪽 끝까지
        head_pt = fit_one_line_pt(
            head, head_w - inset_w, CARD_HEAD_PT[1], CARD_HEAD_PT[0]
        )
        if not visible_text(body):
            return head_pt, None
        body_h = h - pad * 2 - d - 0.1
        return head_pt, fit_font_size(
            [body],
            w - pad * 2 - inset_w,
            body_h - 0.05,
            CARD_BODY_PT[1],
            CARD_BODY_PT[0],
        )
    if not visible_text(body):
        return None, None
    body_w = w - pad * 2 - d - 0.2
    if body_w >= HEADLESS_BODY_W_IN:  # 머리 없는 카드: 본문을 아이콘과 나란히
        return None, fit_font_size(
            [body],
            body_w - inset_w,
            h - pad * 2 - 0.05,
            CARD_BODY_SOLO_PT[1],
            CARD_BODY_SOLO_PT[0],
        )
    # 폭이 좁으면 본문을 아이콘 아래에 둔다.
    return None, fit_font_size(
        [body],
        w - pad * 2 - inset_w,
        h - pad * 2 - d - 0.2,
        CARD_BODY_SOLO_PT[1],
        CARD_BODY_SOLO_PT[0],
    )


def draw_card_icon(
    slide,
    ctx: DeckContext,
    icon: str,
    body: str,
    left: float,
    t: float,
    d: float,
    count_badge: bool,
):
    """카드 아이콘 원. count_badge면 본문 코드 span 개수를 원의 오른쪽 위에 알림 배지로 단다."""
    add_icon_circle(
        slide,
        ctx.assets,
        ctx.theme,
        icon,
        Inches(left),
        Inches(t),
        Inches(d),
        ctx.theme.secondary,
    )
    if not count_badge:
        return
    codes = [tok for tok in parse_inline(body) if tok.code]
    if not codes:
        return
    bd = COUNT_BADGE_D_IN
    cx, cy = left + d - 0.06, t + 0.06  # 원의 오른쪽 위 모서리
    badge = add_circle(
        slide, Inches(cx - bd / 2), Inches(cy - bd / 2), Inches(bd), ctx.theme.emphasis
    )
    set_shape_text(
        badge,
        str(len(codes)),
        ctx.theme,
        COUNT_BADGE_PT,
        ctx.theme.badge_text,
        bold=True,
    )
    badge.name = "count-badge"


def draw_card(
    slide,
    ctx: DeckContext,
    item: str,
    icon: str,
    x: float,
    y: float,
    w: float,
    h: float,
    highlighted: bool,
    dark: bool,
    count_badge: bool,
    head_pt: float | None = None,
    body_pt: float | None = None,
):
    theme = ctx.theme
    if dark:
        fill, line, head_c, body_c, bold_c = (
            theme.primary_deep,
            None,
            theme.white,
            theme.white,
            theme.white,
        )
    elif highlighted:
        fill, line, head_c, body_c, bold_c = (
            theme.secondary_tint,
            theme.secondary,
            theme.primary,
            theme.text,
            theme.primary,
        )
    else:
        fill, line, head_c, body_c, bold_c = (
            theme.card,
            theme.card_line,
            theme.primary,
            theme.text,
            theme.primary,
        )
    add_round_rect(
        slide,
        Inches(x),
        Inches(y),
        Inches(w),
        Inches(h),
        fill,
        line=line,
        line_w=2.25 if highlighted else 1,
    )
    pad, d = CARD_PAD_IN, CARD_ICON_D_IN
    m = CARD_HEAD.match(item)
    head, body = (m.group(1), m.group(2)) if m else (None, item)
    if head_pt is None or body_pt is None:  # 크기를 못 받았으면 이 카드만 fit
        fit_head, fit_body = card_fit_sizes(item, w, h)
        head_pt = fit_head if head_pt is None else head_pt
        body_pt = fit_body if body_pt is None else body_pt
    if head:
        # 머리 있는 카드: 위 아이콘+머리(한 줄), 아래 본문.
        draw_card_icon(slide, ctx, icon, body, x + pad, y + pad, d, count_badge)
        head_w = w - pad * 2 - d - 0.2
        box, tf = add_textbox(
            slide, Inches(x + pad + d + 0.2), Inches(y + pad), Inches(head_w), Inches(d)
        )
        box.name = "card-head"
        tf.word_wrap = False  # 머리글은 한 줄 강제
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        add_runs(tf.paragraphs[0], head, theme, head_pt, head_c)
        body_top = y + pad + d + 0.1
        body_h = y + h - pad - body_top
        if visible_text(body):
            bbox, btf = add_textbox(
                slide,
                Inches(x + pad),
                Inches(body_top),
                Inches(w - pad * 2),
                Inches(body_h),
            )
            bbox.name = "card-body"
            btf.vertical_anchor = MSO_ANCHOR.MIDDLE
            add_runs(btf.paragraphs[0], body, theme, body_pt, body_c, bold_color=bold_c)
        return
    if not visible_text(body):  # 본문 없는 카드: 아이콘만 세로 가운데
        draw_card_icon(slide, ctx, icon, body, x + pad, y + (h - d) / 2, d, count_badge)
        return
    # 머리 없는 카드: 본문을 아이콘과 나란히(또는 폭이 좁으면 아래에) 둔다.
    body_w = w - pad * 2 - d - 0.2
    if body_w >= HEADLESS_BODY_W_IN:
        draw_card_icon(slide, ctx, icon, body, x + pad, y + (h - d) / 2, d, count_badge)
        bbox, btf = add_textbox(
            slide,
            Inches(x + pad + d + 0.2),
            Inches(y + pad),
            Inches(body_w),
            Inches(h - pad * 2),
        )
        bbox.name = "card-body"
        btf.vertical_anchor = MSO_ANCHOR.MIDDLE
        add_runs(btf.paragraphs[0], body, theme, body_pt, body_c, bold_color=bold_c)
    else:
        draw_card_icon(slide, ctx, icon, body, x + (w - d) / 2, y + pad, d, count_badge)
        top = y + pad + d + 0.15
        bbox, btf = add_textbox(
            slide,
            Inches(x + pad),
            Inches(top),
            Inches(w - pad * 2),
            Inches(y + h - pad - top),
        )
        bbox.name = "card-body"
        btf.vertical_anchor = MSO_ANCHOR.MIDDLE
        p = btf.paragraphs[0]
        p.alignment = PP_ALIGN.CENTER
        add_runs(p, body, theme, body_pt, body_c, bold_color=bold_c)


# ── 레이아웃: steps ────────────────────────────────────────────


def layout_steps(slide, data, ctx: DeckContext):
    visual = data.visual
    where = data.title
    theme = ctx.theme
    steps, examples = split_bullets(data.bullets)
    chips, steps = take_chips(visual, steps, where)
    n = len(steps)
    if not 2 <= n <= 5:
        raise ValueError(
            f"[{where}] steps 레이아웃은 단계 2~5개가 필요한데 {n}개입니다"
        )
    bottom = CONTENT_BOTTOM_IN
    if chips:
        bottom -= draw_chips(slide, ctx, chips, bottom) + CHIPS_TOP_GAP_IN
    ex_h = min(1.7, 1.05 * len(examples)) if examples else 0.0
    d = STEP_CIRCLE_D_IN
    col_w = CONTENT_W_IN / n
    # 단계마다 자기 열의 글상자(폭 col_w-0.35, 높이 2.6)로 맞춘 뒤 최솟값으로 통일한다.
    # (모든 단계의 줄을 한 상자에 합쳐 맞추면 단계 수가 많을 때만 작아지는 버그가 있다.)
    size = unified_min(
        fit_font_size([s], col_w - 0.35, 2.6, STEP_TEXT_PT[1], STEP_TEXT_PT[0])
        for s in steps
    )
    text_h = (
        max(wrap_lines(s, size, col_w - 0.35) for s in steps) * size * LINE_GAP / 72
    )
    # [원+0.2+글] 묶음과 0.45in 띄운 말풍선을 남은 세로 공간 가운데에 둔다.
    group_h = d + 0.2 + text_h + ((STEP_BUBBLE_GAP_IN + ex_h) if examples else 0.0)
    top = CONTENT_TOP_IN + (bottom - CONTENT_TOP_IN - group_h) / 2
    cy = top + d / 2
    for i, step in enumerate(steps):
        cx = MARGIN_L_IN + col_w * (i + 0.5)
        circle = add_circle(
            slide, Inches(cx - d / 2), Inches(cy - d / 2), Inches(d), theme.primary
        )
        set_shape_text(circle, str(i + 1), theme, STEP_NUM_PT, theme.white, bold=True)
        circle.name = "step-num"
        if i < n - 1:
            x0 = cx + d / 2 + 0.05
            x1 = MARGIN_L_IN + col_w * (i + 1.5) - d / 2 - 0.05
            add_rect(
                slide,
                Inches(x0),
                Inches(cy - 0.014),
                Inches(x1 - x0),
                Inches(0.028),
                theme.secondary,
            )
        centered_cell(
            slide,
            ctx,
            step,
            cx,
            cy + d / 2 + 0.2,
            col_w,
            text_h,
            size,
            theme.text,
            bold=False,
            name="step-text",
        )
    if examples:
        stack_bubbles(
            slide,
            examples,
            ctx,
            MARGIN_L_IN,
            cy + d / 2 + 0.2 + text_h + STEP_BUBBLE_GAP_IN,
            CONTENT_W_IN,
            ex_h,
        )
