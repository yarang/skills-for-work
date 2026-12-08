"""그림·표·흐름형 내용 레이아웃: image, table, timeline, equation, bullets.

그림 배치·표·타임라인·수식·글머리 레이아웃에 표 열 폭·셀 채우기·
표 아래 글 영역 같은 도우미가 따른다.
"""

from __future__ import annotations

from pptx.dml.color import RGBColor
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
from _deck_parse import png_size
from _deck_shapes import (
    add_bullet_par,
    add_circle,
    add_icon_circle,
    add_rect,
    add_round_rect,
    add_runs,
    add_textbox,
    fit_size,
    set_font,
)
from _deck_text import (
    fit_font_size,
    fit_one_line_pt,
    unified_min,
    visible_text,
    wrap_lines,
)
from _deck_theme import (
    CHIPS_TOP_GAP_IN,
    CONTENT_BOTTOM_IN,
    CONTENT_R_IN,
    CONTENT_TOP_IN,
    CONTENT_W_IN,
    FOOTER_TOP_IN,
    IMAGE_BULLET_PT,
    IMAGE_SHARE,
    IMAGE_TEXT_GAP_IN,
    IMAGE_WIDE_RATIO,
    LINE_GAP,
    MARGIN_L_IN,
    TABLE_ROW_H_IN,
    TABLE_ROW_H_MIN_IN,
    TABLE_UNDER_PT,
    TEXT_INSET_IN,
    TIMELINE_CARD_PAD_IN,
    TIMELINE_DESC_PT,
    TIMELINE_LINE_GAP,
    TIMELINE_TITLE_PT,
)


# ── 레이아웃: image ────────────────────────────────────────────


def estimate_text_h(normal: list[str], examples: list[str]) -> float:
    """그림 아래에 남겨 둘 글 영역 높이 추정(in)."""
    if not normal and not examples:
        return 0.0
    w = CONTENT_W_IN * (0.58 if examples else 1.0)
    size = fit_font_size(normal, w - 0.45, 4.5, IMAGE_BULLET_PT[1], IMAGE_BULLET_PT[0])
    lines = sum(wrap_lines(b, size, w - 0.45) for b in normal)
    h = lines * size * 1.3 / 72 + 0.2
    if examples:
        h = max(h, min(1.9, 1.05 * len(examples)))
    return min(max(h, 1.0), 2.4)


def _image_card(
    slide, ctx: DeckContext, png, left: float, t: float, w: float, h: float
):
    """그림을 0.12in 감싼 흰 카드와 함께 (left,t,w,h는 인치) 가운데 놓는다."""
    theme = ctx.theme
    add_round_rect(
        slide,
        int(Inches(left - 0.12)),
        int(Inches(t - 0.12)),
        int(Inches(w + 0.24)),
        int(Inches(h + 0.24)),
        theme.card,
        line=theme.card_line,
    )
    pic = slide.shapes.add_picture(
        str(png), int(Inches(left)), int(Inches(t)), int(Inches(w)), int(Inches(h))
    )
    pic.name = "image"


def _image_wide(
    slide, ctx: DeckContext, png, px_w: int, px_h: int, normal, examples, bottom: float
):
    """넓은 그림(가로÷세로 ≥ 2.6): 위에 그림, 아래에 글·말풍선."""
    img_h = max(
        CONTENT_BOTTOM_IN - 0.5 - estimate_text_h(normal, examples) - CONTENT_TOP_IN,
        3.2,
    )
    w, h = fit_size(px_w, px_h, int(Inches(CONTENT_W_IN - 0.3)), int(Inches(img_h)))
    img_l = int(Inches(MARGIN_L_IN) + (Inches(CONTENT_W_IN) - w) / 2)
    add_round_rect(
        slide,
        img_l - Inches(0.12),
        int(Inches(CONTENT_TOP_IN)) - Inches(0.12),
        w + Inches(0.24),
        h + Inches(0.24),
        ctx.theme.card,
        line=ctx.theme.card_line,
    )
    pic = slide.shapes.add_picture(str(png), img_l, int(Inches(CONTENT_TOP_IN)), w, h)
    pic.name = "image"
    if not normal and not examples:
        return
    top = CONTENT_TOP_IN + h / 914400 + 0.38
    if examples:
        left_w = CONTENT_W_IN * 0.58
        bh = max(min(bottom - top, 2.3), 0.8)
        stack_bubbles(
            slide,
            examples,
            ctx,
            MARGIN_L_IN + left_w + 0.25,
            top,
            CONTENT_W_IN - left_w - 0.25,
            bh,
        )
        text_w = left_w
    else:
        text_w = CONTENT_W_IN
    if normal:
        draw_bullets(
            slide,
            ctx,
            normal,
            MARGIN_L_IN,
            top,
            text_w,
            bottom - top,
            IMAGE_BULLET_PT[1],
            IMAGE_BULLET_PT[0],
        )


def _image_two_col(
    slide, ctx: DeckContext, png, px_w: int, px_h: int, normal, examples, bottom: float
):
    """보통 그림(비율 < 2.6): 왼쪽 64%에 그림, 0.35in 띄우고 오른쪽에 글·말풍선."""
    area_h = bottom - CONTENT_TOP_IN
    if not normal and not examples:
        # 글이 없으면 그림을 전체 폭으로 가운데에 크게 둔다.
        w, h = fit_size(px_w, px_h, int(Inches(CONTENT_W_IN)), int(Inches(area_h)))
        _image_card(
            slide,
            ctx,
            png,
            MARGIN_L_IN + (CONTENT_W_IN - w / 914400) / 2,
            CONTENT_TOP_IN + (area_h - h / 914400) / 2,
            w / 914400,
            h / 914400,
        )
        return
    img_area_w = CONTENT_W_IN * IMAGE_SHARE
    w, h = fit_size(
        px_w, px_h, int(Inches(img_area_w - 0.24)), int(Inches(area_h - 0.24))
    )
    w_in, h_in = w / 914400, h / 914400
    _image_card(
        slide,
        ctx,
        png,
        MARGIN_L_IN + (img_area_w - w_in) / 2,
        CONTENT_TOP_IN + (area_h - h_in) / 2,
        w_in,
        h_in,
    )
    text_l = MARGIN_L_IN + img_area_w + IMAGE_TEXT_GAP_IN
    text_w = CONTENT_R_IN - text_l
    ex_h = min(1.2 * len(examples), 2.6) if examples else 0.0
    gap = 0.25 if (normal and examples) else 0.0
    if normal:
        size = fit_font_size(
            normal,
            text_w - 0.45,
            max(area_h - ex_h - gap - 0.15, 0.5),
            IMAGE_BULLET_PT[1],
            IMAGE_BULLET_PT[0],
        )
        lines = sum(wrap_lines(b, size, text_w - 0.45) for b in normal)
        text_h = lines * size * LINE_GAP / 72 + 0.05
    else:
        size, text_h = 0.0, 0.0
    block_h = text_h + gap + ex_h
    block_top = CONTENT_TOP_IN + (area_h - block_h) / 2
    if normal:
        draw_bullets(
            slide,
            ctx,
            normal,
            text_l,
            block_top,
            text_w,
            text_h + 0.1,
            IMAGE_BULLET_PT[1],
            IMAGE_BULLET_PT[0],
            size=size,
        )
    if examples:
        stack_bubbles(
            slide, examples, ctx, text_l, block_top + text_h + gap, text_w, ex_h
        )


def layout_image(slide, data, ctx: DeckContext):
    if data.image is None:
        raise ValueError(f"[{data.title}] image 레이아웃에는 그림이 필요합니다")
    png = ctx.assets.diagram_png(data.image)
    px_w, px_h = png_size(png)
    normal, examples = split_bullets(data.bullets)
    chips, normal = take_chips(data.visual, normal, data.title)
    bottom = CONTENT_BOTTOM_IN
    if chips:
        bottom -= draw_chips(slide, ctx, chips, bottom) + CHIPS_TOP_GAP_IN
    if px_w / px_h >= IMAGE_WIDE_RATIO:
        _image_wide(slide, ctx, png, px_w, px_h, normal, examples, bottom)
    else:
        _image_two_col(slide, ctx, png, px_w, px_h, normal, examples, bottom)


# ── 레이아웃: table ────────────────────────────────────────────


def column_widths(
    table, total: float = CONTENT_W_IN, min_w: float = 1.5
) -> list[float]:
    cols = len(table.header)
    lens = []
    for c in range(cols):
        cells = [table.header[c]] + [row[c] for row in table.rows]
        lens.append(max(len(visible_text(cell)) for cell in cells) or 1)
    scale = sum(lens)
    widths = [max(min_w, total * n / scale) for n in lens]
    excess = sum(widths) - total
    if excess > 1e-6:  # 최소 폭 보장으로 넘친 만큼 여유 있는 열에서 감산
        flex = [i for i, w in enumerate(widths) if w > min_w]
        room = sum(widths[i] - min_w for i in flex)
        for i in flex:
            widths[i] -= excess * (widths[i] - min_w) / room
    return widths


def fill_cell(
    cell,
    md_text: str,
    theme,
    size: float,
    bold: bool,
    fg: str,
    bg: str,
    center: bool = False,
):
    cell.fill.solid()
    cell.fill.fore_color.rgb = RGBColor.from_string(bg)
    cell.vertical_anchor = MSO_ANCHOR.MIDDLE
    cell.margin_left = Inches(0.08)
    cell.margin_right = Inches(0.08)
    tf = cell.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    if center:
        p.alignment = PP_ALIGN.CENTER
    add_runs(p, md_text, theme, size, fg, bold=bold)


def _under_text_height(data, pt: float) -> float:
    """표 아래 글머리·문단이 필요로 하는 높이 추정(in)."""
    texts = list(data.bullets) + list(data.paragraphs)
    if not texts:
        return 0.0
    w = CONTENT_W_IN - 0.5  # 글상자 안쪽 폭에서 글머리 내어쓰기까지 넉넉히 뺀 폭
    lines = sum(wrap_lines(t, pt, w) for t in texts)
    return lines * pt * LINE_GAP / 72 + 0.1


def _under_room(row_h_in: float, n_rows: int) -> float:
    """표 아래에서 바닥글 시작선 직전까지 남는 높이(in)."""
    return FOOTER_TOP_IN - 0.08 - (CONTENT_TOP_IN + row_h_in * n_rows + 0.12)


def layout_table(slide, data, ctx: DeckContext):
    theme = ctx.theme
    if data.table is None:
        raise ValueError(f"[{data.title}] table 레이아웃에는 표가 필요합니다")
    table = data.table
    badge_col = data.visual.get("badge_col")
    n_rows = len(table.rows) + 1
    size = 18 if len(table.rows) <= 6 else 16
    row_h_in, text_pt = TABLE_ROW_H_IN, TABLE_UNDER_PT[1]
    if data.bullets or data.paragraphs:
        # 표 아래 글이 바닥글 시작선 위에 들어가게 글 크기·행 높이부터 줄인다.
        while _under_text_height(data, text_pt) > _under_room(row_h_in, n_rows):
            if text_pt > TABLE_UNDER_PT[0]:
                text_pt -= 1
            elif row_h_in > TABLE_ROW_H_MIN_IN:
                row_h_in = round(row_h_in - 0.05, 2)
            else:
                raise ValueError(
                    f"[{data.title}] 표 {n_rows}행 아래 글을 바닥글 위에 둘 공간이 "
                    "없습니다 — 표를 줄이거나 글을 다른 슬라이드로 나눠 주세요"
                )
    row_h = Inches(row_h_in)
    frame = slide.shapes.add_table(
        n_rows,
        len(table.header),
        Inches(MARGIN_L_IN),
        Inches(CONTENT_TOP_IN),
        Inches(CONTENT_W_IN),
        row_h * n_rows,
    )
    frame.name = "table"
    t = frame.table
    t.first_row = False
    t.horz_banding = False
    for i, w in enumerate(column_widths(table)):
        t.columns[i].width = Inches(w)
    for r in range(n_rows):
        t.rows[r].height = row_h
    for c, cell_text in enumerate(table.header):
        fill_cell(
            t.cell(0, c),
            cell_text,
            theme,
            size,
            bold=True,
            fg=theme.white,
            bg=theme.primary,
        )
    for r, row in enumerate(table.rows, start=1):
        bg = theme.white if r % 2 == 1 else theme.row_alt
        for c, cell_text in enumerate(row):
            if c == badge_col:
                color = ctx.badge_color(cell_text)
                fill_cell(
                    t.cell(r, c),
                    cell_text,
                    theme,
                    size,
                    bold=True,
                    fg=(theme.badge_text if color == theme.emphasis else theme.white),
                    bg=color,
                    center=True,
                )
            else:
                fill_cell(
                    t.cell(r, c),
                    cell_text,
                    theme,
                    size,
                    bold=False,
                    fg=theme.text,
                    bg=bg,
                )
    add_under_table(slide, ctx, data, CONTENT_TOP_IN + row_h_in * n_rows, text_pt)


def add_under_table(slide, ctx: DeckContext, data, top: float, pt: float):
    if not (data.bullets or data.paragraphs):
        return
    theme = ctx.theme
    height = max(FOOTER_TOP_IN - 0.08 - (top + 0.12), 0.0)
    box, tf = add_textbox(
        slide,
        Inches(MARGIN_L_IN),
        Inches(top + 0.12),
        Inches(CONTENT_W_IN),
        Inches(height),
    )
    box.name = "bullet-body"
    for i, bullet in enumerate(data.bullets):
        add_bullet_par(tf, bullet, theme, pt, first=i == 0, space_after=6)
    for para in data.paragraphs:
        p = tf.add_paragraph()
        p.space_after = Pt(6)
        add_runs(p, para, theme, pt, theme.text)


# ── 레이아웃: timeline ─────────────────────────────────────────


def layout_timeline(slide, data, ctx: DeckContext):
    theme = ctx.theme
    where = data.title
    if data.table is None:
        raise ValueError(f"[{where}] timeline 레이아웃에는 표가 필요합니다")
    rows = data.table.rows
    icons = check_icons(where, data.visual, len(rows))
    n = len(rows)
    col_w = CONTENT_W_IN / n
    d = 0.9
    num_h = 0.36  # 번호 칸: 원 위 0.36in 지점부터
    col1 = [r[0] for r in rows]
    col2 = [r[1] for r in rows]
    # 제목은 모든 제목이 한 줄에 들어가는(추정 폭×1.1) 가장 큰 크기 한 개로 통일한다.
    s1 = min(
        fit_one_line_pt(t, col_w - 0.3, TIMELINE_TITLE_PT[1], TIMELINE_TITLE_PT[0])
        for t in col1
    )
    h1 = s1 * LINE_GAP / 72
    card_w = col_w - 0.16
    card_text_w = card_w - 0.2
    # 번호+원+제목은 고정 높이, 남는 공간이 설명 카드의 글자 상한이다.
    fixed = num_h + d + 0.14 + h1 + 0.18
    cap2 = max(CONTENT_BOTTOM_IN - CONTENT_TOP_IN - fixed - 0.16, 0.5)
    # 설명은 열마다 별도 상자에 들어가므로 각자 자기 상자로 맞춘 뒤 최솟값으로 통일한다
    # (가장 긴 낱말 검사도 모든 항목에 적용된다).
    s2 = unified_min(
        fit_font_size(
            [t],
            card_text_w - 2 * TEXT_INSET_IN,
            cap2,
            TIMELINE_DESC_PT[1],
            TIMELINE_DESC_PT[0],
        )
        for t in col2
    )
    card_h = (
        max(wrap_lines(t, s2, card_text_w) for t in col2) * s2 * TIMELINE_LINE_GAP / 72
        + TIMELINE_CARD_PAD_IN
    )
    # [번호+원+제목+카드] 묶음 전체를 세로 가운데에 둔다.
    total = fixed + card_h
    line_y = (
        CONTENT_TOP_IN
        + (CONTENT_BOTTOM_IN - CONTENT_TOP_IN - total) / 2
        + num_h
        + d / 2
    )
    add_rect(
        slide,
        Inches(MARGIN_L_IN),
        Inches(line_y - 0.02),
        Inches(CONTENT_W_IN),
        Inches(0.04),
        theme.secondary,
    )
    card_top = line_y + d / 2 + 0.14 + h1 + 0.18
    for i, row in enumerate(rows):
        cx = MARGIN_L_IN + col_w * (i + 0.5)
        circle_top = line_y - d / 2
        add_icon_circle(
            slide,
            ctx.assets,
            theme,
            icons[i],
            Inches(cx - d / 2),
            Inches(circle_top),
            Inches(d),
            theme.primary,
        )
        nbox, ntf = add_textbox(
            slide,
            Inches(cx - 0.5),
            Inches(circle_top - num_h),
            Inches(1.0),
            Inches(0.32),
        )
        nbox.name = "step-num"
        run = ntf.paragraphs[0].add_run()
        run.text = str(i + 1)
        set_font(run, theme.font, 14, bold=True, color=theme.emphasis)
        ntf.paragraphs[0].alignment = PP_ALIGN.CENTER
        centered_cell(
            slide,
            ctx,
            row[0],
            cx,
            line_y + d / 2 + 0.14,
            col_w,
            h1,
            s1,
            theme.primary,
            wrap=False,
            name="timeline-title",
        )
        add_round_rect(
            slide,
            Inches(cx - card_w / 2),
            Inches(card_top),
            Inches(card_w),
            Inches(card_h),
            theme.card,
            line=theme.card_line,
        )
        dbox, dtf = add_textbox(
            slide,
            Inches(cx - card_text_w / 2),
            Inches(card_top + 0.08),
            Inches(card_text_w),
            Inches(card_h - 0.16),
        )
        dbox.name = "timeline-desc"
        dtf.vertical_anchor = MSO_ANCHOR.MIDDLE
        p = dtf.paragraphs[0]
        p.alignment = PP_ALIGN.CENTER
        add_runs(p, row[1], theme, s2, theme.text)


# ── 레이아웃: equation ─────────────────────────────────────────


def layout_equation(slide, data, ctx: DeckContext):
    visual = data.visual
    where = data.title
    theme = ctx.theme
    terms = visual.get("terms") or []
    result = visual.get("result") or {}
    if not terms or not result.get("icon"):
        raise ValueError(
            f"[{where}] equation 레이아웃에는 terms와 result.icon이 필요합니다"
        )
    term_w, op_w, res_w, d, rd = 1.9, 0.5, 2.5, 1.25, 1.55
    cy = 2.35
    labels = [t.get("label", "") for t in terms]
    # 라벨 상자(폭 term_w-0.1)마다 자기 안쪽 폭·높이로 맞춘 뒤 최솟값으로 통일한다.
    label_size = unified_min(
        fit_font_size([lb], term_w - 0.1 - 2 * TEXT_INSET_IN, 0.75, 16, 12)
        for lb in labels
    )
    x = MARGIN_L_IN
    for i, term in enumerate(terms):
        cx = x + term_w / 2
        add_icon_circle(
            slide,
            ctx.assets,
            theme,
            term["icon"],
            Inches(cx - d / 2),
            Inches(cy - d / 2),
            Inches(d),
            theme.secondary,
        )
        centered_cell(
            slide,
            ctx,
            labels[i],
            cx,
            cy + d / 2 + 0.08,
            term_w,
            0.75,
            label_size,
            theme.primary,
        )
        op = "=" if i == len(terms) - 1 else "+"
        centered_cell(
            slide,
            ctx,
            op,
            x + term_w + op_w / 2,
            cy - 0.45,
            op_w,
            0.9,
            40,
            theme.emphasis,
            wrap=False,
            name="equation-op",
        )
        x += term_w + op_w
    add_circle(
        slide,
        Inches(x + (res_w - rd) / 2),
        Inches(cy - rd / 2),
        Inches(rd),
        theme.primary,
        line=theme.emphasis,
        line_w=4,
    )
    add_icon_circle(
        slide,
        ctx.assets,
        theme,
        result["icon"],
        Inches(x + (res_w - d) / 2),
        Inches(cy - d / 2),
        Inches(d),
        theme.primary,
    )
    centered_cell(
        slide,
        ctx,
        result.get("label", ""),
        x + res_w / 2,
        cy + rd / 2 + 0.08,
        res_w,
        0.75,
        18,
        theme.primary,
    )
    items, examples = split_bullets(data.bullets)
    chips, items = take_chips(visual, items, where)
    bottom = CONTENT_BOTTOM_IN
    if chips:
        bottom -= draw_chips(slide, ctx, chips, bottom) + CHIPS_TOP_GAP_IN
    if examples:
        ex_h = min(1.6, 1.1 * len(examples))
        stack_bubbles(
            slide, examples, ctx, MARGIN_L_IN, bottom - ex_h, CONTENT_W_IN, ex_h
        )
        bottom -= ex_h + 0.15
    draw_bullets(
        slide, ctx, items, MARGIN_L_IN, 4.35, CONTENT_W_IN, bottom - 4.35, 20, 14
    )


# ── 레이아웃: bullets(기본) ────────────────────────────────────


def layout_bullets(slide, data, ctx: DeckContext):
    theme = ctx.theme
    items, examples = split_bullets(data.bullets)
    chips, items = take_chips(data.visual, items, data.title)
    icon = data.visual.get("icon")
    bottom = CONTENT_BOTTOM_IN
    if chips:
        bottom -= draw_chips(slide, ctx, chips, bottom) + CHIPS_TOP_GAP_IN
    if examples:
        ex_h = min(2.0, 1.15 * len(examples))
        stack_bubbles(
            slide, examples, ctx, MARGIN_L_IN, bottom - ex_h, CONTENT_W_IN, ex_h
        )
        bottom -= ex_h + 0.15
    card_l, card_w = MARGIN_L_IN, CONTENT_W_IN
    if icon:
        # 글머리만 있는 슬라이드도 시각 요소 하나: 색 원 아이콘을 글 영역 왼쪽에 둔다.
        d = 1.2
        add_icon_circle(
            slide,
            ctx.assets,
            theme,
            icon,
            Inches(MARGIN_L_IN),
            Inches(CONTENT_TOP_IN + (bottom - CONTENT_TOP_IN - d) / 2),
            Inches(d),
            theme.secondary,
        )
        card_l = MARGIN_L_IN + d + 0.35
        card_w = CONTENT_R_IN - card_l
    add_round_rect(
        slide,
        Inches(card_l),
        Inches(CONTENT_TOP_IN),
        Inches(card_w),
        Inches(bottom - CONTENT_TOP_IN),
        theme.card,
        line=theme.card_line,
    )
    pad = 0.35
    size = fit_font_size(
        items + data.paragraphs,
        card_w - pad * 2 - 0.3,
        bottom - CONTENT_TOP_IN - 0.3,
        22,
        15,
    )
    box, tf = add_textbox(
        slide,
        Inches(card_l + pad),
        Inches(CONTENT_TOP_IN + pad / 2),
        Inches(card_w - pad * 2),
        Inches(bottom - CONTENT_TOP_IN - pad),
    )
    box.name = "bullet-body"
    for i, b in enumerate(items):
        add_bullet_par(
            tf, b, theme, size, first=i == 0, space_after=10, bold_color=theme.primary
        )
    for para in data.paragraphs:
        p = tf.add_paragraph()
        p.space_after = Pt(8)
        add_runs(p, para, theme, size - 2, theme.text)
