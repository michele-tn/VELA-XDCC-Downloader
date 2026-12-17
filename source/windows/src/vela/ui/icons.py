"""VELA icon drawn with QPainter from the same shapes as `ic_launcher_foreground.xml` (Android).

A single definition for the window, the tray and the package `.ico` file
(`packaging/make_ico.py`): no binary asset to maintain by hand.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap, QPolygonF

# 108x108 viewport like the Android vector; indigo launcher background.
_BACKGROUND = "#0B0F1E"
_SHAPES: tuple[tuple[str, tuple[tuple[float, float], ...]], ...] = (
    ("#00E5FF", ((54, 26), (54, 72), (30, 72))),
    ("#FF4DCE", ((58, 32), (58, 72), (78, 72))),
    ("#E6E9F5", ((28, 76), (80, 76), (74, 84), (34, 84))),
)


def render(size: int, background: bool = True) -> QImage:
    """Square ARGB image of the icon; without background for the tray on light/dark bars."""
    img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    if background:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(_BACKGROUND))
        radius = size * 0.22
        p.drawRoundedRect(QRectF(0, 0, size, size), radius, radius)
    # With the background the launcher safe zone (central content) is used; without it, it fills more.
    crop = (18.0, 18.0, 72.0) if background else (24.0, 22.0, 60.0)
    scale = size / crop[2]
    p.scale(scale, scale)
    p.translate(-crop[0], -crop[1])
    p.setPen(Qt.PenStyle.NoPen)
    for color, points in _SHAPES:
        p.setBrush(QColor(color))
        p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in points]))
    p.end()
    return img


def app_icon() -> QIcon:
    icon = QIcon()
    for s in (16, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(QPixmap.fromImage(render(s)))
    return icon


# ---------------------------------------------------------------- UI glyphs
#
# Original line icons on a 24x24 grid, stroke 2 with rounded caps: the same visual
# language as the Material Icons Rounded used on Android (D-009), but drawn here
# with QPainterPath, with no system font or downloadable asset (D-044).

_Pts = tuple[tuple[float, float], ...]



class _Glyph:
    def __init__(self, *, lines: tuple[_Pts, ...] = (), closed: tuple[_Pts, ...] = (),
                 circles: tuple[tuple[float, float, float], ...] = (),
                 dots: tuple[tuple[float, float], ...] = (),
                 rects: tuple[tuple[float, float, float, float], ...] = (),
                 filled: tuple[_Pts, ...] = ()) -> None:
        self.lines, self.closed, self.circles = lines, closed, circles
        self.dots, self.rects, self.filled = dots, rects, filled


def _gear() -> _Glyph:
    teeth = tuple(
        ((12 + 7.2 * math.cos(a), 12 + 7.2 * math.sin(a)), (12 + 9.6 * math.cos(a), 12 + 9.6 * math.sin(a)))
        for a in (i * math.pi / 4 for i in range(8))
    )
    return _Glyph(lines=teeth, circles=((12, 12, 3), (12, 12, 6.6)))


GLYPHS: dict[str, _Glyph] = {
    "search": _Glyph(lines=(((15.5, 15.5), (20.5, 20.5)),), circles=((10.5, 10.5, 6.5),)),
    "results": _Glyph(lines=(((9, 7), (20, 7)), ((9, 12), (20, 12)), ((9, 17), (20, 17))),
                      dots=((4.8, 7), (4.8, 12), (4.8, 17))),
    "download": _Glyph(lines=(((12, 3.5), (12, 15)), ((7, 10), (12, 15), (17, 10)), ((5, 20), (19, 20)))),
    "more": _Glyph(dots=((5.5, 12), (12, 12), (18.5, 12))),
    "server": _Glyph(rects=((3.5, 4, 17, 7), (3.5, 13, 17, 7)), dots=((7.5, 7.5), (7.5, 16.5))),
    "folder": _Glyph(closed=(((3, 18.5), (3, 5.5), (9, 5.5), (11, 7.5), (21, 7.5), (21, 18.5)),)),
    "terminal": _Glyph(rects=((3, 4, 18, 16),), lines=(((7, 9), (10, 12), (7, 15)), ((12.5, 15), (17, 15)))),
    "learn": _Glyph(closed=(((2, 9), (12, 4), (22, 9), (12, 14)),),
                    lines=(((6, 11.5), (6, 16), (12, 19), (18, 16), (18, 11.5)), ((22, 9), (22, 14)))),
    "settings": _gear(),
    "pause": _Glyph(lines=(((9, 5.5), (9, 18.5)), ((15, 5.5), (15, 18.5)))),
    "play": _Glyph(closed=(((8, 5), (19, 12), (8, 19)),)),
    "close": _Glyph(lines=(((6, 6), (18, 18)), ((18, 6), (6, 18)))),
    "add": _Glyph(lines=(((12, 5), (12, 19)), ((5, 12), (19, 12)))),
    "back": _Glyph(lines=(((19, 12), (5, 12)), ((11, 6), (5, 12), (11, 18)))),
    "chevron": _Glyph(lines=(((9, 5), (16, 12), (9, 19)),)),
    "open": _Glyph(lines=(((14, 4), (20, 4), (20, 10)), ((20, 4), (11, 13)),
                          ((18, 14), (18, 20), (4, 20), (4, 6), (10, 6)))),
    "copy": _Glyph(rects=((8.5, 8.5, 12, 12),), lines=(((4, 15.5), (4, 4), (15.5, 4)),)),
    "delete": _Glyph(lines=(((4, 7), (20, 7)), ((9, 7), (9, 4), (15, 4), (15, 7)),
                            ((6, 7), (7, 20), (17, 20), (18, 7)), ((10, 11), (10, 16)), ((14, 11), (14, 16)))),
    "filter": _Glyph(closed=(((4, 5), (20, 5), (14, 12), (14, 19), (10, 17), (10, 12)),)),
    "sort": _Glyph(lines=(((4, 7), (20, 7)), ((4, 12), (15, 12)), ((4, 17), (10, 17)))),
    "check": _Glyph(lines=(((5, 12.5), (10, 17.5), (19, 7)),)),
    "error": _Glyph(circles=((12, 12, 9),), lines=(((12, 7), (12, 13)),), dots=((12, 16.5),)),
    "warning": _Glyph(closed=(((12, 3.5), (21.5, 20), (2.5, 20)),), lines=(((12, 9.5), (12, 14)),),
                      dots=((12, 17),)),
    "queue": _Glyph(circles=((12, 12, 9),), lines=(((12, 7), (12, 12), (15.5, 14)),)),
    "info": _Glyph(circles=((12, 12, 9),), lines=(((12, 11), (12, 17)),), dots=((12, 7.5),)),
    "panel": _Glyph(rects=((3, 4, 18, 16),), lines=(((15, 4), (15, 20)),)),
    "refresh": _Glyph(lines=(((19, 8), (19, 3.5)), ((19, 8), (14.5, 8)))),
    "globe": _Glyph(circles=((12, 12, 9),), lines=(((3, 12), (21, 12)),)),
    "link": _Glyph(lines=(((9, 15), (15, 9)),)),
    "shield": _Glyph(closed=(((12, 3), (19.5, 6), (19.5, 11.5), (12, 21), (4.5, 11.5), (4.5, 6)),),
                     lines=(((8.5, 12), (11, 14.5), (15.5, 9.5)),)),
    "speed": _Glyph(lines=(((12, 13), (16, 8.5)), ((4, 17), (3.5, 15)), ((20, 17), (20.5, 15))),
                    dots=((12, 13),)),
}


def _path(g: _Glyph) -> tuple[QPainterPath, QPainterPath]:
    stroke = QPainterPath()
    fill = QPainterPath()
    for pts in g.lines:
        stroke.moveTo(*pts[0])
        for x, y in pts[1:]:
            stroke.lineTo(x, y)
    for pts in g.closed:
        stroke.moveTo(*pts[0])
        for x, y in pts[1:]:
            stroke.lineTo(x, y)
        stroke.closeSubpath()
    for cx, cy, r in g.circles:
        stroke.addEllipse(QPointF(cx, cy), r, r)
    for x, y, w, h in g.rects:
        stroke.addRoundedRect(QRectF(x, y, w, h), 2.5, 2.5)
    for x, y in g.dots:
        fill.addEllipse(QPointF(x, y), 1.7, 1.7)
    for pts in g.filled:
        fill.addPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))
    return stroke, fill


def _draw_extra(p: QPainter, name: str) -> None:
    """Arcs that cannot be expressed as polylines (refresh, globe, link, speed)."""
    if name == "refresh":
        p.drawArc(QRectF(5, 5, 14, 14), 40 * 16, 290 * 16)
    elif name == "globe":
        p.drawEllipse(QRectF(8, 3, 8, 18))
    elif name == "link":
        p.drawRoundedRect(QRectF(2.5, 11, 10, 7), 3.5, 3.5)
        p.drawRoundedRect(QRectF(11.5, 6, 10, 7), 3.5, 3.5)
    elif name == "speed":
        p.drawArc(QRectF(3, 4, 18, 18), 200 * 16, -220 * 16)


def glyph_pixmap(name: str, color: QColor | str, size: int, dpr: float = 1.0) -> QPixmap:
    """Glyph `name` (key of `GLYPHS`) in the given color, a square of `size` logical pixels."""
    g = GLYPHS[name]
    px = QPixmap(round(size * dpr), round(size * dpr))
    px.setDevicePixelRatio(dpr)
    px.fill(Qt.GlobalColor.transparent)
    c = QColor(color)
    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(size / 24.0, size / 24.0)
    pen = QPen(c, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    stroke, fill = _path(g)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(stroke)
    _draw_extra(p, name)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(c)
    p.drawPath(fill)
    p.end()
    return px


def glyph(name: str, color: QColor | str, size: int = 20, checked_color: QColor | str | None = None) -> QIcon:
    """Crisp QIcon on High-DPI screens (1x, 1.5x, 2x); `checked_color` for the selected state."""
    icon = QIcon()
    for dpr in (1.0, 1.5, 2.0):
        icon.addPixmap(glyph_pixmap(name, color, size, dpr), QIcon.Mode.Normal, QIcon.State.Off)
        if checked_color is not None:
            icon.addPixmap(glyph_pixmap(name, checked_color, size, dpr), QIcon.Mode.Normal, QIcon.State.On)
    return icon
