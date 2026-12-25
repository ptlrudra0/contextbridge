#!/usr/bin/env python3
"""Build docs/ContextBridge_Explained.pdf: a plain-language illustrated guide.

This script is self-contained (only reportlab is required) and draws all
illustrations with vector shapes, so there are no image assets to ship.

    python docs/build_explained_pdf.py

The output is ``docs/ContextBridge_Explained.pdf`` next to this script.
"""

from __future__ import annotations

import math
from pathlib import Path

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

W, H = A4
HERE = Path(__file__).resolve().parent
DEFAULT_OUT = HERE / "ContextBridge_Explained.pdf"


# ---------------------------------------------------------------- fonts/colors

WIN = Path("C:/Windows/Fonts")


def _reg(name: str, candidates: list) -> str | None:
    for cand in candidates:
        path = Path(cand)
        if path.exists():
            try:
                pdfmetrics.registerFont(TTFont(name, str(path)))
                return name
            except Exception:
                pass
    return None


_body = _reg(
    "CB-Body",
    [
        WIN / "segoeui.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ],
)
_bold = _reg(
    "CB-Bold",
    [
        WIN / "segoeuib.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ],
)
_italic = _reg(
    "CB-Italic",
    [
        WIN / "segoeuii.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Italic.ttf",
    ],
)
_display = _reg(
    "CB-Display-Bold",
    [
        WIN / "georgiab.ttf",
        WIN / "segoeuib.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ],
)

FONT_BODY = _body or "Helvetica"
FONT_BOLD = _bold or "Helvetica-Bold"
FONT_ITALIC = _italic or FONT_BODY
FONT_DISPLAY = _display or "Helvetica-Bold"


def C(hex_value: str) -> HexColor:
    return HexColor(hex_value)


INK = C("#23303B")
MUTED = C("#5D6874")
FAINT = C("#8A939C")
PAPER = C("#FFFDF8")
BG = C("#FBF7EE")
COVER_BG = C("#F6EDDC")
CARD = C("#FFFFFF")
LINE = C("#E4DAC7")
SHADOW = C("#E9E0CF")
NAVY = C("#17324D")
TEAL = C("#0F766E")
TEAL_L = C("#DFF2EE")
TEAL_M = C("#9FD3CB")
CORAL = C("#D35B3C")
CORAL_L = C("#FBE6DC")
AMBER = C("#D99426")
AMBER_L = C("#FCEFD4")
BLUE = C("#2E6FAA")
BLUE_L = C("#E4EFF9")
PURPLE = C("#6B5BA6")
PURPLE_L = C("#EEEAF9")
GREEN = C("#2C8657")
GREEN_L = C("#E2F3E9")
RED = C("#BD3B2D")
RED_L = C("#FBE3DE")
SKY = C("#DCEFF1")
HILL = C("#CBE6CF")
HILL_DARK = C("#9CCDA6")
WATER = C("#B9DDE5")

MARGIN = 50
CW = W - 2 * MARGIN


# ------------------------------------------------------------- drawing helpers


def Y(top: float) -> float:
    return H - top


def text(c, x, top, s, font=None, size=11, color=INK, align="left") -> None:
    font = font or FONT_BODY
    c.setFont(font, size)
    c.setFillColor(color)
    y = Y(top)
    if align == "center":
        c.drawCentredString(x, y, s)
    elif align == "right":
        c.drawRightString(x, y, s)
    else:
        c.drawString(x, y, s)


def box(c, x, top, w, h, fill=None, stroke=None, r=12, lw=1.0, dash=None, shadow=False):
    if shadow:
        c.setFillColor(SHADOW)
        c.roundRect(x + 3, Y(top + h + 4), w, h, r, stroke=0, fill=1)
    if dash:
        c.setDash(dash, 2)
    if fill is not None:
        c.setFillColor(fill)
    if stroke is not None:
        c.setStrokeColor(stroke)
        c.setLineWidth(lw)
    c.roundRect(x, Y(top + h), w, h, r, stroke=1 if stroke is not None else 0, fill=1 if fill is not None else 0)
    if dash:
        c.setDash()


def rect(c, x, top, w, h, fill=None, stroke=None, lw=1.0, dash=None):
    box(c, x, top, w, h, fill=fill, stroke=stroke, r=0, lw=lw, dash=dash)


def circle(c, cx, cy, r, fill=None, stroke=None, lw=1.0):
    if fill is not None:
        c.setFillColor(fill)
    if stroke is not None:
        c.setStrokeColor(stroke)
        c.setLineWidth(lw)
    c.circle(cx, Y(cy), r, stroke=1 if stroke is not None else 0, fill=1 if fill is not None else 0)


def line(c, x1, t1, x2, t2, color=INK, lw=1.2, dash=None):
    c.saveState()
    c.setStrokeColor(color)
    c.setLineWidth(lw)
    if dash:
        c.setDash(dash, 2)
    c.line(x1, Y(t1), x2, Y(t2))
    c.restoreState()


def poly(c, pts, fill=None, stroke=None, lw=1.2, close=True):
    p = c.beginPath()
    p.moveTo(pts[0][0], Y(pts[0][1]))
    for x, t in pts[1:]:
        p.lineTo(x, Y(t))
    if close:
        p.close()
    if fill is not None:
        c.setFillColor(fill)
    if stroke is not None:
        c.setStrokeColor(stroke)
        c.setLineWidth(lw)
    c.drawPath(p, stroke=1 if stroke is not None else 0, fill=1 if fill is not None else 0)


def curve(c, p0, p1, p2, p3, color=INK, lw=1.5, fill=None, close=False):
    path = c.beginPath()
    path.moveTo(p0[0], Y(p0[1]))
    path.curveTo(p1[0], Y(p1[1]), p2[0], Y(p2[1]), p3[0], Y(p3[1]))
    if fill is not None:
        c.setFillColor(fill)
    if color is not None:
        c.setStrokeColor(color)
        c.setLineWidth(lw)
    c.drawPath(path, stroke=1 if color is not None else 0, fill=1 if fill is not None else 0)


def arc(c, cx, cy, rx, ry, start, extent, color=INK, lw=1.5, dash=None):
    c.saveState()
    c.setStrokeColor(color)
    c.setLineWidth(lw)
    if dash:
        c.setDash(dash, 2)
    c.arc(cx - rx, Y(cy + ry), cx + rx, Y(cy - ry), startAng=start, extent=extent)
    c.restoreState()


def arrow(c, x1, t1, x2, t2, color=INK, lw=1.8, head=6.5, dash=None):
    ang = math.atan2(t2 - t1, x2 - x1)
    line(c, x1, t1, x2, t2, color, lw, dash=dash)
    a1 = ang + math.radians(152)
    a2 = ang - math.radians(152)
    poly(
        c,
        [
            (x2, t2),
            (x2 + head * math.cos(a1), t2 + head * math.sin(a1)),
            (x2 + head * math.cos(a2), t2 + head * math.sin(a2)),
        ],
        fill=color,
    )


def wrap_runs(runs, size: float, width: float):
    lines: list[list[tuple[str, str]]] = []
    cur: list[tuple[str, str]] = []
    cur_w = 0.0

    def flush():
        nonlocal cur, cur_w
        if cur:
            lines.append(cur)
            cur = []
            cur_w = 0.0

    for chunk, font in runs:
        parts = chunk.split("\n")
        for pi, part in enumerate(parts):
            if pi > 0:
                flush()
            words = [w for w in part.split(" ") if w]
            for word in words:
                wsw = pdfmetrics.stringWidth(word, font, size)
                space_w = pdfmetrics.stringWidth(" ", font, size)
                add = wsw + (space_w if cur else 0)
                if cur and cur_w + add > width:
                    flush()
                    add = wsw
                if cur:
                    cur.append((" ", font))
                    cur_w += space_w
                cur.append((word, font))
                cur_w += wsw
    flush()
    return lines


def mixed_para(
    c,
    x: float,
    top: float,
    width: float,
    runs,
    size: float = 10.4,
    leading: float | None = None,
    color=INK,
    align: str = "left",
):
    if isinstance(runs, str):
        runs = [(runs, FONT_BODY)]
    leading = leading or size * 1.42
    lines = wrap_runs(runs, size, width)
    yy = top + size * 0.95
    for ln in lines:
        line_w = sum(pdfmetrics.stringWidth(t, f, size) for t, f in ln)
        xx = x
        if align == "center":
            xx = x + (width - line_w) / 2
        elif align == "right":
            xx = x + width - line_w
        for t, f in ln:
            c.setFont(f, size)
            c.setFillColor(color)
            c.drawString(xx, Y(yy), t)
            xx += pdfmetrics.stringWidth(t, f, size)
        yy += leading
    n = max(1, len(lines))
    return top + n * leading


def para(c, x, top, width, s, size=10.4, leading=None, color=INK, font=None, align="left"):
    return mixed_para(c, x, top, width, [(s, font or FONT_BODY)], size=size, leading=leading, color=color, align=align)


def bullet_list(c, x, top, width, items, size=10.2, leading=14.4, gap=5.2, color=INK, dot_color=TEAL):
    for item in items:
        runs = item if isinstance(item, list) else [(item, FONT_BODY)]
        circle(c, x + 4, top + size * 0.62, 2.1, fill=dot_color)
        top = mixed_para(c, x + 14, top, width - 14, runs, size=size, leading=leading, color=color)
        top += gap
    return top


def chip(c, x, top, label, fill, fg, size=8.0, pad=7.0, h=18.0):
    w = pdfmetrics.stringWidth(label, FONT_BOLD, size) + 2 * pad
    box(c, x, top, w, h, fill=fill, r=h / 2)
    text(c, x + pad, top + h * 0.68, label, FONT_BOLD, size, fg)
    return w


def chip_row(c, top, items, size=8.2, pad=9.0, h=24.0, gap=8.0, center=None):
    """Draw a horizontally centred row of chips: items = [(label, fill, fg), ...]."""
    widths = [pdfmetrics.stringWidth(label, FONT_BOLD, size) + 2 * pad for label, _, _ in items]
    total = sum(widths) + gap * (len(items) - 1)
    cx = (center if center is not None else W / 2) - total / 2
    for (label, fill, fg), w in zip(items, widths):
        chip(c, cx, top, label, fill, fg, size=size, pad=pad, h=h)
        cx += w + gap


def brand_mark(c, x, top, s=18, bg=NAVY, fg=PAPER):
    box(c, x, top, s, s, fill=bg, r=s * 0.24)
    # little bridge arch
    arc(c, x + s * 0.5, top + s * 0.58, s * 0.28, s * 0.32, 0, 180, fg, lw=max(1.2, s * 0.09))
    line(c, x + s * 0.16, top + s * 0.58, x + s * 0.84, top + s * 0.58, fg, lw=max(1.2, s * 0.09))
    line(c, x + s * 0.16, top + s * 0.58, x + s * 0.16, top + s * 0.78, fg, lw=max(1.0, s * 0.07))
    line(c, x + s * 0.84, top + s * 0.58, x + s * 0.84, top + s * 0.78, fg, lw=max(1.0, s * 0.07))


def page_frame(c, page_no: int, total: int, label: str, bg=BG) -> None:
    rect(c, 0, 0, W, H, fill=bg)
    brand_mark(c, MARGIN, 36, 18)
    text(c, MARGIN + 26, 50, "CONTEXTBRIDGE", FONT_BOLD, 8.2, NAVY)
    text(c, W - MARGIN, 50, label.upper(), FONT_BOLD, 7.8, MUTED, align="right")
    line(c, MARGIN, 64, W - MARGIN, 64, LINE, 0.9)
    line(c, MARGIN, H - 46, W - MARGIN, H - 46, LINE, 0.9)
    text(c, MARGIN, H - 32, "ContextBridge - a plain-language guide", FONT_BODY, 8.0, MUTED)
    text(c, W - MARGIN, H - 32, f"page {page_no} of {total}", FONT_BODY, 8.0, MUTED, align="right")


def page_heading(c, kicker: str, title: str, subtitle: str = "") -> float:
    text(c, MARGIN, 94, kicker.upper(), FONT_BOLD, 8.4, TEAL)
    size = 25.0
    while pdfmetrics.stringWidth(title, FONT_DISPLAY, size) > CW and size > 18:
        size -= 1.0
    text(c, MARGIN, 124, title, FONT_DISPLAY, size, NAVY)
    top = 138
    if subtitle:
        top = para(c, MARGIN, top, CW, subtitle, size=11.7, leading=16.6, color=MUTED) + 10
    return top


# ---------------------------------------------------------------------- icons


def icon_page(c, cx, cy, s=16, accent=TEAL, fill=CARD):
    x = cx - s * 0.66
    top = cy - s * 0.86
    w, h = s * 1.32, s * 1.72
    box(c, x, top, w, h, fill=fill, stroke=accent, r=2.5, lw=1.4)
    poly(c, [(x + w - s * 0.42, top), (x + w, top + s * 0.42), (x + w - s * 0.42, top + s * 0.42)], fill=accent)
    for i in range(3):
        line(c, x + s * 0.24, top + s * 0.78 + i * s * 0.3, x + w - s * 0.26, top + s * 0.78 + i * s * 0.3, accent, lw=1.1)


def icon_video(c, cx, cy, s=18, accent=CORAL, fill=CARD):
    box(c, cx - s * 1.05, cy - s * 0.72, s * 2.1, s * 1.44, fill=fill, stroke=accent, r=s * 0.28, lw=1.4)
    poly(c, [(cx - s * 0.2, cy - s * 0.32), (cx + s * 0.42, cy), (cx - s * 0.2, cy + s * 0.32)], fill=accent)


def icon_chat(c, cx, cy, s=18, accent=BLUE, fill=CARD, dots=True):
    box(c, cx - s, cy - s * 0.82, s * 2.0, s * 1.36, fill=fill, stroke=accent, r=s * 0.34, lw=1.4)
    poly(c, [(cx - s * 0.55, cy + s * 0.48), (cx - s * 0.78, cy + s * 0.88), (cx - s * 0.18, cy + s * 0.52)], fill=fill, stroke=accent, lw=1.3)
    if dots:
        for dx in (-0.45, 0, 0.45):
            circle(c, cx + dx * s, cy - s * 0.15, max(1.2, s * 0.09), fill=accent)
    else:
        line(c, cx - s * 0.55, cy - s * 0.28, cx + s * 0.55, cy - s * 0.28, accent, lw=1.2)
        line(c, cx - s * 0.55, cy + s * 0.08, cx + s * 0.3, cy + s * 0.08, accent, lw=1.2)


def icon_note(c, cx, cy, s=16, accent=AMBER, fill=AMBER_L):
    x, top, w = cx - s * 0.82, cy - s * 0.82, s * 1.64
    box(c, x, top, w, w, fill=fill, stroke=accent, r=2.5, lw=1.4)
    poly(c, [(x + w - s * 0.45, top + w), (x + w, top + w - s * 0.45), (x + w - s * 0.45, top + w - s * 0.45)], fill=accent)
    for i in range(2):
        line(c, x + s * 0.25, top + s * 0.5 + i * s * 0.32, x + w - s * 0.36, top + s * 0.5 + i * s * 0.32, accent, lw=1.1)


def icon_notebook(c, cx, cy, w, h, color, label, dark=None, sub=""):
    dark = dark or NAVY
    x, top = cx - w / 2, cy - h / 2
    # page block behind
    box(c, x + 4, top + 4, w, h, fill=CARD, stroke=LINE, r=6, lw=0.8)
    box(c, x, top, w, h, fill=color, stroke=dark, r=6, lw=1.0)
    rect(c, x, top, w * 0.16, h, fill=dark)
    # label
    lx, ltop = x + w * 0.26, top + h * 0.2
    lw, lh = w * 0.62, h * 0.44
    box(c, lx, ltop, lw, lh, fill=PAPER, r=3)
    fs = min(9.0, lw / max(4, len(label)) * 1.35)
    text(c, lx + lw / 2, ltop + lh * 0.5 + fs * 0.25, label, FONT_BOLD, fs, color, align="center")
    if sub:
        text(c, lx + lw / 2, ltop + lh * 0.82, sub, FONT_BODY, max(5.0, fs * 0.62), MUTED, align="center")
    # elastic band
    line(c, x + w * 0.86, top + 2, x + w * 0.86, top + h - 2, dark, lw=1.4)


def icon_robot(c, cx, cy, s=18, accent=PURPLE, fill=PURPLE_L):
    # shoulders
    box(c, cx - s * 0.8, cy + s * 0.72, s * 1.6, s * 0.45, fill=fill, stroke=accent, r=s * 0.2, lw=1.3)
    # head
    box(c, cx - s * 0.9, cy - s * 0.72, s * 1.8, s * 1.36, fill=fill, stroke=accent, r=s * 0.32, lw=1.4)
    # ears
    circle(c, cx - s * 1.0, cy - s * 0.05, s * 0.16, fill=accent)
    circle(c, cx + s * 1.0, cy - s * 0.05, s * 0.16, fill=accent)
    # antenna
    line(c, cx, cy - s * 0.72, cx, cy - s * 1.02, accent, lw=1.3)
    circle(c, cx, cy - s * 1.08, s * 0.13, fill=accent)
    # eyes and mouth
    circle(c, cx - s * 0.34, cy - s * 0.18, s * 0.12, fill=INK)
    circle(c, cx + s * 0.34, cy - s * 0.18, s * 0.12, fill=INK)
    box(c, cx - s * 0.3, cy + s * 0.16, s * 0.6, s * 0.18, fill=CARD, stroke=accent, r=s * 0.08, lw=1.0)


def icon_person(c, cx, cy, s=20, shirt=CORAL, skin=C("#F1C9A5"), hair=C("#4A3728")):
    # shoulders / body
    box(c, cx - s * 0.66, cy + s * 0.22, s * 1.32, s * 0.8, fill=shirt, r=s * 0.34)
    # neck
    rect(c, cx - s * 0.14, cy + s * 0.05, s * 0.28, s * 0.32, fill=skin)
    # head
    circle(c, cx, cy - s * 0.22, s * 0.46, fill=skin)
    # hair cap
    arc(c, cx, cy - s * 0.26, s * 0.48, s * 0.42, 0, 180, hair, lw=s * 0.2)
    circle(c, cx - s * 0.16, cy - s * 0.22, max(1.0, s * 0.035), fill=INK)
    circle(c, cx + s * 0.16, cy - s * 0.22, max(1.0, s * 0.035), fill=INK)
    arc(c, cx, cy - s * 0.12, s * 0.16, s * 0.12, 200, 140, INK, lw=1.1)


def icon_shield(c, cx, cy, s=18, accent=GREEN, fill=GREEN_L):
    pts = [
        (cx, cy - s * 0.95),
        (cx + s * 0.8, cy - s * 0.58),
        (cx + s * 0.72, cy + s * 0.22),
        (cx, cy + s * 0.95),
        (cx - s * 0.72, cy + s * 0.22),
        (cx - s * 0.8, cy - s * 0.58),
    ]
    poly(c, pts, fill=fill, stroke=accent, lw=1.5)
    # check
    line(c, cx - s * 0.32, cy + s * 0.02, cx - s * 0.08, cy + s * 0.28, accent, lw=2.0)
    line(c, cx - s * 0.08, cy + s * 0.28, cx + s * 0.4, cy - s * 0.26, accent, lw=2.0)


def icon_lock(c, cx, cy, s=16, accent=NAVY, fill=BLUE_L):
    arc(c, cx, cy - s * 0.18, s * 0.42, s * 0.5, 0, 180, accent, lw=s * 0.16)
    box(c, cx - s * 0.68, cy - s * 0.12, s * 1.36, s * 1.0, fill=fill, stroke=accent, r=s * 0.18, lw=1.4)
    circle(c, cx, cy + s * 0.34, s * 0.14, fill=accent)
    rect(c, cx - s * 0.07, cy + s * 0.4, s * 0.14, s * 0.32, fill=accent)


def icon_bulb(c, cx, cy, s=16, accent=AMBER, fill=AMBER_L):
    circle(c, cx, cy - s * 0.18, s * 0.62, fill=fill, stroke=accent, lw=1.5)
    box(c, cx - s * 0.26, cy + s * 0.38, s * 0.52, s * 0.34, fill=accent, r=s * 0.1)
    line(c, cx - s * 0.2, cy + s * 0.78, cx + s * 0.2, cy + s * 0.78, accent, lw=1.5)
    for ang in (-145, -90, -35):
        rad = math.radians(ang)
        line(
            c,
            cx + s * 0.85 * math.cos(rad),
            cy - s * 0.18 + s * 0.85 * math.sin(rad),
            cx + s * 1.1 * math.cos(rad),
            cy - s * 0.18 + s * 1.1 * math.sin(rad),
            accent,
            lw=1.4,
        )


def icon_flag(c, cx, cy, s=16, accent=RED):
    line(c, cx - s * 0.55, cy - s * 0.85, cx - s * 0.55, cy + s * 0.9, accent, lw=1.8)
    poly(c, [(cx - s * 0.5, cy - s * 0.82), (cx + s * 0.75, cy - s * 0.42), (cx - s * 0.5, cy + s * 0.02)], fill=accent)
    line(c, cx - s * 0.82, cy + s * 0.9, cx - s * 0.28, cy + s * 0.9, accent, lw=1.8)


def icon_search(c, cx, cy, s=16, accent=TEAL, fill=CARD):
    circle(c, cx - s * 0.12, cy - s * 0.12, s * 0.62, fill=fill, stroke=accent, lw=1.7)
    line(c, cx + s * 0.34, cy + s * 0.34, cx + s * 0.86, cy + s * 0.86, accent, lw=2.0)


def icon_check(c, cx, cy, s=16, accent=GREEN, fill=GREEN_L):
    circle(c, cx, cy, s * 0.9, fill=fill, stroke=accent, lw=1.5)
    line(c, cx - s * 0.38, cy + s * 0.02, cx - s * 0.08, cy + s * 0.32, accent, lw=2.0)
    line(c, cx - s * 0.08, cy + s * 0.32, cx + s * 0.42, cy - s * 0.28, accent, lw=2.0)


def icon_question(c, cx, cy, s=16, accent=BLUE, fill=BLUE_L):
    circle(c, cx, cy, s * 0.9, fill=fill, stroke=accent, lw=1.5)
    text(c, cx, cy + s * 0.34, "?", FONT_BOLD, s * 1.25, accent, align="center")


def icon_inbox(c, cx, cy, s=18, accent=AMBER, fill=AMBER_L):
    # tray body
    poly(c, [(cx - s, cy - s * 0.1), (cx - s * 0.78, cy + s * 0.78), (cx + s * 0.78, cy + s * 0.78), (cx + s, cy - s * 0.1)], fill=fill, stroke=accent, lw=1.4)
    box(c, cx - s * 0.55, cy - s * 0.12, s * 1.1, s * 0.16, fill=accent, r=2)
    # papers sticking out
    box(c, cx - s * 0.5, cy - s * 0.9, s * 0.72, s * 0.62, fill=CARD, stroke=accent, r=2, lw=1.0)
    box(c, cx + s * 0.02, cy - s * 0.76, s * 0.62, s * 0.56, fill=CARD, stroke=accent, r=2, lw=1.0)


def icon_cloud(c, cx, cy, s=16, accent=BLUE, fill=BLUE_L):
    box(c, cx - s * 0.95, cy - s * 0.05, s * 1.9, s * 0.68, fill=fill, stroke=accent, r=s * 0.32, lw=1.4)
    circle(c, cx - s * 0.38, cy - s * 0.25, s * 0.5, fill=fill, stroke=accent, lw=1.4)
    circle(c, cx + s * 0.22, cy - s * 0.34, s * 0.62, fill=fill, stroke=accent, lw=1.4)
    # cover internal strokes by redrawing fills slightly smaller
    circle(c, cx - s * 0.38, cy - s * 0.25, s * 0.44, fill=fill)
    circle(c, cx + s * 0.22, cy - s * 0.34, s * 0.56, fill=fill)
    box(c, cx - s * 0.86, cy - s * 0.02, s * 1.72, s * 0.5, fill=fill, r=s * 0.22)


def icon_bucket(c, cx, cy, s=18, accent=BLUE, fill=BLUE_L):
    # safe / lockbox
    box(c, cx - s * 0.85, cy - s * 0.7, s * 1.7, s * 1.5, fill=fill, stroke=accent, r=s * 0.14, lw=1.5)
    box(c, cx - s * 0.58, cy - s * 0.42, s * 1.16, s * 0.94, fill=CARD, stroke=accent, r=s * 0.1, lw=1.2)
    circle(c, cx + s * 0.12, cy + s * 0.05, s * 0.16, fill=accent)
    line(c, cx + s * 0.12, cy + s * 0.05, cx + s * 0.34, cy + s * 0.05, accent, lw=2.0)
    circle(c, cx - s * 0.62, cy - s * 0.25, s * 0.07, fill=accent)
    circle(c, cx - s * 0.62, cy + s * 0.35, s * 0.07, fill=accent)


def icon_server(c, cx, cy, s=18, accent=NAVY, fill=BLUE_L):
    box(c, cx - s * 0.95, cy - s * 0.85, s * 1.9, s * 1.0, fill=fill, stroke=accent, r=s * 0.16, lw=1.4)
    box(c, cx - s * 0.95, cy + s * 0.28, s * 1.9, s * 0.58, fill=fill, stroke=accent, r=s * 0.16, lw=1.4)
    for dy in (-0.58, 0.48):
        circle(c, cx - s * 0.62, cy + s * dy, s * 0.1, fill=accent)
        line(c, cx - s * 0.38, cy + s * dy, cx + s * 0.55, cy + s * dy, accent, lw=1.2)
    line(c, cx - s * 0.28, cy + s * 0.67, cx - s * 0.28, cy + s * 1.0, accent, lw=1.4)
    line(c, cx + s * 0.28, cy + s * 0.67, cx + s * 0.28, cy + s * 1.0, accent, lw=1.4)


def icon_plug(c, cx, cy, s=18, accent=PURPLE, fill=PURPLE_L):
    box(c, cx - s * 0.62, cy - s * 0.2, s * 1.24, s * 0.7, fill=fill, stroke=accent, r=s * 0.18, lw=1.4)
    line(c, cx - s * 0.28, cy - s * 0.2, cx - s * 0.28, cy - s * 0.82, accent, lw=2.0)
    line(c, cx + s * 0.28, cy - s * 0.2, cx + s * 0.28, cy - s * 0.82, accent, lw=2.0)
    line(c, cx, cy + s * 0.5, cx, cy + s * 1.02, accent, lw=2.0)
    line(c, cx, cy + s * 1.02, cx + s * 0.45, cy + s * 1.02, accent, lw=2.0)


def icon_trash(c, cx, cy, s=16, accent=RED, fill=RED_L):
    box(c, cx - s * 0.58, cy - s * 0.42, s * 1.16, s * 1.2, fill=fill, stroke=accent, r=s * 0.12, lw=1.4)
    rect(c, cx - s * 0.82, cy - s * 0.66, s * 1.64, s * 0.2, fill=accent)
    box(c, cx - s * 0.3, cy - s * 0.86, s * 0.6, s * 0.2, fill=accent, r=s * 0.08)
    for dx in (-0.24, 0, 0.24):
        line(c, cx + s * dx, cy - s * 0.2, cx + s * dx, cy + s * 0.55, accent, lw=1.2)


def icon_marker(c, cx, cy, s=16, accent=INK, fill=AMBER_L):
    poly(c, [(cx - s * 0.5, cy + s * 0.45), (cx - s * 0.1, cy - s * 0.5), (cx + s * 0.5, cy - s * 0.22), (cx + s * 0.12, cy + s * 0.82)], fill=fill, stroke=accent, lw=1.4)
    poly(c, [(cx - s * 0.5, cy + s * 0.45), (cx + s * 0.12, cy + s * 0.82), (cx - s * 0.06, cy + s * 0.98)], fill=accent)
    line(c, cx - s * 0.9, cy + s * 0.95, cx + s * 0.8, cy + s * 0.95, accent, lw=2.0)


def icon_archive(c, cx, cy, w=110, h=70, color=AMBER, dark=None):
    dark = dark or C("#A66F16")
    x, top = cx - w / 2, cy - h / 2
    box(c, x, top + h * 0.22, w, h * 0.82, fill=AMBER_L, stroke=dark, r=6, lw=1.3)
    box(c, x - w * 0.04, top, w * 1.08, h * 0.32, fill=color, stroke=dark, r=5, lw=1.3)
    box(c, cx - w * 0.16, top + h * 0.18, w * 0.32, h * 0.2, fill=PAPER, stroke=dark, r=4, lw=1.1)


def icon_export(c, cx, cy, s=16, accent=TEAL, fill=TEAL_L):
    box(c, cx - s * 0.72, cy + s * 0.2, s * 1.44, s * 0.64, fill=fill, stroke=accent, r=s * 0.12, lw=1.4)
    line(c, cx, cy - s * 0.82, cx, cy + s * 0.35, accent, lw=2.0)
    line(c, cx - s * 0.38, cy - s * 0.42, cx, cy - s * 0.82, accent, lw=2.0)
    line(c, cx + s * 0.38, cy - s * 0.42, cx, cy - s * 0.82, accent, lw=2.0)


def icon_pause(c, cx, cy, s=16, accent=CORAL, fill=CORAL_L):
    circle(c, cx, cy, s * 0.9, fill=fill, stroke=accent, lw=1.5)
    box(c, cx - s * 0.32, cy - s * 0.42, s * 0.22, s * 0.84, fill=accent, r=2)
    box(c, cx + s * 0.1, cy - s * 0.42, s * 0.22, s * 0.84, fill=accent, r=2)


def icon_undo(c, cx, cy, s=16, accent=CORAL, fill=CORAL_L):
    """A curved U-turn arrow (used for reversible actions such as unsharing)."""
    lw = max(1.6, s * 0.14)
    x_end, y_end = cx - s * 0.24, cy - s * 0.32
    curve(c, (cx + s * 0.36, cy + s * 0.36), (cx + s * 0.36, cy - s * 0.18),
          (cx + s * 0.10, cy - s * 0.32), (x_end, y_end), accent, lw)
    poly(c, [(x_end - s * 0.26, y_end), (x_end + s * 0.08, y_end - s * 0.24),
             (x_end + s * 0.08, y_end + s * 0.24)], fill=accent)
    line(c, cx - s * 0.30, cy + s * 0.36, cx + s * 0.36, cy + s * 0.36, accent, lw)


def icon_bridge(c, cx, cy, w=160, color=NAVY):
    x1, x2 = cx - w / 2, cx + w / 2
    deck_y = cy - 8
    box(c, x1, deck_y, w, 10, fill=color, r=4)
    arc(c, cx, deck_y + 4, w * 0.38, w * 0.26, 0, 180, color, lw=5)
    for tx in (x1 + w * 0.14, x2 - w * 0.14):
        box(c, tx - 4, deck_y - 34, 8, 44, fill=color, r=2)
        circle(c, tx, deck_y - 38, 5, fill=color)


# ---------------------------------------------------------------- page pieces


# ------------------------------------------------------------ extra helpers


def badge(c, cx, cy, n, fill=TEAL, fg=CARD, r=11.0, size=10.0):
    circle(c, cx, cy, r, fill=fill)
    text(c, cx, cy + size * 0.36, str(n), FONT_BOLD, size, fg, align="center")


def speech_bubble(c, x, top, w, h, s, fill=CARD, stroke=LINE, tail="left", size=9.4, color=INK):
    if tail == "left":
        poly(c, [(x + 18, top + h - 2), (x + 34, top + h - 2), (x + 14, top + h + 12)], fill=fill, stroke=stroke, lw=1.0)
    elif tail == "right":
        poly(c, [(x + w - 34, top + h - 2), (x + w - 18, top + h - 2), (x + w - 14, top + h + 12)], fill=fill, stroke=stroke, lw=1.0)
    box(c, x, top, w, h, fill=fill, stroke=stroke, r=10, lw=1.0)
    para(c, x + 10, top + 9, w - 20, s, size=size, leading=size * 1.34, color=color)


def wave_band(c, y0, amp, periods, phase, fill, bottom=H + 20):
    pts = []
    steps = 60
    for i in range(steps + 1):
        x = W * i / steps
        pts.append((x, y0 + amp * math.sin(phase + 2 * math.pi * periods * i / steps)))
    pts += [(W, bottom), (0, bottom)]
    poly(c, pts, fill=fill)


# ------------------------------------------------------------------- pages


def draw_cover(c, page_no: int, total: int) -> None:
    rect(c, 0, 0, W, H, fill=COVER_BG)
    # soft sky wash
    rect(c, 0, 0, W, 320, fill=C("#F8F1E2"))

    brand_mark(c, MARGIN, 34, 22)
    text(c, MARGIN + 30, 50, "CONTEXTBRIDGE", FONT_BOLD, 9.0, NAVY)
    text(c, W - MARGIN, 50, f"PLAIN-LANGUAGE GUIDE  ·  {total} PAGES", FONT_BOLD, 7.6, MUTED, align="right")
    line(c, MARGIN, 66, W - MARGIN, 66, C("#DDCFB6"), 0.9)

    circle(c, 506, 122, 26, fill=AMBER_L, stroke=AMBER, lw=1.2)
    icon_cloud(c, 250, 95, 14, accent=BLUE, fill=CARD)
    icon_cloud(c, 470, 172, 11, accent=BLUE, fill=CARD)

    text(c, MARGIN, 112, "A PLAIN-LANGUAGE GUIDE", FONT_BOLD, 8.8, TEAL)
    text(c, MARGIN, 161, "ContextBridge", FONT_DISPLAY, 43, NAVY)
    text(c, MARGIN, 193, "A memory bridge between you and your AI helpers", FONT_DISPLAY, 16.5, C("#3E4B57"))

    box(c, MARGIN, 218, 442, 74, fill=CARD, stroke=LINE, r=12, shadow=True)
    para(
        c,
        MARGIN + 16,
        230,
        410,
        "AI helpers are clever, but they forget. This guide explains — in plain words and pictures — "
        "how ContextBridge remembers the right things, for the right project, with you in charge.",
        size=11.6,
        leading=16.0,
        color=INK,
    )

    # landscape
    wave_band(c, 474, 16, 1.2, 0.6, HILL)
    wave_band(c, 548, 12, 1.7, 3.1, HILL_DARK)

    # river between the banks
    river = [(176, 486), (420, 486), (432, H + 10), (164, H + 10)]
    poly(c, river, fill=WATER)
    for yy, xx1, xx2 in [(610, 200, 262), (642, 330, 396), (684, 224, 308), (726, 304, 378)]:
        line(c, xx1, yy, xx2, yy, C("#8FC3CF"), 1.2)

    # banks
    poly(c, [(0, 520), (70, 505), (150, 512), (182, 538), (196, 650), (210, H + 10), (0, H + 10)], fill=HILL_DARK)
    poly(c, [(W, 510), (W - 70, 500), (455, 515), (416, 542), (402, 650), (388, H + 10), (W, H + 10)], fill=HILL_DARK)
    box(c, 168, 588, 260, 14, fill=C("#90C29A"), r=7)

    # bridge and piers
    rect(c, 220, 592, 18, 120, fill=C("#D8C8A8"), stroke=C("#BBA987"), lw=1.0)
    rect(c, 360, 592, 18, 120, fill=C("#D8C8A8"), stroke=C("#BBA987"), lw=1.0)
    icon_bridge(c, W / 2, 584, w=310, color=NAVY)
    # side rails
    line(c, 146, 566, 449, 566, NAVY, 2.0)
    for rx in range(170, 440, 28):
        line(c, rx, 566, rx, 575, NAVY, 1.4)

    # little memory cards travelling over the bridge
    for cx0, lab, col, top0 in [(232, "decision", GREEN, 539), (281, "fact", BLUE, 532), (333, "note", AMBER, 539)]:
        box(c, cx0, top0, 47, 24, fill=CARD, stroke=col, r=4, lw=1.1, shadow=True)
        circle(c, cx0 + 10, top0 + 12, 3.2, fill=col)
        text(c, cx0 + 17, top0 + 15.4, lab, FONT_BOLD, 6.8, INK)

    # bank sign
    box(c, 266, 600, 64, 17, fill=NAVY, r=8)
    text(c, 298, 612, "ContextBridge", FONT_BOLD, 7.0, CARD, align="center")

    # speech bubbles
    speech_bubble(c, 48, 322, 174, 58, "Remember: cap the database pool at 20 — for Apollo.", fill=CARD, stroke=TEAL, tail="left", size=9.5)
    speech_bubble(c, 367, 320, 180, 58, "Got it. I'll keep that with the Apollo project.", fill=CARD, stroke=PURPLE, tail="right", size=9.5)

    # people / robot
    icon_person(c, 98, 545, s=31, shirt=CORAL, hair=C("#4A3728"))
    text(c, 98, 582, "YOU", FONT_BOLD, 7.6, CARD, align="center")
    icon_robot(c, 496, 541, s=24, accent=PURPLE, fill=CARD)
    text(c, 496, 582, "AI HELPER", FONT_BOLD, 7.6, CARD, align="center")

    # bottom panel
    box(c, MARGIN, 712, CW, 70, fill=CARD, stroke=LINE, r=14, shadow=True)
    facts = [
        (TEAL, "Right project", "No accidental mixing"),
        (AMBER, "Honest labels", "A guess stays a guess"),
        (PURPLE, "You stay in control", "Pause, share, export, delete"),
    ]
    colw = (CW - 20) / 3
    for i, (col, head, sub) in enumerate(facts):
        x = MARGIN + 10 + i * colw
        circle(c, x + 12, 747, 6, fill=col)
        text(c, x + 26, 742, head, FONT_BOLD, 9.6, NAVY)
        text(c, x + 26, 756, sub, FONT_BODY, 8.0, MUTED)
        if i < 2:
            line(c, x + colw - 2, 726, x + colw - 2, 768, LINE, 0.8)

    text(c, MARGIN, H - 32, "ContextBridge · a plain-language guide", FONT_BODY, 8.0, MUTED)
    text(c, W - MARGIN, H - 32, f"page {page_no} of {total}", FONT_BODY, 8.0, MUTED, align="right")


def draw_problem(c, page_no: int, total: int) -> None:
    page_frame(c, page_no, total, "The problem")
    top = page_heading(
        c,
        "Why we need this",
        "Your AI helper has a very small notepad",
        "AI assistants are brilliant inside one conversation. Then the next session starts blank, and you explain everything again.",
    )
    y0 = max(top + 4, 190)

    # left illustration panel: forgetting loop
    box(c, MARGIN, y0, 238, 230, fill=CARD, stroke=LINE, r=16, shadow=True)
    text(c, MARGIN + 16, y0 + 24, "Every new chat starts from zero", FONT_BOLD, 11.2, NAVY)
    speech_bubble(c, MARGIN + 12, y0 + 40, 103, 42, "We chose Postgres, remember?", fill=BLUE_L, stroke=BLUE, tail="left", size=8.2)
    speech_bubble(c, MARGIN + 124, y0 + 40, 102, 42, "What database? Which project?", fill=PURPLE_L, stroke=PURPLE, tail="right", size=8.2)
    icon_person(c, MARGIN + 56, y0 + 124, s=22, shirt=CORAL)
    icon_robot(c, MARGIN + 184, y0 + 122, s=17, accent=PURPLE, fill=PURPLE_L)
    arrow(c, MARGIN + 90, y0 + 118, MARGIN + 142, y0 + 118, MUTED, 1.4, 5.5, dash=[3, 3])
    text(c, MARGIN + 119, y0 + 108, "again?", FONT_ITALIC, 7.6, MUTED, align="center")
    box(c, MARGIN + 16, y0 + 166, 206, 46, fill=CORAL_L, r=8)
    para(
        c,
        MARGIN + 27,
        y0 + 174,
        184,
        "New session, empty memory. You repeat the same context you already explained.",
        size=8.9,
        leading=11.8,
        color=INK,
    )

    # right illustration panel: messy notes
    x2 = MARGIN + 257
    box(c, x2, y0, 238, 230, fill=CARD, stroke=LINE, r=16, shadow=True)
    text(c, x2 + 16, y0 + 24, "Notes apps are one flat pile", FONT_BOLD, 11.2, NAVY)
    slips = [
        (x2 + 20, y0 + 52, 84, 34, "random link", AMBER_L, AMBER),
        (x2 + 116, y0 + 42, 96, 34, "chat snippet", BLUE_L, BLUE),
        (x2 + 34, y0 + 94, 92, 34, "old note", GREEN_L, GREEN),
        (x2 + 140, y0 + 86, 76, 34, "video?", PURPLE_L, PURPLE),
        (x2 + 74, y0 + 133, 108, 34, "which project?", CORAL_L, CORAL),
    ]
    for sx, st, sw, sh, label, fill, stroke in slips:
        box(c, sx, st, sw, sh, fill=fill, stroke=stroke, r=5, lw=0.9)
        text(c, sx + sw / 2, st + sh / 2 + 3, label, FONT_BOLD, 7.6, stroke, align="center")
    text(c, x2 + 204, y0 + 124, "?", FONT_DISPLAY, 35, FAINT, align="center")
    box(c, x2 + 16, y0 + 166, 206, 46, fill=AMBER_L, r=8)
    para(
        c,
        x2 + 27,
        y0 + 174,
        184,
        "No project. No source. No way to tell a firm decision from an AI guess.",
        size=8.9,
        leading=11.8,
        color=INK,
    )

    # three problem cards
    cards = [
        (icon_robot, PURPLE, PURPLE_L, "It forgets", "Each new session starts from nothing, so you paste the same context again and again."),
        (icon_archive, AMBER, AMBER_L, "It piles up", "Bookmarks, notes and chat histories grow into one heap with no project order."),
        (icon_question, CORAL, CORAL_L, "It blurs truth", "A casual AI idea looks exactly like a decision your team actually agreed on."),
    ]
    cw = (CW - 24) / 3
    cy = y0 + 247
    for i, (icon, col, light, head, body) in enumerate(cards):
        x = MARGIN + i * (cw + 12)
        box(c, x, cy, cw, 140, fill=CARD, stroke=LINE, r=14, shadow=True)
        circle(c, x + cw / 2, cy + 30, 21, fill=light)
        if icon is icon_archive:
            icon_archive(c, x + cw / 2, cy + 30, w=35, h=26, color=AMBER, dark=C("#8A5A0A"))
        else:
            icon(c, x + cw / 2, cy + 30, s=14, accent=col, fill=CARD)
        text(c, x + cw / 2, cy + 69, head, FONT_BOLD, 11.4, NAVY, align="center")
        para(c, x + 14, cy + 82, cw - 28, body, size=8.9, leading=12.0, color=MUTED, align="center")

    # what if band
    by = cy + 157
    bh = 778 - by
    box(c, MARGIN, by, CW, bh, fill=NAVY, r=16)
    icon_bulb(c, MARGIN + 38, by + bh / 2, s=19, accent=AMBER_L, fill=NAVY)
    text(c, MARGIN + 74, by + 50, "What if memory worked more like a well-kept recipe box?", FONT_BOLD, 12.4, CARD)
    para(
        c,
        MARGIN + 74,
        by + 63,
        CW - 96,
        "Every card says which project it belongs to, where it came from, and whether it is a firm decision, "
        "an open question — or only an AI's suggestion.",
        size=9.8,
        leading=13.6,
        color=C("#DCE6EF"),
    )
    chip_row(
        c,
        by + 104,
        [
            ("Which project?", BLUE_L, BLUE),
            ("Where from?", TEAL_L, TEAL),
            ("How sure?", AMBER_L, C("#8A5A0A")),
        ],
        size=8.8,
        pad=11,
        h=26,
        gap=10,
    )


def draw_big_idea(c, page_no: int, total: int) -> None:
    page_frame(c, page_no, total, "The big idea")
    top = page_heading(
        c,
        "The big idea",
        "A footbridge between work and AI",
        "ContextBridge is the middle path: it picks up context as you work, tidies it into project memory, and hands the right cards back when an AI helper asks.",
    )
    y0 = max(top + 4, 190)
    box(c, MARGIN, y0, CW, 246, fill=C("#EAF4F5"), stroke=C("#D3E6E8"), r=18)

    # water in the middle
    rect(c, 186, y0 + 44, 224, 180, fill=C("#CDE8EC"))
    for wy, xa, xb in [(y0 + 160, 210, 270), (y0 + 190, 300, 372), (y0 + 214, 224, 300), (y0 + 232, 338, 392)]:
        line(c, xa, wy, xb, wy, C("#9BCBD4"), 1.1)

    # two banks
    box(c, MARGIN + 12, y0 + 58, 118, 170, fill=HILL, stroke=HILL_DARK, r=20, lw=1.2)
    box(c, W - MARGIN - 130, y0 + 58, 118, 170, fill=HILL, stroke=HILL_DARK, r=20, lw=1.2)
    text(c, MARGIN + 71, y0 + 80, "YOUR DAY", FONT_BOLD, 8.2, C("#2F5A3B"), align="center")
    text(c, W - MARGIN - 71, y0 + 80, "AI HELPERS", FONT_BOLD, 8.2, C("#2F5A3B"), align="center")

    # source icons on left bank
    icon_page(c, MARGIN + 42, y0 + 122, s=13, accent=TEAL, fill=CARD)
    icon_video(c, MARGIN + 94, y0 + 122, s=12, accent=CORAL, fill=CARD)
    icon_chat(c, MARGIN + 42, y0 + 177, s=12, accent=BLUE, fill=CARD)
    icon_note(c, MARGIN + 94, y0 + 177, s=12, accent=AMBER, fill=AMBER_L)

    # destinations on right bank
    icon_robot(c, W - MARGIN - 71, y0 + 130, s=17, accent=PURPLE, fill=CARD)
    box(c, W - MARGIN - 112, y0 + 173, 38, 30, fill=CARD, stroke=PURPLE, r=6, lw=1.0)
    text(c, W - MARGIN - 93, y0 + 186, "chat", FONT_BOLD, 6.8, PURPLE, align="center")
    box(c, W - MARGIN - 66, y0 + 173, 44, 30, fill=CARD, stroke=PURPLE, r=6, lw=1.0)
    text(c, W - MARGIN - 44, y0 + 186, "MCP", FONT_BOLD, 6.8, PURPLE, align="center")
    box(c, W - MARGIN - 100, y0 + 207, 68, 16, fill=CARD, stroke=LINE, r=5, lw=0.8)
    text(c, W - MARGIN - 66, y0 + 218, "dashboard", FONT_BOLD, 6.5, MUTED, align="center")

    # bridge
    line(c, MARGIN + 130, y0 + 134, MARGIN + 162, y0 + 134, C("#9B8B6C"), 3.0)
    line(c, W - MARGIN - 162, y0 + 134, W - MARGIN - 130, y0 + 134, C("#9B8B6C"), 3.0)
    icon_bridge(c, W / 2, y0 + 143, w=238, color=NAVY)
    box(c, W / 2 - 57, y0 + 45, 114, 23, fill=CARD, stroke=NAVY, r=11, lw=1.0, shadow=True)
    text(c, W / 2, y0 + 60, "ContextBridge", FONT_BOLD, 9.4, NAVY, align="center")

    # cards on the deck
    for cx0, lab, col in [(W / 2 - 84, "decision", GREEN), (W / 2 - 22, "source", BLUE), (W / 2 + 40, "idea", AMBER)]:
        box(c, cx0, y0 + 122, 46, 22, fill=CARD, stroke=col, r=4, lw=1.0)
        circle(c, cx0 + 9, y0 + 133, 2.8, fill=col)
        text(c, cx0 + 15, y0 + 136, lab, FONT_BOLD, 6.4, INK)

    # arrows and labels on the bridge
    text(c, W / 2, y0 + 190, "keep only what belongs", FONT_ITALIC, 7.8, C("#3F6871"), align="center")

    # three step cards
    steps = [
        ("1", TEAL, TEAL_L, "Capture", "Pick up pages, videos, chats, highlights and notes while you work. Refuse sensitive pages and hide secrets."),
        ("2", AMBER, AMBER_L, "Curate", "Sort captures into projects, filter noise, and make memory cards with a kind, a status and a source."),
        ("3", PURPLE, PURPLE_L, "Recall", "Your AI helper asks over MCP and receives this project's cards — plus anything you explicitly shared."),
    ]
    cw = (CW - 24) / 3
    sy = y0 + 262
    for i, (num, col, light, head, body) in enumerate(steps):
        x = MARGIN + i * (cw + 12)
        box(c, x, sy, cw, 158, fill=CARD, stroke=LINE, r=14, shadow=True)
        badge(c, x + 29, sy + 29, num, fill=col, r=13, size=11)
        text(c, x + 49, sy + 34, head, FONT_BOLD, 13.0, NAVY)
        para(c, x + 16, sy + 55, cw - 32, body, size=9.4, leading=12.8, color=MUTED)

    by = sy + 174
    bh = 778 - by
    box(c, MARGIN, by, CW, bh, fill=NAVY, r=16)
    icon_shield(c, MARGIN + 38, by + bh / 2, s=18, accent=TEAL_M, fill=C("#244563"))
    text(c, MARGIN + 74, by + 44, "The bridge rule", FONT_BOLD, 12.2, CARD)
    para(
        c,
        MARGIN + 74,
        by + 57,
        CW - 96,
        "Two projects never see each other's cards by accident. Sharing is one deliberate door — one card at a time, "
        "one direction at a time — and you can close it again.",
        size=9.7,
        leading=13.4,
        color=C("#DCE6EF"),
    )
    chip_row(
        c,
        by + 92,
        [
            ("Own cards only", TEAL_L, TEAL),
            ("Explicit share", GREEN_L, GREEN),
            ("Close it again", CORAL_L, CORAL),
        ],
        size=8.4,
        pad=10,
        h=24,
        gap=8,
    )


def draw_sources(c, page_no: int, total: int) -> None:
    page_frame(c, page_no, total, "Capture")
    top = page_heading(
        c,
        "Capture",
        "Four everyday doorways for context",
        "You do not have to copy-paste anything. ContextBridge can pick things up while you browse, watch and chat — or you can hand it something directly.",
    )
    y0 = max(top + 4, 190)
    cards = [
        {
            "title": "Web pages",
            "tag": "Chrome extension · automatic or manual",
            "icon": icon_page,
            "col": TEAL,
            "light": TEAL_L,
            "bullets": [
                "Useful pages are saved after you stay a moment and scroll — no clicking needed.",
                "Or click “Save this page” in the extension popup whenever you want.",
                "Sign-in, banking, payment and other sensitive pages are always refused.",
            ],
        },
        {
            "title": "YouTube videos",
            "tag": "title, description, time and visible transcript",
            "icon": icon_video,
            "col": CORAL,
            "light": CORAL_L,
            "bullets": [
                "Saves title, channel, description, the moment you are watching and a timestamp link.",
                "“With transcript” opens the visible transcript panel and reads only segments shown on screen.",
                "No unofficial transcript service is called. If the panel is not visible, title and description still save.",
            ],
        },
        {
            "title": "AI conversations",
            "tag": "ChatGPT, Claude, Gemini — and official exports",
            "icon": icon_chat,
            "col": BLUE,
            "light": BLUE_L,
            "bullets": [
                "Visible user and assistant turns are collected from supported chat pages.",
                "Assistant turns are labelled ai_suggestion — never a confirmed decision.",
                "Official ChatGPT and Claude data exports can be imported from the CLI or dashboard.",
            ],
        },
        {
            "title": "Selections & notes",
            "tag": "you point, you choose the kind",
            "icon": icon_note,
            "col": AMBER,
            "light": AMBER_L,
            "bullets": [
                "Highlight text or write a note from the extension popup.",
                "Choose a kind such as decision, idea, question or note.",
                "Manual saves work while auto-capture is paused, but sensitive sites stay blocked and their page text is never taken.",
            ],
        },
    ]
    cw = (CW - 14) / 2
    ch = 207
    for i, card in enumerate(cards):
        x = MARGIN + (i % 2) * (cw + 14)
        y = y0 + (i // 2) * (ch + 12)
        box(c, x, y, cw, ch, fill=CARD, stroke=LINE, r=15, shadow=True)
        rect(c, x, y, 6, ch, fill=card["col"])
        circle(c, x + cw - 31, y + 30, 18, fill=card["light"])
        card["icon"](c, x + cw - 31, y + 30, s=12, accent=card["col"], fill=CARD)
        text(c, x + 20, y + 31, card["title"], FONT_BOLD, 13.2, NAVY)
        text(c, x + 20, y + 46, card["tag"], FONT_ITALIC, 7.7, MUTED)
        yy = y + 60
        for bullet in card["bullets"]:
            circle(c, x + 24, yy + 5.2, 2.1, fill=card["col"])
            yy = para(c, x + 34, yy, cw - 52, bullet, size=8.7, leading=11.7, color=INK) + 3.0

    by = y0 + 2 * ch + 12 + 14
    bh = 778 - by
    box(c, MARGIN, by, CW, bh, fill=CARD, stroke=LINE, r=14, shadow=True)
    div_x = MARGIN + 250
    line(c, div_x, by + 14, div_x, by + bh - 14, LINE, 0.9)

    # left: other doorways as wrapping chips
    lx = MARGIN + 18
    lw = div_x - lx - 16
    text(c, lx, by + 24, "Other doorways", FONT_BOLD, 10.0, NAVY)
    doorways = [
        ("ChatGPT export", BLUE_L, BLUE),
        ("Claude export", BLUE_L, BLUE),
        ("CLI ingest", TEAL_L, TEAL),
        ("MCP ingest_activity", PURPLE_L, PURPLE),
        ("Dashboard Capture", CORAL_L, CORAL),
        ("HTTP API", AMBER_L, C("#8A5A0A")),
    ]
    cx0, cy0 = lx, by + 36
    for label, fill, fg in doorways:
        cw0 = pdfmetrics.stringWidth(label, FONT_BOLD, 7.0) + 12
        if cx0 + cw0 > lx + lw:
            cx0 = lx
            cy0 += 22
        chip(c, cx0, cy0, label, fill, fg, size=7.0, pad=6, h=17)
        cx0 += cw0 + 4
    para(
        c,
        lx,
        cy0 + 25,
        lw,
        "Every doorway feeds the same pipeline — same privacy gate, same honest labels.",
        size=7.8,
        leading=10.2,
        color=MUTED,
        font=FONT_ITALIC,
    )

    # right: non-negotiables, wrapped inside their column
    rx = div_x + 16
    rw = W - MARGIN - 16 - rx
    text(c, rx, by + 24, "Always true", FONT_BOLD, 10.0, NAVY)
    truths = [
        "Secrets are redacted before anything is stored.",
        "You can pause all auto-capture or switch off any source.",
        "Sensitive pages are refused — manual saves cannot bypass that.",
        "Raw accepted history is kept, even when a capture is filtered.",
    ]
    yy = by + 36
    for line_s in truths:
        circle(c, rx + 4, yy + 5.3, 2.0, fill=TEAL)
        yy = para(c, rx + 12, yy, rw - 12, line_s, size=8.3, leading=11.3, color=INK) + 3.4


def draw_pipeline(c, page_no: int, total: int) -> None:
    page_frame(c, page_no, total, "The pipeline")
    top = page_heading(
        c,
        "The pipeline",
        "What happens after something is captured",
        "One shared path handles every source. Each station cleans the capture, files it, or sends it to a human for a decision.",
    )
    y0 = max(top + 2, 190)
    cw = 152.0
    gap = (CW - 3 * cw) / 2
    ch = 168.0
    row_gap = 30.0

    stations = [
        ("Privacy gate", icon_shield, GREEN, GREEN_L, "Pause and source switches are checked. Excluded and sensitive sites are refused, and secrets are hidden before saving.", "refused before storage"),
        ("Keep the receipt", icon_page, TEAL, TEAL_L, "The accepted capture is saved as a raw event with source, time and fingerprint. History is never rewritten.", "raw event · never rewritten"),
        ("Which project?", icon_search, BLUE, BLUE_L, "The classifier compares text, keywords, domain and past corrections. A clear winner is filed; doubts go to the Inbox.", "clear winner or Inbox"),
        ("Worth keeping?", icon_marker, AMBER, AMBER_L, "Low-value visits and tiny snippets below the relevance bar are marked filtered. Manual saves always count.", "low value → filtered"),
        ("Make cards", icon_note, PURPLE, PURPLE_L, "Up to six candidate memories are extracted, each with a kind, status, confidence and provenance.", "up to 6 cards"),
        ("File carefully", icon_check, TEAL, TEAL_L, "Duplicates corroborate. Conflicts become contradicts. Only newer, confident, authoritative cards may supersede an old one.", "supersede only when safe"),
    ]
    positions = [
        (0, 0), (1, 0), (2, 0),
        (2, 1), (1, 1), (0, 1),
    ]
    card_boxes = []
    for i, (head, icon, col, light, body, footer) in enumerate(stations):
        col_i, row_i = positions[i]
        x = MARGIN + col_i * (cw + gap)
        y = y0 + row_i * (ch + row_gap)
        card_boxes.append((x, y))
        box(c, x, y, cw, ch, fill=CARD, stroke=LINE, r=13, shadow=True)
        circle(c, x + 24, y + 25, 17, fill=light)
        icon(c, x + 24, y + 25, s=10.5, accent=col, fill=CARD)
        badge(c, x + cw - 13, y + 17, i + 1, fill=col, r=8.2, size=8.0)
        text(c, x + 48, y + 29, head, FONT_BOLD, 10.2, NAVY)
        para(c, x + 12, y + 52, cw - 24, body, size=9.0, leading=12.3, color=INK)
        line(c, x + 12, y + ch - 27, x + cw - 12, y + ch - 27, LINE, 0.7)
        text(c, x + 12, y + ch - 11, footer, FONT_ITALIC, 7.2, col)

    # arrows across top row
    for i in range(2):
        x1 = card_boxes[i][0] + cw + 3
        x2 = card_boxes[i + 1][0] - 3
        yy = card_boxes[i][1] + ch / 2
        arrow(c, x1, yy, x2, yy, TEAL, 1.8, 5.5)
    # down arrow from 3 to 4
    x3, y3 = card_boxes[2]
    x4, y4 = card_boxes[3]
    arrow(c, x3 + cw / 2, y3 + ch + 3, x4 + cw / 2, y4 - 4, TEAL, 1.8, 5.5)
    # arrows right-to-left on bottom row
    for i in range(3, 5):
        x1 = card_boxes[i][0] - 3
        x2 = card_boxes[i + 1][0] + cw + 3
        yy = card_boxes[i][1] + ch / 2
        arrow(c, x1, yy, x2, yy, TEAL, 1.8, 5.5)

    by = y0 + 2 * ch + row_gap + 16
    bh = 778 - by
    box(c, MARGIN, by, 241, bh, fill=CARD, stroke=LINE, r=14, shadow=True)
    icon_lock(c, MARGIN + 28, by + 25, s=10, accent=RED, fill=RED_L)
    text(c, MARGIN + 46, by + 29, "Turned away at the door", FONT_BOLD, 11.2, NAVY)
    left_items = [
        "Auto-capture is paused, or that source is switched off.",
        "The site is on your excluded-domains list.",
        "The address is sensitive: sign-in, banking, payment, wallet, password manager or local/private.",
        "The capture is empty or not a supported web address.",
    ]
    yy = by + 47
    for item in left_items:
        circle(c, MARGIN + 20, yy + 5.2, 2.1, fill=RED)
        yy = para(c, MARGIN + 30, yy, 197, item, size=8.6, leading=11.6, color=INK) + 4.2
    para(c, MARGIN + 16, yy + 1, 208, "Refused and empty captures are never stored. Manual saves can bypass pause or exclusions — never a sensitive URL.", size=7.9, leading=10.6, color=MUTED, font=FONT_ITALIC)

    x2 = MARGIN + 254
    box(c, x2, by, 241, bh, fill=CARD, stroke=LINE, r=14, shadow=True)
    icon_check(c, x2 + 28, by + 25, s=10, accent=TEAL, fill=TEAL_L)
    text(c, x2 + 46, by + 29, "Retries and second chances", FONT_BOLD, 11.2, NAVY)
    right_items = [
        "A failed processing step is retried, up to 3 attempts, with the error kept on the event.",
        "Low confidence or a close call waits in the Inbox — never guessed into a project.",
        "Filtered and duplicate events remain in raw history with a clear status.",
        "Filing or dismissing an Inbox event records feedback for next time.",
    ]
    yy = by + 47
    for item in right_items:
        circle(c, x2 + 20, yy + 5.2, 2.1, fill=TEAL)
        yy = para(c, x2 + 30, yy, 197, item, size=8.6, leading=11.6, color=INK) + 4.2
    para(c, x2 + 16, yy + 1, 208, "Every accepted event keeps its provenance, even if it ends up filtered, duplicate or replaced.", size=7.9, leading=10.6, color=MUTED, font=FONT_ITALIC)


def draw_two_layers(c, page_no: int, total: int) -> None:
    page_frame(c, page_no, total, "Two layers")
    top = page_heading(
        c,
        "Two layers, one database",
        "A shoebox and a recipe box",
        "ContextBridge keeps two kinds of memory side by side in one SQLite file. They do different jobs, and neither replaces the other.",
    )
    y0 = max(top + 2, 190)
    pw = (CW - 20) / 2
    ph = 258
    # left panel - shoebox
    box(c, MARGIN, y0, pw, ph, fill=CARD, stroke=LINE, r=15, shadow=True)
    text(c, MARGIN + 16, y0 + 24, "Shoebox: raw history", FONT_BOLD, 12.4, NAVY)
    text(c, MARGIN + 16, y0 + 38, "table · capture_events", FONT_BOLD, 7.6, AMBER)
    cx = MARGIN + pw / 2
    # papers sticking out
    for px, pt, pw0, ph0, col in [(cx - 64, y0 + 64, 46, 50, BLUE_L), (cx - 12, y0 + 54, 52, 60, GREEN_L), (cx + 40, y0 + 68, 40, 46, CORAL_L)]:
        box(c, px, pt, pw0, ph0, fill=col, stroke=LINE, r=3, lw=0.8)
        line(c, px + 8, pt + 14, px + pw0 - 8, pt + 14, FAINT, 0.8)
    # box body and lid
    box(c, cx - 78, y0 + 106, 156, 76, fill=C("#EAD2A3"), stroke=C("#A77A3A"), r=8, lw=1.4)
    box(c, cx - 84, y0 + 96, 168, 24, fill=C("#D8B372"), stroke=C("#A77A3A"), r=7, lw=1.3)
    box(c, cx - 44, y0 + 126, 88, 28, fill=PAPER, stroke=C("#A77A3A"), r=4, lw=0.9)
    text(c, cx, y0 + 143, "RAW EVENTS", FONT_BOLD, 7.6, C("#7A5725"), align="center")
    para(
        c,
        MARGIN + 16,
        y0 + 198,
        pw - 32,
        "Every accepted capture is kept here — even if it was filtered, duplicated or replaced later. This is the honest record of what you saw.",
        size=9.1,
        leading=12.4,
        color=INK,
    )

    # right panel - recipe box
    x2 = MARGIN + pw + 20
    box(c, x2, y0, pw, ph, fill=CARD, stroke=LINE, r=15, shadow=True)
    text(c, x2 + 16, y0 + 24, "Recipe box: curated memory", FONT_BOLD, 12.4, NAVY)
    text(c, x2 + 16, y0 + 38, "table · items", FONT_BOLD, 7.6, TEAL)
    cx2 = x2 + pw / 2
    # labelled dividers/cards
    for i, (lab, col, fill) in enumerate([("Decision", GREEN, GREEN_L), ("Question", BLUE, BLUE_L), ("Finding", TEAL, TEAL_L)]):
        tx = cx2 - 72 + i * 49
        box(c, tx, y0 + 63 + (i % 2) * 8, 46, 52, fill=fill, stroke=col, r=4, lw=0.9)
        text(c, tx + 23, y0 + 78 + (i % 2) * 8, lab, FONT_BOLD, 6.7, col, align="center")
        line(c, tx + 8, y0 + 88 + (i % 2) * 8, tx + 38, y0 + 88 + (i % 2) * 8, col, 0.9)
        line(c, tx + 8, y0 + 96 + (i % 2) * 8, tx + 30, y0 + 96 + (i % 2) * 8, col, 0.9)
    box(c, cx2 - 78, y0 + 106, 156, 76, fill=TEAL_L, stroke=TEAL, r=8, lw=1.4)
    box(c, cx2 - 84, y0 + 96, 168, 24, fill=TEAL_M, stroke=TEAL, r=7, lw=1.3)
    box(c, cx2 - 47, y0 + 126, 94, 28, fill=PAPER, stroke=TEAL, r=4, lw=0.9)
    text(c, cx2, y0 + 143, "CURATED ITEMS", FONT_BOLD, 7.6, TEAL, align="center")
    para(
        c,
        x2 + 16,
        y0 + 198,
        pw - 32,
        "The useful cards: one clear statement, kind and status, confidence, source link and time. This is what AI helpers search.",
        size=9.1,
        leading=12.4,
        color=INK,
    )

    # comparison band
    cy = y0 + ph + 12
    ch = 148
    box(c, MARGIN, cy, CW, ch, fill=CARD, stroke=LINE, r=14, shadow=True)
    colw = (CW - 24) / 3
    cols = [
        ("Shoebox keeps", AMBER, "Full content, source, URL, title, timestamps, status (pending, processed, needs_review, filtered, duplicate), fingerprint and error details."),
        ("Recipe box adds", TEAL, "A clear statement, kind, status, confidence, provenance, superseded_by and relations to other cards."),
        ("What links them", PURPLE, "item_sources connects each card to the capture(s) behind it. item_relations records duplicate, contradicts, supersedes, related, refines and supports. shares stores explicit crossings."),
    ]
    for i, (head, col, body) in enumerate(cols):
        x = MARGIN + 12 + i * colw
        if i:
            line(c, x - 6, cy + 14, x - 6, cy + ch - 14, LINE, 0.9)
        circle(c, x + 8, cy + 24, 4.2, fill=col)
        text(c, x + 18, cy + 28, head, FONT_BOLD, 10.1, NAVY)
        para(c, x + 2, cy + 42, colw - 16, body, size=8.3, leading=11.2, color=MUTED)

    # why both
    by = cy + ch + 12
    bh = 778 - by
    box(c, MARGIN, by, CW, bh, fill=NAVY, r=15)
    icon_archive(c, MARGIN + 40, by + bh / 2 + 1, w=44, h=34, color=AMBER, dark=C("#8C611B"))
    text(c, MARGIN + 76, by + 27, "Why keep both?", FONT_BOLD, 12.2, CARD)
    para(
        c,
        MARGIN + 76,
        by + 42,
        CW - 96,
        "The shoebox keeps the honest record of what you saw; the recipe box is what AI helpers actually search. When a newer decision replaces an older one, the old card is archived — not erased — so you can always ask “where did this come from?” and “what changed?”",
        size=9.45,
        leading=13.0,
        color=C("#DCE6EF"),
    )
    # compact linking flow
    flow = [
        ("capture_events", AMBER_L, AMBER),
        ("item_sources", PURPLE_L, PURPLE),
        ("items", TEAL_L, TEAL),
    ]
    fh = 26.0
    fws = [max(58.0, pdfmetrics.stringWidth(lab, "Courier-Bold", 8.2) + 22) for lab, _, _ in flow]
    arrow_gap = 26.0
    total = sum(fws) + 2 * arrow_gap
    flow_center = MARGIN + 76 + (CW - 96) / 2
    fx = flow_center - total / 2
    fy = by + 94
    for i, ((lab, fill, fg), w) in enumerate(zip(flow, fws)):
        box(c, fx, fy, w, fh, fill=fill, stroke=fg, r=8, lw=0.9)
        text(c, fx + w / 2, fy + 16.5, lab, "Courier-Bold", 8.2, fg, align="center")
        if i < len(flow) - 1:
            arrow(c, fx + w + 4, fy + fh / 2, fx + w + arrow_gap - 4, fy + fh / 2, C("#DCE6EF"), 1.4, 5.0)
        fx += w + arrow_gap


def draw_statuses(c, page_no: int, total: int) -> None:
    page_frame(c, page_no, total, "Honest labels")
    top = page_heading(
        c,
        "Honest labels",
        "A guess is never dressed up as a decision",
        "Every curated card has a status stamp. The stamp tells you — and the AI — how much weight the card deserves.",
    )
    y0 = max(top + 2, 190)
    statuses = [
        ("Confirmed decision", "confirmed_decision", "You or the team decided this.", GREEN, GREEN_L, icon_check),
        ("Constraint", "constraint", "A limit that must be respected.", NAVY, BLUE_L, icon_lock),
        ("Requirement", "requirement", "Something that must be done.", BLUE, BLUE_L, icon_flag),
        ("Sourced finding", "sourced_finding", "Learned from a page, video or chat.", BLUE, BLUE_L, icon_search),
        ("Verified discovery", "verified_discovery", "A finding someone confirmed.", TEAL, TEAL_L, icon_check),
        ("Completed implementation", "completed_implementation", "Work that is actually finished.", GREEN, GREEN_L, icon_check),
        ("Unresolved question", "unresolved_question", "Still open; needs an answer.", BLUE, BLUE_L, icon_question),
        ("Possible idea", "possible_idea", "A maybe — not a decision yet.", AMBER, AMBER_L, icon_bulb),
        ("AI suggestion", "ai_suggestion", "Proposed by AI; not confirmed.", PURPLE, PURPLE_L, icon_robot),
        ("User note", "user_note", "A plain note you wrote.", AMBER, AMBER_L, icon_note),
        ("Activity", "activity", "Routine history; low priority.", MUTED, C("#EEF0F2"), icon_marker),
    ]
    cw = (CW - 15) / 2
    ch = 63
    gap = 7
    for i, (label, code, desc, col, light, icon) in enumerate(statuses):
        x = MARGIN + (i % 2) * (cw + 15)
        y = y0 + (i // 2) * (ch + gap)
        box(c, x, y, cw, ch, fill=CARD, stroke=LINE, r=11, shadow=True)
        rect(c, x, y + 10, 4.5, ch - 20, fill=col)
        circle(c, x + 24, y + 31, 14, fill=light)
        if icon is icon_flag:
            icon(c, x + 24, y + 31, s=9.5, accent=col)
        else:
            icon(c, x + 24, y + 31, s=9.5, accent=col, fill=CARD)
        text(c, x + 46, y + 20, label, FONT_BOLD, 9.9, NAVY)
        text(c, x + 46, y + 32, code, FONT_BOLD, 6.7, FAINT)
        text(c, x + 46, y + 47, desc, FONT_BODY, 8.7, INK)

    # conflict callout in the last unused half-row slot
    cx = MARGIN + cw + 15
    cy = y0 + 5 * (ch + gap)
    box(c, cx, cy, cw, ch, fill=CORAL_L, stroke=CORAL, r=11, lw=1.0)
    icon_shield(c, cx + 25, cy + 31, s=11, accent=CORAL, fill=CARD)
    text(c, cx + 46, cy + 23, "If two cards disagree", FONT_BOLD, 9.7, C("#8E2E1F"))
    text(c, cx + 46, cy + 37, "ContextBridge flags a conflict", FONT_BOLD, 8.2, C("#8E2E1F"))
    text(c, cx + 46, cy + 50, "instead of quietly picking one.", FONT_BODY, 8.2, INK)

    by = y0 + 6 * ch + 5 * gap + 13
    bh = 778 - by
    box(c, MARGIN, by, CW, bh, fill=CARD, stroke=LINE, r=14, shadow=True)
    text(c, MARGIN + 18, by + 26, "Who may replace an old card?", FONT_BOLD, 11.6, NAVY)
    left_items = [
        "Only an authoritative status may supersede an older card — and only if the new card is at least as recent and not more than 0.12 lower in confidence.",
        "An ai_suggestion never replaces anything. If it conflicts, it becomes a contradicts link for a human to resolve.",
    ]
    right_items = [
        "A superseded card stays archived (superseded_by), never deleted, so you can inspect what changed.",
        "possible_idea and unresolved_question stay open — they do not quietly turn into decisions.",
        "Similar statements corroborate via sources instead of adding a duplicate card.",
    ]
    yy = by + 38
    for item in left_items:
        circle(c, MARGIN + 22, yy + 5, 2.1, fill=TEAL)
        yy = para(c, MARGIN + 32, yy, 210, item, size=8.4, leading=11.2, color=INK) + 6
    yy = by + 38
    rx = MARGIN + 276
    for item in right_items:
        circle(c, rx, yy + 5, 2.1, fill=AMBER)
        yy = para(c, rx + 10, yy, 193, item, size=8.4, leading=11.2, color=INK) + 4
    chip_row(
        c,
        by + bh - 33,
        [
            ("Authoritative only", TEAL_L, TEAL),
            ("Newer + confident", BLUE_L, BLUE),
            ("Old card archived", AMBER_L, C("#8A5A0A")),
        ],
        size=7.2,
        pad=8,
        h=20,
        gap=8,
    )


def draw_isolation(c, page_no: int, total: int) -> None:
    page_frame(c, page_no, total, "Isolation & sharing")
    top = page_heading(
        c,
        "Guardrails",
        "Separate rooms — with one explicit door",
        "Apollo and Orion live in the same database file, but an AI helper asking about one project never sees the other's private cards.",
    )
    y0 = max(top + 2, 190)
    bh = 256
    box(c, MARGIN, y0, CW, bh, fill=C("#EAF4F5"), stroke=C("#D3E6E8"), r=16)

    # houses
    def house(x, col, light, name, cards):
        w, h = 184, 180
        body_top = y0 + 46
        box(c, x, body_top, w, h, fill=CARD, stroke=col, r=9, lw=1.2)
        pts = [(x - 10, body_top + 4), (x + w / 2, y0 + 4), (x + w + 10, body_top + 4)]
        poly(c, pts, fill=col)
        text(c, x + w / 2, body_top - 8, name, FONT_BOLD, 10.6, CARD, align="center")
        for j, (label, c2, l2) in enumerate(cards):
            cx0 = x + 16
            cy0 = body_top + 14 + j * 38
            box(c, cx0, cy0, w - 32, 29, fill=l2, stroke=c2, r=6, lw=0.9)
            circle(c, cx0 + 12, cy0 + 14.5, 3.0, fill=c2)
            text(c, cx0 + 20, cy0 + 18, label, FONT_BOLD, 7.3, INK)
        text(c, x + w / 2, body_top + h - 15, "own memory only", FONT_ITALIC, 7.4, MUTED, align="center")

    house(MARGIN + 8, NAVY, BLUE_L, "APOLLO", [
        ("Decision · pool = 20", GREEN, GREEN_L),
        ("Constraint · tokens = 15m", NAVY, BLUE_L),
        ("Question · cache layer?", BLUE, BLUE_L),
    ])
    house(W - MARGIN - 192, PURPLE, PURPLE_L, "ORION", [
        ("Decision · Zustand state", TEAL, TEAL_L),
        ("Finding · CSS grid works", BLUE, BLUE_L),
        ("Note · demo on Friday", AMBER, AMBER_L),
    ])

    # share path + door
    arrow(c, MARGIN + 198, y0 + 126, W - MARGIN - 196, y0 + 126, GREEN, 1.8, 6.0, dash=[4, 3])
    text(c, W / 2, y0 + 72, "EXPLICIT SHARE", FONT_BOLD, 7.2, GREEN, align="center")
    box(c, W / 2 - 38, y0 + 82, 76, 86, fill=C("#EFF9F2"), stroke=GREEN, r=17, lw=1.2)
    box(c, W / 2 - 29, y0 + 93, 58, 50, fill=CARD, stroke=GREEN, r=6, lw=1.0, shadow=True)
    text(c, W / 2, y0 + 112, "pool = 20", FONT_BOLD, 7.4, NAVY, align="center")
    text(c, W / 2, y0 + 124, "shared from", FONT_BODY, 6.2, MUTED, align="center")
    text(c, W / 2, y0 + 133, "Apollo", FONT_BOLD, 6.8, GREEN, align="center")
    text(c, W / 2, y0 + 187, "one card · one direction", FONT_ITALIC, 7.2, MUTED, align="center")
    text(c, W / 2, y0 + 199, "reversible", FONT_ITALIC, 7.2, MUTED, align="center")

    # SQL band
    sy = y0 + bh + 12
    box(c, MARGIN, sy, CW, 62, fill=CARD, stroke=LINE, r=13, shadow=True)
    text(c, MARGIN + 16, sy + 19, "Isolation happens in SQL before any scoring:", FONT_BOLD, 9.0, NAVY)
    text(c, MARGIN + 16, sy + 38, "WHERE i.project_id = :project OR s.id IS NOT NULL", "Courier-Bold", 8.4, TEAL)
    text(c, MARGIN + 16, sy + 52, "own cards + explicitly shared cards — nothing else is even loaded", FONT_BODY, 7.6, MUTED)
    line(c, MARGIN + 276, sy + 10, MARGIN + 276, sy + 52, LINE, 0.9)
    para(
        c,
        MARGIN + 288,
        sy + 11,
        W - MARGIN - 16 - (MARGIN + 288),
        "The candidate set is built in the database query, not by filtering results afterwards.",
        size=8.2,
        leading=11.0,
        color=MUTED,
    )

    # three cards
    cy = sy + 62 + 13
    cw = (CW - 24) / 3
    cards = [
        ("Invisible by default", icon_lock, NAVY, BLUE_L, "A search only loads this project's cards plus cards explicitly shared into it. There is no after-the-fact filter to bypass."),
        ("Sharing is deliberate", icon_shield, GREEN, GREEN_L, "One card at a time, into one project, in one direction. The receiver sees “shared from Apollo” and nothing else from Apollo."),
        ("Always reversible", icon_undo, CORAL, CORAL_L, "Unshare removes visibility immediately. Nothing is copied: the card still lives in its home project, under its original label."),
    ]
    ch = 155
    for i, (head, icon, col, light, body) in enumerate(cards):
        x = MARGIN + i * (cw + 12)
        box(c, x, cy, cw, ch, fill=CARD, stroke=LINE, r=13, shadow=True)
        circle(c, x + cw / 2, cy + 31, 19, fill=light)
        icon(c, x + cw / 2, cy + 31, s=12, accent=col, fill=CARD)
        text(c, x + cw / 2, cy + 66, head, FONT_BOLD, 10.6, NAVY, align="center")
        para(c, x + 13, cy + 80, cw - 26, body, size=8.6, leading=11.7, color=MUTED, align="center")

    ny = cy + ch + 13
    nh = 778 - ny
    box(c, MARGIN, ny, CW, nh, fill=GREEN_L, stroke=C("#B7DDC4"), r=12)
    icon_lock(c, MARGIN + 31, ny + nh / 2, s=11, accent=GREEN, fill=CARD)
    note_h = 2 * 12.2
    para(
        c,
        MARGIN + 54,
        ny + (nh - note_h) / 2,
        CW - 72,
        "Sharing never opens the reverse direction. An item shared from Apollo into Orion is still Apollo's card; Orion cannot see Apollo's other items.",
        size=8.9,
        leading=12.2,
        color=C("#1F4A31"),
    )


def draw_inbox(c, page_no: int, total: int) -> None:
    page_frame(c, page_no, total, "Review inbox")
    top = page_heading(
        c,
        "The review inbox",
        "When in doubt, ask a human",
        "Automatic routing is helpful, but it should not guess. If a capture is a weak match or a close call between projects, it waits in the Inbox for you.",
    )
    y0 = max(top + 2, 190)
    ph = 214
    box(c, MARGIN, y0, CW, ph, fill=C("#F7F2E7"), stroke=LINE, r=16)

    # left: incoming cards
    text(c, MARGIN + 16, y0 + 22, "A new capture", FONT_BOLD, 8.4, MUTED)
    for cxx, cty, cw0, ch0, col, icon in [
        (66, y0 + 36, 84, 70, TEAL, icon_page),
        (86, y0 + 62, 84, 66, CORAL, icon_video),
        (106, y0 + 88, 84, 62, BLUE, icon_chat),
    ]:
        box(c, cxx, cty, cw0, ch0, fill=CARD, stroke=col, r=7, lw=1.1, shadow=True)
        icon(c, cxx + cw0 / 2, cty + ch0 / 2 - 7, s=10, accent=col, fill=CARD)
        text(c, cxx + cw0 / 2, cty + ch0 - 10, {icon_page: "web page", icon_video: "video", icon_chat: "AI chat"}[icon], FONT_BOLD, 7.2, col, align="center")
    arrow(c, 193, y0 + 102, 222, y0 + 102, NAVY, 1.7, 5.5)

    # classifier
    box(c, 226, y0 + 62, 122, 86, fill=CARD, stroke=NAVY, r=12, lw=1.0, shadow=True)
    icon_search(c, 246, y0 + 83, s=8.5, accent=TEAL, fill=CARD)
    text(c, 260, y0 + 87, "Classifier", FONT_BOLD, 10.0, NAVY)
    para(c, 238, y0 + 101, 98, "Scores each project using text, keywords, domain and past feedback.", size=7.5, leading=9.7, color=MUTED)

    # outcome cards
    arrow(c, 350, y0 + 94, 382, y0 + 62, TEAL, 1.7, 5.5)
    arrow(c, 350, y0 + 116, 382, y0 + 151, AMBER, 1.7, 5.5)

    box(c, 386, y0 + 30, 146, 64, fill=GREEN_L, stroke=GREEN, r=10, lw=1.0)
    icon_check(c, 404, y0 + 51, s=8.5, accent=GREEN, fill=CARD)
    text(c, 419, y0 + 50, "Clear match", FONT_BOLD, 8.8, C("#1F4A31"))
    text(c, 397, y0 + 67, "Filed into the right project", FONT_BODY, 7.8, C("#1F4A31"))
    text(c, 397, y0 + 81, "confidence ≥ 0.34 and margin ≥ 0.06", FONT_BODY, 6.8, C("#3A6B4C"))

    box(c, 386, y0 + 112, 146, 78, fill=AMBER_L, stroke=AMBER, r=10, lw=1.0)
    icon_inbox(c, 405, y0 + 137, s=9, accent=AMBER, fill=CARD)
    text(c, 422, y0 + 134, "Unsure or close call", FONT_BOLD, 8.5, C("#7B4E0D"))
    text(c, 398, y0 + 154, "Waits in the Inbox for a human.", FONT_BODY, 7.8, INK)
    text(c, 398, y0 + 168, "Suggested project and scores are kept.", FONT_BODY, 7.2, MUTED)

    text(c, W / 2, y0 + 200, "Defaults are adjustable in Settings: auto-assign threshold 0.34 · runner-up margin 0.06", FONT_ITALIC, 7.4, MUTED, align="center")

    # three explanatory cards
    cy = y0 + ph + 14
    cw = (CW - 24) / 3
    ch = 170
    cards = [
        ("1", "It suggests, not decides", icon_search, TEAL, TEAL_L, "The Inbox shows the suggested project and the scores behind it, so the choice is visible rather than hidden."),
        ("2", "You file or dismiss", icon_inbox, AMBER, AMBER_L, "Filing extracts cards into the chosen project. Dismissing marks the raw event filtered and makes no cards."),
        ("3", "It learns from you", icon_bulb, PURPLE, PURPLE_L, "Each correction is saved as classification feedback, so similar future captures lean the way you chose."),
    ]
    for i, (num, head, icon, col, light, body) in enumerate(cards):
        x = MARGIN + i * (cw + 12)
        box(c, x, cy, cw, ch, fill=CARD, stroke=LINE, r=13, shadow=True)
        circle(c, x + 29, cy + 29, 17, fill=light)
        icon(c, x + 29, cy + 29, s=9.5, accent=col, fill=CARD)
        badge(c, x + cw - 20, cy + 20, num, fill=col, r=9.5, size=8.8)
        text(c, x + 14, cy + 63, head, FONT_BOLD, 10.2, NAVY)
        para(c, x + 14, cy + 77, cw - 28, body, size=8.6, leading=11.7, color=MUTED)

    # bottom notes
    by = cy + ch + 13
    bh = 778 - by
    box(c, MARGIN, by, CW, bh, fill=CARD, stroke=LINE, r=14, shadow=True)
    text(c, MARGIN + 18, by + 25, "Nothing is lost — and nothing is forced", FONT_BOLD, 11.4, NAVY)
    left_items = [
        "A filed capture is reprocessed for the project you chose; the correction is saved as classification feedback.",
        "A dismissed capture makes no cards. Its raw event stays in history as filtered, with the correction recorded.",
    ]
    right_items = [
        "The event keeps metadata.suggested_project and metadata.classification_scores so you can see why it landed there.",
        "Manual saves and explicit project choices skip routing guesswork. Sparse project keywords may intentionally leave matching captures for review.",
    ]
    yy_left = by + 42
    for item in left_items:
        circle(c, MARGIN + 22, yy_left + 5, 2.1, fill=AMBER)
        yy_left = para(c, MARGIN + 32, yy_left, 210, item, size=8.4, leading=11.2, color=INK) + 6
    yy_right = by + 42
    rx = MARGIN + 275
    for item in right_items:
        circle(c, rx, yy_right + 5, 2.1, fill=TEAL)
        yy_right = para(c, rx + 10, yy_right, 194, item, size=8.4, leading=11.2, color=INK) + 4
    note_top = max(yy_left, yy_right) + 10
    para(
        c,
        MARGIN + 18,
        note_top,
        CW - 36,
        "Every filing or dismissal is a small lesson: future captures with similar words, domain or shape lean the same way.",
        size=7.9,
        leading=10.4,
        color=MUTED,
        font=FONT_ITALIC,
    )


def draw_privacy(c, page_no: int, total: int) -> None:
    page_frame(c, page_no, total, "Privacy & controls")
    top = page_heading(
        c,
        "Privacy & controls",
        "Curtains, locks and a shredder",
        "ContextBridge is local-first, but local still needs manners. These controls decide what is captured, what is hidden, and what leaves your machine.",
    )
    y0 = max(top + 2, 190)
    cw = (CW - 15) / 2
    ch = 138
    row_gap = 10
    cards = [
        ("Pause when you need quiet", icon_pause, CORAL, CORAL_L, "Auto-capture stops everywhere. Manual saves still work — except on sensitive pages, where page content is always refused.", "Auto-capture only"),
        ("Choose your sources", icon_plug, TEAL, TEAL_L, "Web pages, YouTube and AI chats can be switched on or off separately. Manual saves are treated as explicit.", "Web · YouTube · AI chat"),
        ("Excluded domains", icon_lock, NAVY, BLUE_L, "Domains you list are skipped, including their subdomains, before anything is captured. Manage them in Settings, CLI or API.", "Domain + subdomains"),
        ("Sensitive pages always blocked", icon_shield, GREEN, GREEN_L, "Sign-in, account, webmail, banking, payment, wallet, password-manager, local/private and non-web addresses are refused.", "URL checked first"),
        ("Secrets hidden before storage", icon_note, AMBER, AMBER_L, "API keys, cloud keys, bearer tokens, private keys, password assignments and Luhn-valid card numbers are redacted before saving.", "Redact before saving"),
        ("Your data, your call", icon_export, PURPLE, PURPLE_L, "Export JSON (token hashes never included), delete an item, event or project, unshare, or rotate/clear the API token.", "Export · delete · unshare"),
    ]
    for i, (head, icon, col, light, body, tag) in enumerate(cards):
        x = MARGIN + (i % 2) * (cw + 15)
        y = y0 + (i // 2) * (ch + row_gap)
        box(c, x, y, cw, ch, fill=CARD, stroke=LINE, r=13, shadow=True)
        circle(c, x + 28, y + 28, 17, fill=light)
        icon(c, x + 28, y + 28, s=10, accent=col, fill=CARD)
        text(c, x + 52, y + 26, head, FONT_BOLD, 10.5, NAVY)
        para(c, x + 16, y + 47, cw - 32, body, size=8.55, leading=11.4, color=INK)
        chip(c, x + 16, y + ch - 25, tag, light, col, size=7.2, pad=7, h=18)

    grid_bottom = y0 + 3 * ch + 2 * row_gap
    # footnote for sensitive manual notes (kept on one line between grid and band)
    para(
        c,
        MARGIN + 18,
        grid_bottom + 6,
        CW - 36,
        "On a sensitive page, a manual note omits the URL and page text; capturing page content is still refused.",
        size=7.7,
        leading=10.0,
        color=MUTED,
        font=FONT_ITALIC,
    )

    by = grid_bottom + 22
    bh = 778 - by
    box(c, MARGIN, by, CW, bh, fill=NAVY, r=14)
    text(c, MARGIN + 18, by + 25, "If you opt into AWS or run a server", FONT_BOLD, 11.2, CARD)
    colw = (CW - 54) / 2
    lx = MARGIN + 18
    rx = MARGIN + 18 + colw + 18
    text(c, lx, by + 45, "Sanitised snapshots", FONT_BOLD, 8.8, TEAL_M)
    para(
        c,
        lx,
        by + 55,
        colw,
        "Nothing leaves your machine unless you configure S3 or host it. Sync removes the token hash, search log and vectors before upload (secure_delete + VACUUM). Private bucket only — snapshots still contain your projects and memory.",
        size=8.0,
        leading=10.6,
        color=C("#DCE6EF"),
    )
    text(c, rx, by + 45, "API locks", FONT_BOLD, 8.8, TEAL_M)
    para(
        c,
        rx,
        by + 55,
        colw,
        "Token auth (env or stored hash) with constant-time checks, origin allow-list, CORS, JSON-only bodies, no-cors rejection and a 32 MB body cap. serve refuses public hosts without a token. Built-in server is plain HTTP: use the SSH tunnel or add TLS.",
        size=8.0,
        leading=10.6,
        color=C("#DCE6EF"),
    )


def draw_doors(c, page_no: int, total: int) -> None:
    page_frame(c, page_no, total, "Four doors")
    top = page_heading(
        c,
        "Four ways in",
        "Four doors to the same memory",
        "The dashboard, command line, MCP server and HTTP API all read and write the same SQLite database. A rule enforced in one place holds everywhere.",
    )
    y0 = max(top + 2, 190)
    cw = (CW - 14) / 2
    ch = 186
    cards = [
        ("MCP server", "for AI assistants · stdio only", icon_plug, PURPLE, PURPLE_L,
         "Claude Desktop, Claude Code, Cursor, Windsurf, VS Code and any MCP client. 15 tools, 5 resources and 2 prompts.",
         "python -m contextbridge.server"),
        ("Dashboard", "local website · six screens", icon_server, TEAL, TEAL_L,
         "Projects, Capture, Inbox, Activity, Shared, Privacy/Settings. Search, save, review, share, export, manage tokens and unlock with a token.",
         "contextbridge serve"),
        ("Command line", "scripts & quick work", icon_note, AMBER, AMBER_L,
         "Projects, save, search, pack, ingest, inbox, classify, ChatGPT/Claude importers, settings, tokens, export, delete and sync.",
         "contextbridge --help"),
        ("HTTP capture API", "extension + scripts", icon_cloud, CORAL, CORAL_L,
         "Projects, captures, imports, items, search, inbox, shares, relations, settings and export. Token and origin checks protect it when configured.",
         "http://127.0.0.1:8765/api/health"),
    ]
    for i, (head, tag, icon, col, light, body, cmd) in enumerate(cards):
        x = MARGIN + (i % 2) * (cw + 14)
        y = y0 + (i // 2) * (ch + 14)
        box(c, x, y, cw, ch, fill=CARD, stroke=LINE, r=14, shadow=True)
        rect(c, x, y, 6, ch, fill=col)
        circle(c, x + 36, y + 34, 20, fill=light)
        icon(c, x + 36, y + 34, s=12, accent=col, fill=CARD)
        text(c, x + 65, y + 30, head, FONT_BOLD, 12.4, NAVY)
        text(c, x + 65, y + 44, tag, FONT_ITALIC, 7.5, MUTED)
        para(c, x + 18, y + 66, cw - 34, body, size=8.8, leading=11.8, color=INK)
        box(c, x + 16, y + ch - 36, cw - 32, 22, fill=BG, stroke=LINE, r=6, lw=0.7)
        text(c, x + 24, y + ch - 22, cmd, "Courier-Bold", 7.7, col)

    # central database bar
    sy = y0 + 2 * ch + 14 + 12
    box(c, MARGIN, sy, CW, 48, fill=NAVY, r=14)
    text(c, W / 2, sy + 20, "ONE SQLITE FILE (WAL)", FONT_BOLD, 9.2, TEAL_M, align="center")
    text(c, W / 2, sy + 36, "same isolation · same pipeline · same settings · one source of truth", FONT_BOLD, 9.9, CARD, align="center")

    # bottom cards
    by = sy + 48 + 12
    bh = 778 - by
    box(c, MARGIN, by, 241, bh, fill=CARD, stroke=LINE, r=13, shadow=True)
    text(c, MARGIN + 16, by + 24, "Six dashboard screens", FONT_BOLD, 10.2, NAVY)
    chips = [("Projects", TEAL_L, TEAL), ("Capture", CORAL_L, CORAL), ("Inbox", AMBER_L, AMBER), ("Activity", BLUE_L, BLUE), ("Shared", PURPLE_L, PURPLE), ("Privacy / Settings", GREEN_L, GREEN)]
    cx0, cy0 = MARGIN + 16, by + 36
    for label, fill, fg in chips:
        w = pdfmetrics.stringWidth(label, FONT_BOLD, 7.3) + 12
        if cx0 + w > MARGIN + 241 - 14:
            cx0 = MARGIN + 16
            cy0 += 24
        chip(c, cx0, cy0, label, fill, fg, size=7.3, pad=6, h=17)
        cx0 += w + 5
    text(c, MARGIN + 16, by + bh - 14, "Token unlock screen included. No external assets.", FONT_BODY, 7.7, MUTED)

    x2 = MARGIN + 254
    box(c, x2, by, 241, bh, fill=CARD, stroke=LINE, r=13, shadow=True)
    text(c, x2 + 16, by + 24, "Same guarantees everywhere", FONT_BOLD, 10.2, NAVY)
    bullets = [
        "Isolation in SQL before scoring",
        "Every capture runs the same shared pipeline",
        "Nothing leaves your machine unless you configure cloud",
    ]
    yy = by + 38
    for b in bullets:
        circle(c, x2 + 20, yy + 5.2, 2.1, fill=TEAL)
        yy = para(c, x2 + 30, yy, 195, b, size=8.4, leading=11.1, color=INK) + 3.5


def draw_mcp(c, page_no: int, total: int) -> None:
    page_frame(c, page_no, total, "MCP")
    top = page_heading(
        c,
        "MCP, the universal plug",
        "One plug, many AI assistants",
        "MCP (Model Context Protocol) is a common socket for AI apps. ContextBridge speaks it over stdio, so any compatible assistant can look up and update project memory.",
    )
    y0 = max(top + 2, 190)
    ph = 172
    box(c, MARGIN, y0, CW, ph, fill=PURPLE_L, stroke=C("#DCD5F1"), r=16)
    # clients
    for i, label in enumerate(["Claude Desktop", "Cursor", "VS Code / other"]):
        y = y0 + 20 + i * 38
        box(c, 64, y, 104, 32, fill=CARD, stroke=C("#CFC7E8"), r=7, lw=0.9, shadow=True)
        circle(c, 77, y + 16, 4.2, fill=PURPLE)
        text(c, 88, y + 19, label, FONT_BOLD, 7.7, NAVY)
        arrow(c, 169, y + 16, 198, y0 + 82, PURPLE, 1.3, 5.0)
    # server box
    box(c, 202, y0 + 34, 162, 96, fill=CARD, stroke=PURPLE, r=14, lw=1.2, shadow=True)
    icon_plug(c, 225, y0 + 58, s=10, accent=PURPLE, fill=PURPLE_L)
    text(c, 242, y0 + 56, "ContextBridge", FONT_BOLD, 10.6, NAVY)
    text(c, 242, y0 + 69, "MCP server", FONT_BOLD, 8.0, PURPLE)
    text(c, 214, y0 + 91, "15 tools · 5 resources · 2 prompts", FONT_BOLD, 8.3, INK)
    text(c, 214, y0 + 106, "stdio process launched per client", FONT_BODY, 7.5, MUTED)
    arrow(c, 365, y0 + 82, 417, y0 + 82, PURPLE, 1.7, 5.5)
    # sqlite box
    box(c, 420, y0 + 46, 110, 78, fill=CARD, stroke=NAVY, r=12, lw=1.0, shadow=True)
    icon_server(c, 441, y0 + 74, s=9, accent=NAVY, fill=BLUE_L)
    text(c, 456, y0 + 71, "SQLite", FONT_BOLD, 10.4, NAVY)
    text(c, 456, y0 + 84, "one file", FONT_BODY, 7.5, MUTED)
    line(c, 431, y0 + 94, 519, y0 + 94, LINE, 0.8)
    text(c, 432, y0 + 106, "projects · items", FONT_BODY, 7.4, INK)
    text(c, 432, y0 + 117, "events · shares", FONT_BODY, 7.4, INK)
    text(c, W / 2, y0 + 152, "Each client starts its own stdio server process; all of them meet in the same SQLite file.", FONT_BODY, 8.1, MUTED, align="center")

    # three cards
    cy = y0 + ph + 12
    cw = (CW - 24) / 3
    ch = 260
    xs = [MARGIN + i * (cw + 12) for i in range(3)]
    for x, col, light in zip(xs, [PURPLE, TEAL, AMBER], [PURPLE_L, TEAL_L, AMBER_L]):
        box(c, x, cy, cw, ch, fill=CARD, stroke=LINE, r=13, shadow=True)
        rect(c, x, cy, cw, 5, fill=col)

    # card 1 tools
    x = xs[0]
    text(c, x + 12, cy + 25, "15 tools", FONT_BOLD, 12.4, PURPLE)
    text(c, x + 12, cy + 38, "grouped by job", FONT_ITALIC, 7.3, MUTED)
    groups = [
        ("Projects & status (4)", "list_projects, create_project, update_project, get_project_status"),
        ("Memory (3)", "save_context, search_context, get_context_pack"),
        ("Sharing & relations (4)", "list_relations, share_context, unshare_context, list_shares"),
        ("Capture & inbox (3)", "ingest_activity, list_inbox, classify_activity"),
        ("Delete (1)", "delete_context"),
    ]
    yy = cy + 51
    for head, body in groups:
        text(c, x + 12, yy + 7, head, FONT_BOLD, 7.3, PURPLE)
        yy = para(c, x + 12, yy + 12, cw - 24, body, size=7.15, leading=9.4, color=INK) + 5.0
    para(c, x + 12, cy + ch - 27, cw - 24, "save_context uses the same manual-save pipeline.", size=7.0, leading=9.2, color=MUTED, font=FONT_ITALIC)

    # card 2 resources
    x = xs[1]
    text(c, x + 12, cy + 25, "5 resources", FONT_BOLD, 12.4, TEAL)
    text(c, x + 12, cy + 38, "read on demand", FONT_ITALIC, 7.3, MUTED)
    resources = [
        ("contextbridge://guide", "memory model, statuses, isolation, privacy rules"),
        ("contextbridge://projects", "all projects, counts, keywords and policies"),
        ("…/projects/{project}/memory", "curated memory grouped by status, plus conflicts"),
        ("…/projects/{project}/timeline", "recent 100 raw capture events for the project"),
        ("contextbridge://inbox", "up to 50 low-confidence captures awaiting review"),
    ]
    yy = cy + 51
    for name, desc in resources:
        text(c, x + 12, yy + 7, name, "Courier-Bold", 6.7, TEAL)
        yy = para(c, x + 12, yy + 12, cw - 24, desc, size=7.65, leading=9.8, color=INK) + 4.5
    para(c, x + 12, yy + 1.5, cw - 24, "Resources are read-only views; changes go through tools.", size=7.0, leading=9.2, color=MUTED, font=FONT_ITALIC)

    # card 3 prompts
    x = xs[2]
    text(c, x + 12, cy + 25, "2 prompts", FONT_BOLD, 12.4, AMBER)
    text(c, x + 12, cy + 38, "ready-made starts", FONT_ITALIC, 7.3, MUTED)
    yy = cy + 52
    text(c, x + 12, yy + 7, "start_project_session", "Courier-Bold", 7.6, C("#8A5A0A"))
    text(c, x + 12, yy + 18, "arguments: project, topic=\"\"", FONT_BODY, 7.0, MUTED)
    yy = para(c, x + 12, yy + 24, cw - 24, "Returns instructions plus a context pack and top open conflicts, so a session begins with decisions settled and guesses marked unconfirmed.", size=7.8, leading=10.2, color=INK) + 10
    text(c, x + 12, yy + 7, "capture_decision", "Courier-Bold", 7.6, C("#8A5A0A"))
    text(c, x + 12, yy + 18, "arguments: project, decision, reason=\"\"", FONT_BODY, 7.0, MUTED)
    yy = para(c, x + 12, yy + 24, cw - 24, "Turns a user-confirmed decision into a prompt telling the client to save it as confirmed_decision after checking contradictions. The client still makes the tool call.", size=7.8, leading=10.2, color=INK) + 8
    para(c, x + 12, yy, cw - 24, "Prompts return text; the assistant chooses whether to act.", size=7.0, leading=9.2, color=MUTED, font=FONT_ITALIC)

    # bottom manners box
    by = cy + ch + 12
    bh = 778 - by
    box(c, MARGIN, by, CW, bh, fill=CARD, stroke=LINE, r=13, shadow=True)
    text(c, MARGIN + 18, by + 25, "Built-in manners", FONT_BOLD, 11.1, NAVY)
    left = [
        "Only the requested project's memory plus explicit shares is loaded — isolation in SQL before scoring.",
        "Sharing happens only when the user asks, and AI suggestions never overwrite confirmed memory.",
    ]
    right = [
        "Protocol verified with the official MCP SDK over a real stdio server; desktop GUI clients were not auto-driven.",
        "MCP is stdio only, not a network port. The optional AWS host serves the dashboard/capture API; use S3 sync or local MCP.",
    ]
    yy = by + 40
    for item in left:
        circle(c, MARGIN + 22, yy + 5, 2.1, fill=PURPLE)
        yy = para(c, MARGIN + 32, yy, 208, item, size=8.2, leading=10.8, color=INK) + 5
    yy = by + 40
    rx = MARGIN + 274
    for item in right:
        circle(c, rx, yy + 5, 2.1, fill=TEAL)
        yy = para(c, rx + 10, yy, 195, item, size=8.2, leading=10.8, color=INK) + 4


def draw_aws(c, page_no: int, total: int) -> None:
    page_frame(c, page_no, total, "Optional AWS")
    top = page_heading(
        c,
        "Optional AWS",
        "A small rented cottage in the cloud",
        "Core ContextBridge needs no cloud at all. If you want a hosted dashboard, capture API or cross-device sync, there is a small, free-tier-aware stack you run in your own AWS account.",
    )
    y0 = max(top + 2, 190)
    ph = 242
    box(c, MARGIN, y0, CW, ph, fill=C("#EAF4FA"), stroke=C("#D1E3EF"), r=16)
    icon_cloud(c, 82, y0 + 29, s=12, accent=BLUE, fill=CARD)
    icon_cloud(c, 507, y0 + 62, s=8.5, accent=BLUE, fill=CARD)

    # optional bedrock pill
    box(c, 398, y0 + 16, 132, 22, fill=CARD, stroke=BLUE, r=11, lw=0.9)
    icon_cloud(c, 413, y0 + 27, s=6.3, accent=BLUE, fill=BLUE_L)
    text(c, 424, y0 + 30, "Bedrock (optional embeddings)", FONT_BOLD, 7.4, BLUE)

    # laptop
    box(c, 66, y0 + 82, 104, 68, fill=CARD, stroke=NAVY, r=7, lw=1.2, shadow=True)
    text(c, 118, y0 + 102, "dashboard", FONT_BOLD, 7.7, NAVY, align="center")
    for i, fill in enumerate([TEAL_L, CORAL_L, AMBER_L]):
        box(c, 76 + i * 30, y0 + 111, 25, 28, fill=fill, stroke=LINE, r=3, lw=0.7)
        circle(c, 88.5 + i * 30, y0 + 125, 3.2, fill=[TEAL, CORAL, AMBER][i])
    box(c, 58, y0 + 150, 120, 9, fill=NAVY, r=3)
    text(c, 118, y0 + 176, "Your laptop", FONT_BOLD, 8.5, NAVY, align="center")
    text(c, 118, y0 + 187, "extension + browser", FONT_BODY, 6.8, MUTED, align="center")

    # tunnel
    arrow(c, 182, y0 + 112, 238, y0 + 112, TEAL, 1.7, 5.5, dash=[4, 3])
    text(c, 210, y0 + 103, "SSH tunnel", FONT_BOLD, 6.8, TEAL, align="center")
    icon_lock(c, 210, y0 + 130, s=6.5, accent=TEAL, fill=TEAL_L)

    # ec2 cottage
    rect(c, 349, y0 + 55, 13, 26, fill=CARD, stroke=NAVY, lw=1.0)
    box(c, 250, y0 + 86, 128, 80, fill=CARD, stroke=NAVY, r=8, lw=1.2, shadow=True)
    poly(c, [(239, y0 + 88), (314, y0 + 47), (389, y0 + 88)], fill=NAVY)
    text(c, 314, y0 + 104, "EC2 t4g.micro", FONT_BOLD, 8.2, NAVY, align="center")
    text(c, 314, y0 + 116, "ContextBridge service", FONT_BOLD, 7.2, TEAL, align="center")
    text(c, 314, y0 + 127, "port 8765 · plain HTTP", FONT_BODY, 6.6, MUTED, align="center")
    box(c, 299, y0 + 134, 30, 32, fill=TEAL_L, stroke=TEAL, r=3, lw=0.9)
    circle(c, 323, y0 + 152, 1.7, fill=TEAL)
    text(c, 314, y0 + 185, "One small Ubuntu server", FONT_BOLD, 8.5, NAVY, align="center")
    text(c, 314, y0 + 196, "systemd starts the service", FONT_BODY, 6.8, MUTED, align="center")

    # s3
    arrow(c, 380, y0 + 113, 419, y0 + 113, BLUE, 1.6, 5.2, dash=[4, 3])
    text(c, 400, y0 + 104, "sync", FONT_BOLD, 6.8, BLUE, align="center")
    icon_bucket(c, 465, y0 + 112, s=22, accent=BLUE, fill=BLUE_L)
    text(c, 465, y0 + 158, "S3 private bucket", FONT_BOLD, 8.3, NAVY, align="center")
    text(c, 465, y0 + 169, "deploy bundle +", FONT_BODY, 6.8, MUTED, align="center")
    text(c, 465, y0 + 179, "optional snapshots", FONT_BODY, 6.8, MUTED, align="center")

    # caption
    para(
        c,
        MARGIN + 18,
        y0 + 214,
        CW - 36,
        "CloudFormation builds the cottage from one blueprint: VPC, private S3 bucket, narrow IAM role, one Ubuntu arm64 instance and a systemd service. By default only SSH from your own address reaches it; you open the dashboard through a tunnel.",
        size=7.55,
        leading=9.8,
        color=MUTED,
        align="center",
    )

    # three cards
    cy = y0 + ph + 12
    cw = (CW - 24) / 3
    ch = 170
    cards = [
        ("What you run", icon_cloud, BLUE, BLUE_L, "One Ubuntu arm64 instance (t4g.micro by default) with dashboard and capture API, a private S3 bucket, a generated API token, optional Bedrock embeddings and S3 snapshot sync. SSH-only by default."),
        ("What it can cost", icon_bulb, AMBER, AMBER_L, "Terms depend on your account. New accounts after 15 Jul 2025 use credit-based Free Tier; t4g.micro, public IPv4, 20 GB disk, S3 and Bedrock can add charges. Set a budget alarm first."),
        ("What is not done for you", icon_lock, CORAL, CORAL_L, "The assistant cannot create your AWS account, accept terms, enter payment details or make keys. The template and deploy script are offline-tested only — not yet run live against AWS."),
    ]
    for i, (head, icon, col, light, body) in enumerate(cards):
        x = MARGIN + i * (cw + 12)
        box(c, x, cy, cw, ch, fill=CARD, stroke=LINE, r=13, shadow=True)
        circle(c, x + 28, cy + 27, 16, fill=light)
        icon(c, x + 28, cy + 27, s=9.5, accent=col, fill=CARD)
        text(c, x + 14, cy + 56, head, FONT_BOLD, 9.8, NAVY)
        para(c, x + 14, cy + 69, cw - 28, body, size=8.05, leading=10.8, color=INK)

    # commands box
    by = cy + ch + 12
    bh = 778 - by
    box(c, MARGIN, by, CW, bh, fill=CARD, stroke=LINE, r=13, shadow=True)
    text(c, MARGIN + 18, by + 24, "The next steps — run these yourself when your account is ready", FONT_BOLD, 10.6, NAVY)
    cmds = [
        'python -m pip install -e ".[aws]"',
        "python deploy/aws/deploy.py plan",
        "python deploy/aws/deploy.py bundle",
        "python deploy/aws/deploy.py bucket --dry-run",
        "python deploy/aws/deploy.py stack --dry-run \\",
        "    --ssh-cidr <your-ip>/32",
    ]
    yy = by + 42
    for cmd in cmds:
        text(c, MARGIN + 20, yy, cmd, "Courier-Bold", 6.9, TEAL)
        yy += 12.4
    line(c, MARGIN + 272, by + 36, MARGIN + 272, by + bh - 14, LINE, 0.9)
    para(
        c,
        MARGIN + 286,
        by + 38,
        190,
        "plan and bundle only read/build locally; --dry-run makes no AWS calls. Then run bucket and stack for real, wait for first boot, open the dashboard through the SSH tunnel and paste the generated token. Budget alarm, S3 sync, Bedrock, update and teardown: docs/AWS_DEPLOYMENT.md.",
        size=7.95,
        leading=10.7,
        color=MUTED,
    )


def draw_honesty(c, page_no: int, total: int) -> None:
    page_frame(c, page_no, total, "Cloud honesty")
    top = page_heading(
        c,
        "Cloud honesty",
        "What is tested, what is not, what it costs",
        "The AWS pieces are real code, but they were built without an AWS account. Here is the honest line between tested and untested.",
    )
    y0 = max(top + 2, 190)
    cw = (CW - 15) / 2
    ch = 188
    boxes = [
        ("Tested offline", icon_check, GREEN, GREEN_L, C("#EFF9F3"), [
            "15 cloud tests cover deploy plan, deterministic bundle, validation, dry runs and template structure (network, IAM, instance, outputs).",
            "A fake S3 client verifies bucket hardening; a local S3 stub verifies snapshot sync, merge, fingerprint remap and sanitisation.",
            "Fake Bedrock clients verify Titan and Cohere request/response shapes, environment settings and hash fallback.",
            "5 S3 sync tests cover token/search/vector exclusion, newer-wins merge, local-only data and the reindex flag.",
        ]),
        ("NOT yet tested against real AWS", icon_flag, AMBER, AMBER_L, C("#FFF8EA"), [
            "Creating a real S3 bucket, CloudFormation stack, VPC, security group and EC2 instance.",
            "First-boot UserData: package install, venv, systemd startup and first model download.",
            "SSH and tunnel connectivity; live S3 snapshot sync between real machines.",
            "Real Bedrock model access, latency and billing; whether your account qualifies for Free Tier.",
        ]),
    ]
    for i, (head, icon, col, light, bg, items) in enumerate(boxes):
        x = MARGIN + i * (cw + 15)
        box(c, x, y0, cw, ch, fill=bg, stroke=col, r=14, lw=1.1)
        circle(c, x + 28, y0 + 27, 16, fill=light)
        if icon is icon_flag:
            icon(c, x + 28, y0 + 27, s=9.5, accent=col)
        else:
            icon(c, x + 28, y0 + 27, s=9.5, accent=col, fill=CARD)
        text(c, x + 52, y0 + 25, head, FONT_BOLD, 10.4, col if col != AMBER else C("#8A5A0A"))
        yy = y0 + 46
        for item in items:
            circle(c, x + 20, yy + 5.0, 2.0, fill=col)
            yy = para(c, x + 30, yy, cw - 44, item, size=8.15, leading=10.9, color=INK) + 4.0

    # money and safety
    my = y0 + ch + 13
    mh = 164
    box(c, MARGIN, my, CW, mh, fill=CARD, stroke=LINE, r=14, shadow=True)
    text(c, MARGIN + 18, my + 24, "Money and safety — read before pressing go", FONT_BOLD, 11.2, NAVY)
    colw = (CW - 54) / 2
    text(c, MARGIN + 18, my + 44, "Costs to watch", FONT_BOLD, 8.8, CORAL)
    cost_items = [
        "Free Tier changed for accounts created after 15 Jul 2025: credit-based plans and expiry dates, not a permanent free server.",
        "t4g.micro is not guaranteed free; public IPv4, 20 GB gp3 disk, S3 requests/storage and Bedrock tokens can add charges.",
        "Create an AWS Budget alarm (e.g. USD 1–5) before deploying. Teardown: delete stack, empty/delete bucket, delete key pair, check Billing.",
    ]
    yy = my + 54
    for item in cost_items:
        circle(c, MARGIN + 22, yy + 5.0, 2.0, fill=CORAL)
        yy = para(c, MARGIN + 32, yy, colw - 18, item, size=8.05, leading=10.65, color=INK) + 3.5
    rx = MARGIN + 18 + colw + 18
    text(c, rx, my + 44, "Safety defaults", FONT_BOLD, 8.8, GREEN)
    safety_items = [
        "Private S3 with public access blocked, AES256 default encryption and bucket-owner-enforced ownership.",
        "SSH only from your IP /32 by default; port 8765 closed unless you opt in. Narrow IAM role: artifact, sync prefix, optional Bedrock.",
        "Random API token stored root-only on the server, never in git. Built-in server is plain HTTP: use the SSH tunnel (or TLS in front).",
    ]
    yy = my + 54
    for item in safety_items:
        circle(c, rx + 4, yy + 5.0, 2.0, fill=GREEN)
        yy = para(c, rx + 14, yy, colw - 18, item, size=8.05, leading=10.65, color=INK) + 3.5

    # responsible path
    py = my + mh + 13
    ph = 778 - py
    box(c, MARGIN, py, CW, ph, fill=CARD, stroke=LINE, r=14, shadow=True)
    text(c, MARGIN + 18, py + 24, "If you want it hosted, here is the responsible path", FONT_BOLD, 11.2, NAVY)
    steps = [
        "Create your own AWS account, enable MFA, and make a deployment role/user — never paste credentials into this repo or chat.",
        "Install the optional extra: python -m pip install -e \".[aws]\". Make AWS credentials available through the normal boto3 chain.",
        "Create a small budget alarm in AWS Billing → Budgets (for example USD 1–5) so surprises reach your inbox.",
        "Run plan, bundle and the --dry-run checks. Then run bucket and stack --ssh-cidr <your-ip>/32 for real; wait for first boot.",
        "Open the dashboard through the SSH tunnel, paste the generated token, and use the S3 sync settings already on the instance. Delete stack, bucket and key pair after the demo.",
    ]
    yy = py + 44
    for i, item in enumerate(steps):
        badge(c, MARGIN + 28, yy + 6, i + 1, fill=TEAL, r=9.5, size=8.4)
        yy = para(c, MARGIN + 44, yy, CW - 64, item, size=8.25, leading=10.9, color=INK) + 4.5
    para(c, MARGIN + 44, yy + 2, CW - 64, "The assistant cannot do the account sign-up, payment setup or budget alarm for you — those steps belong to you.", size=7.5, leading=9.8, color=MUTED, font=FONT_ITALIC)


def draw_story(c, page_no: int, total: int) -> None:
    page_frame(c, page_no, total, "A week in the life")
    top = page_heading(
        c,
        "A week in the life",
        "Maya, Apollo and a very forgetful assistant",
        "A made-up but realistic week showing how the pieces fit together. Maya is building Apollo, a small team-planning app.",
    )
    y0 = max(top + 2, 190)
    cw = 241.0
    ch = 183.0
    gap_x = CW - 2 * cw
    gap_y = 9.0
    panels = [
        ("Monday · 9:10", "A useful page arrives", TEAL,
         "Maya reads a Postgres sizing guide. After a few seconds and a little scrolling, the extension sends the page. It matches Apollo and becomes a sourced finding."),
        ("Monday · 2:30", "A decision is made", GREEN,
         "Planning with an AI helper, Maya decides: “Cap each pod's pool at 20 connections.” She saves it as a confirmed_decision for Apollo, with the reason."),
        ("Tuesday · 11:00", "A second source agrees", CORAL,
         "She watches a talk and captures it with the visible transcript. It repeats the pool rule. ContextBridge adds the video as another source instead of a duplicate card."),
        ("Wednesday · 10:15", "An AI guess stays a guess", PURPLE,
         "Another assistant suggests raising the pool to 60. It is stored as an ai_suggestion. ContextBridge links it as contradicts — it does not overwrite Maya's confirmed decision."),
        ("Wednesday · 3:40", "A wrong turn goes to the Inbox", AMBER,
         "A community-garden page is captured too. It matches no project, so it waits in the Inbox. Maya dismisses it: the raw event stays filtered, and the correction teaches the classifier."),
        ("Thursday · 4:00", "The assistant remembers", BLUE,
         "Over MCP, Maya asks how many connections each pod gets. The context pack returns 20 per pod, with reason and source. Orion sees none of Apollo's cards; one later share is explicit."),
    ]
    for i, (when, head, col, body) in enumerate(panels):
        x = MARGIN + (i % 2) * (cw + gap_x)
        y = y0 + (i // 2) * (ch + gap_y)
        box(c, x, y, cw, ch, fill=CARD, stroke=LINE, r=13, shadow=True)
        badge(c, x + 23, y + 20, i + 1, fill=col, r=10.5, size=9.2)
        text(c, x + 40, y + 19, when.upper(), FONT_BOLD, 7.4, col)
        text(c, x + 40, y + 33, head, FONT_BOLD, 10.0, NAVY)

        # mini illustration band
        band_top = y + 42
        # panels drawn individually below
        if i == 0:
            icon_page(c, x + 44, band_top + 28, s=12, accent=TEAL, fill=CARD)
            arrow(c, x + 64, band_top + 28, x + 88, band_top + 28, TEAL, 1.5, 4.8)
            box(c, x + 93, band_top + 16, 56, 24, fill=TEAL_L, stroke=TEAL, r=6, lw=0.9)
            text(c, x + 121, band_top + 31, "Apollo", FONT_BOLD, 7.3, TEAL, align="center")
            icon_check(c, x + 170, band_top + 28, s=8.5, accent=GREEN, fill=GREEN_L)
            text(c, x + 184, band_top + 31, "captured", FONT_BOLD, 7.2, MUTED)
        elif i == 1:
            box(c, x + 16, band_top + 11, 164, 38, fill=GREEN_L, stroke=GREEN, r=7, lw=0.9)
            icon_check(c, x + 32, band_top + 30, s=8.0, accent=GREEN, fill=CARD)
            text(c, x + 46, band_top + 26, "Pool = 20 per pod", FONT_BOLD, 8.2, C("#1F4A31"))
            text(c, x + 46, band_top + 38, "confirmed_decision · Apollo", FONT_BOLD, 6.6, GREEN)
            icon_robot(c, x + 200, band_top + 29, s=13, accent=PURPLE, fill=PURPLE_L)
        elif i == 2:
            box(c, x + 18, band_top + 4, 58, 22, fill=CORAL_L, stroke=CORAL, r=4, lw=0.8)
            text(c, x + 47, band_top + 19, "video", FONT_BOLD, 7.0, CORAL, align="center")
            box(c, x + 18, band_top + 30, 58, 22, fill=BLUE_L, stroke=BLUE, r=4, lw=0.8)
            text(c, x + 47, band_top + 45, "page", FONT_BOLD, 7.0, BLUE, align="center")
            arrow(c, x + 79, band_top + 15, x + 106, band_top + 28, TEAL, 1.3, 4.5)
            arrow(c, x + 79, band_top + 41, x + 106, band_top + 30, TEAL, 1.3, 4.5)
            box(c, x + 110, band_top + 9, 112, 40, fill=TEAL_L, stroke=TEAL, r=7, lw=0.9)
            text(c, x + 166, band_top + 26, "Pool = 20", FONT_BOLD, 8.2, C("#134E4A"), align="center")
            text(c, x + 166, band_top + 39, "2 sources linked", FONT_BODY, 6.8, TEAL, align="center")
        elif i == 3:
            icon_robot(c, x + 38, band_top + 29, s=13, accent=PURPLE, fill=PURPLE_L)
            speech_bubble(c, x + 57, band_top + 6, 91, 34, "Try 60 per pod?", fill=PURPLE_L, stroke=PURPLE, tail="left", size=7.6, color=INK)
            arrow(c, x + 150, band_top + 28, x + 169, band_top + 28, CORAL, 1.4, 4.5)
            box(c, x + 173, band_top + 9, 52, 38, fill=GREEN_L, stroke=GREEN, r=6, lw=0.9)
            text(c, x + 199, band_top + 25, "20 stays", FONT_BOLD, 7.4, C("#1F4A31"), align="center")
            text(c, x + 199, band_top + 37, "conflict", FONT_BOLD, 6.4, CORAL, align="center")
            icon_flag(c, x + 164, band_top + 45, s=6.5, accent=CORAL)
        elif i == 4:
            icon_page(c, x + 42, band_top + 28, s=13, accent=CORAL, fill=CARD)
            arrow(c, x + 62, band_top + 28, x + 96, band_top + 28, AMBER, 1.4, 4.5)
            icon_inbox(c, x + 122, band_top + 28, s=21, accent=AMBER, fill=AMBER_L)
            arrow(c, x + 147, band_top + 28, x + 172, band_top + 28, AMBER, 1.4, 4.5)
            box(c, x + 176, band_top + 12, 52, 34, fill=AMBER_L, stroke=AMBER, r=6, lw=0.9)
            text(c, x + 202, band_top + 26, "filtered", FONT_BOLD, 7.1, C("#7B4E0D"), align="center")
            text(c, x + 202, band_top + 37, "+ feedback", FONT_BOLD, 6.4, C("#7B4E0D"), align="center")
        else:
            icon_robot(c, x + 38, band_top + 28, s=13, accent=PURPLE, fill=PURPLE_L)
            speech_bubble(c, x + 60, band_top + 5, 103, 35, "20 per pod — for Apollo.", fill=PURPLE_L, stroke=PURPLE, tail="left", size=7.5, color=INK)
            box(c, x + 174, band_top + 7, 54, 37, fill=GREEN_L, stroke=GREEN, r=6, lw=0.9)
            text(c, x + 201, band_top + 27, "20", FONT_DISPLAY, 15, C("#1F4A31"), align="center")
            text(c, x + 201, band_top + 39, "with source", FONT_BODY, 6.2, GREEN, align="center")

        para(c, x + 14, y + 104, cw - 28, body, size=8.5, leading=11.2, color=INK)


def draw_glossary(c, page_no: int, total: int) -> None:
    page_frame(c, page_no, total, "Glossary & closing")
    top = page_heading(
        c,
        "Plain-word glossary",
        "The words, without the jargon",
        "Keep this page handy if a term in the guide or docs feels technical.",
    )
    y0 = max(top + 2, 186)
    terms = [
        ("Project", "A separate memory box — for example Apollo or Orion. Cards never cross unless explicitly shared."),
        ("Capture event", "The raw record of something accepted: a page, video, chat, selection, note or activity, with source and time."),
        ("Curated item", "A tidy memory card extracted from a capture or saved directly, with a kind, status and source."),
        ("Kind", "What a card is: decision, constraint, requirement, finding, question, implementation, idea, note or activity."),
        ("Status", "How much weight a card deserves, from confirmed_decision and constraint to ai_suggestion and unresolved_question."),
        ("Provenance", "Where a card came from: source URL or app, event, timestamps and confidence."),
        ("Embedding", "A list of numbers that captures meaning so similar text can be found. Vectors stay local and are recomputed after sync."),
        ("Fingerprint", "A SHA-256 hash used to spot the same capture being sent twice."),
        ("Inbox", "Waiting room for low-confidence or ambiguous captures. A human files or dismisses them; the correction teaches routing."),
        ("Isolation", "The SQL rule that builds a candidate set from one project's own cards plus explicit shares before any scoring."),
        ("Explicit share", "One deliberate, one-directional, reversible share of a single card into another project. It keeps its home label."),
        ("Supersede", "A newer, authoritative and not-lower-confidence card replaces an old one; the old card is archived under superseded_by."),
        ("Contradiction", "A flagged conflict (contradicts) between two cards. An AI suggestion never wins; a human decides."),
        ("MCP", "Model Context Protocol — a standard way for AI apps to call tools and read resources. ContextBridge speaks it over stdio."),
        ("Local-first", "Works on your own machine with SQLite and a local embedding model; no account, API key or network needed at runtime."),
        ("Snapshot sync", "Optional sanitised copy of the SQLite database in private S3, merged across devices without deleting local rows."),
        ("Bedrock", "Optional Amazon Bedrock embeddings for hosted vectors. Needs AWS credentials/model access and can cost per token."),
        ("Free Tier", "AWS's limited free or credit plan. Terms depend on account creation date; it is not a guarantee that a server is free."),
    ]
    colw = (CW - 22) / 2
    bottom = y0
    for ci in range(2):
        x = MARGIN + ci * (colw + 22)
        yy = y0
        chunk = terms[ci * 9:(ci + 1) * 9]
        for term, definition in chunk:
            rect(c, x, yy + 1, 3.2, 9.0, fill=TEAL if ci == 0 else PURPLE)
            text(c, x + 9, yy + 9, term, FONT_BOLD, 8.9, TEAL if ci == 0 else PURPLE)
            yy = para(c, x + 9, yy + 12, colw - 10, definition, size=8.05, leading=10.5, color=INK) + 5.0
        bottom = max(bottom, yy)

    gy = min(max(bottom + 6, 570), 588)
    box(c, MARGIN, gy, CW, 88, fill=NAVY, r=14)
    text(c, MARGIN + 20, gy + 21, "THE WHOLE IDEA", FONT_BOLD, 7.8, TEAL_M)
    para(
        c,
        MARGIN + 20,
        gy + 29,
        CW - 40,
        "Capture what you learn. Keep it in the right project and label it honestly. Then any AI helper you trust can look it up when you ask — and only what you meant to share.",
        size=10.7,
        leading=14.3,
        color=CARD,
    )

    fy = gy + 100
    fh = 778 - fy
    box(c, MARGIN, fy, CW, fh, fill=CARD, stroke=LINE, r=13, shadow=True)
    line(c, MARGIN + 247, fy + 12, MARGIN + 247, fy + fh - 12, LINE, 0.9)
    lx = MARGIN + 16
    rx = MARGIN + 263
    text(c, lx, fy + 22, "Built for the AWS SBG CHARUSAT Cloud Project Showcase", FONT_BOLD, 8.3, NAVY)
    para(c, lx, fy + 30, 220, "29 December 2026 · Track 1 (Generative AI & Agentic AI) · MIT licensed · github.com/ptlrudra0/contextbridge", size=7.5, leading=9.8, color=MUTED)
    para(c, lx, fy + 54, 220, "Core is local-first and needs no cloud account. More: README.md, docs/MCP.md, docs/CAPTURE_API.md, docs/AWS_DEPLOYMENT.md, docs/IMPLEMENTATION_STATUS.md.", size=7.3, leading=9.5, color=MUTED)
    text(c, rx, fy + 22, "At a glance", FONT_BOLD, 8.3, NAVY)
    para(c, rx, fy + 30, 218, "15 MCP tools · 5 resources · 2 prompts · 6 dashboard screens · 102 Python tests · 17 Node tests.", size=7.9, leading=10.0, color=INK)
    para(c, rx, fy + 53, 218, "Honest note: the AWS stack is offline-tested only and needs your own account; the unpacked extension was not driven in a real browser here. Details are in docs/IMPLEMENTATION_STATUS.md.", size=7.2, leading=9.4, color=MUTED, font=FONT_ITALIC)


def build_pdf(output=None) -> Path:
    out = Path(output) if output else DEFAULT_OUT
    pages = [
        draw_cover,
        draw_problem,
        draw_big_idea,
        draw_sources,
        draw_pipeline,
        draw_two_layers,
        draw_statuses,
        draw_isolation,
        draw_inbox,
        draw_privacy,
        draw_doors,
        draw_mcp,
        draw_aws,
        draw_honesty,
        draw_story,
        draw_glossary,
    ]
    total = len(pages)
    c = canvas.Canvas(str(out), pagesize=A4)
    c.setTitle("ContextBridge - a plain-language illustrated guide")
    c.setAuthor("ContextBridge")
    c.setSubject("How ContextBridge gives AI assistants a reliable, project-aware memory")
    for i, fn in enumerate(pages, start=1):
        fn(c, i, total)
        c.showPage()
    c.save()
    return out


if __name__ == "__main__":
    path = build_pdf()
    print(f"wrote {path} ({path.stat().st_size} bytes)")
