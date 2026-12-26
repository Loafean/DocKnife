"""The app icon: a line on a sheet of paper, painted over with wet black lacquer.

Small sizes have their own drawing on whole pixels, because a scaled-down
version turns to mush in a title bar or taskbar. After changing anything here,
run ``python packaging/make_icon.py`` to update the icon of the Windows program.
"""

from __future__ import annotations

from PySide6.QtGui import QIcon, QPixmap

from .icons import render_svg

# Every size Windows asks for at 100% to 250% scaling, and a large one.
SIZES = (16, 20, 24, 30, 32, 36, 40, 48, 60, 64, 72, 80, 96, 128, 256)

_PAPER, _PAPER_LOW, _FOLD, _TEXT = "#2FD0BE", "#119C90", "#0A6F68", "#CFF7F1"

_LARGE = f"""
<path d="M46 6H166L232 72V228a22 22 0 0 1-22 22H46a22 22 0 0 1-22-22V28A22 22 0 0 1 46 6Z" fill="url(#paper)"/>
<path d="M166 6L232 72H184a18 18 0 0 1-18-18Z" fill="{_FOLD}"/>
<path d="M62 54h68M62 212h36" stroke="{_TEXT}" stroke-width="18" stroke-linecap="round"/>
<path d="M56 88H200a18 18 0 0 1 18 18V134a18 18 0 0 1-16 18c-4 1-6 5-6 10V204a17 17 0 0 1-34 0V172c0-17-22-17-22 0v6
a16 16 0 0 1-32 0V164c0-8-4-12-12-12H56a18 18 0 0 1-18-18V106A18 18 0 0 1 56 88Z" fill="url(#lacquer)"/>
<path d="M60 107h84M168 107h6" stroke="#fff" stroke-width="10" stroke-linecap="round"/>
<path d="M173 180v22" stroke="#fff" stroke-opacity=".55" stroke-width="6" stroke-linecap="round"/>
"""

# Pixel size: sheet, folded corner, lines of text, lacquer, shine.
_SMALL = {
    16: (
        "M3 0H10L15 5V14a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V2A2 2 0 0 1 3 0Z",
        "M10 0L15 5H11a1 1 0 0 1-1-1Z",
        "M4 3h4v1H4Z",
        "M3 6H13a1 1 0 0 1 1 1V9a1 1 0 0 1-1 1V13a1 1 0 0 1-2 0V10H9V11a1 1 0 0 1-2 0V10H3a1 1 0 0 1-1-1V7"
        "A1 1 0 0 1 3 6Z",
        "M3 7h6v1H3Z",
    ),
    20: (
        "M4 0H12L18 6V18a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V2A2 2 0 0 1 4 0Z",
        "M12 0L18 6H13a1 1 0 0 1-1-1Z",
        "M5 4h5v1H5ZM5 16h3v1H5Z",
        "M5 7H15a2 2 0 0 1 2 2V10a2 2 0 0 1-1 2V16a1 1 0 0 1-2 0V12H12V14a1 1 0 0 1-2 0V12H5a2 2 0 0 1-2-2V9"
        "A2 2 0 0 1 5 7Z",
        "M5 8h7v1H5ZM13 8h1v1h-1Z",
    ),
    24: (
        "M4 0H15L22 7V22a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V2A2 2 0 0 1 4 0Z",
        "M15 0L22 7H16a1 1 0 0 1-1-1Z",
        "M6 4h6v2H6ZM6 19h3v2H6Z",
        "M5 8H19a2 2 0 0 1 2 2V12a2 2 0 0 1-2 2V19a1.5 1.5 0 0 1-3 0V14H14V16a1.5 1.5 0 0 1-3 0V14H5a2 2 0 0 1-2-2V10"
        "A2 2 0 0 1 5 8Z",
        "M5 9h9v1H5ZM16 9h1v1h-1Z",
    ),
    30: (
        "M5 0H19L28 9V27a3 3 0 0 1-3 3H5a3 3 0 0 1-3-3V3A3 3 0 0 1 5 0Z",
        "M19 0L28 9H21a2 2 0 0 1-2-2Z",
        "M7 5h8v2H7ZM7 24h4v2H7Z",
        "M6 10H24a2 2 0 0 1 2 2V16a2 2 0 0 1-2 2V24a2 2 0 0 1-4 0V20a1 1 0 0 0-3 0V21a2 2 0 0 1-4 0V19a1 1 0 0 0-1-1H6"
        "a2 2 0 0 1-2-2V12A2 2 0 0 1 6 10Z",
        "M6 12h11v1H6ZM19 12h1v1h-1Z",
    ),
    32: (
        "M6 0H20L29 9V29a3 3 0 0 1-3 3H6a3 3 0 0 1-3-3V3A3 3 0 0 1 6 0Z",
        "M20 0L29 9H22a2 2 0 0 1-2-2Z",
        "M8 6h8v2H8ZM8 26h4v2H8Z",
        "M7 11H25a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2V25a2 2 0 0 1-4 0V21a1 1 0 0 0-3 0V22a2 2 0 0 1-4 0V20a1 1 0 0 0-1-1H7"
        "a2 2 0 0 1-2-2V13A2 2 0 0 1 7 11Z",
        "M7 13h11v1H7ZM20 13h1v1h-1Z",
    ),
}


def drawing(size: int) -> str:
    """The SVG that looks best at this many pixels."""
    if size > 32:
        return _document(256, _LARGE)
    grid = min(n for n in _SMALL if n >= size)
    sheet, fold, text, lacquer, shine = _SMALL[grid]
    return _document(
        grid,
        f'<path d="{sheet}" fill="url(#paper)"/><path d="{fold}" fill="{_FOLD}"/><path d="{text}" fill="{_TEXT}"/>'
        f'<path d="{lacquer}" fill="url(#lacquer)"/><path d="{shine}" fill="#fff" fill-opacity=".92"/>',
    )


def _document(grid: int, body: str) -> str:
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {grid} {grid}"><defs>
<linearGradient id="paper" gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="0" y2="{grid}">
<stop offset="0" stop-color="{_PAPER}"/><stop offset="1" stop-color="{_PAPER_LOW}"/></linearGradient>
<linearGradient id="lacquer" gradientUnits="userSpaceOnUse" x1="0" y1="{0.34 * grid}" x2="0" y2="{0.86 * grid}">
<stop offset="0" stop-color="#2C2D38"/><stop offset=".45" stop-color="#121218"/><stop offset="1" stop-color="#08080C"/>
</linearGradient></defs>{body}</svg>"""


def picture(size: int) -> QPixmap:
    return render_svg(drawing(size), size)


def app_icon() -> QIcon:
    result = QIcon()
    for size in SIZES:
        result.addPixmap(picture(size))
    return result
