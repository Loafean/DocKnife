"""Write the Android launcher icon from the desktop icon's drawing (docknife/ui/app_icon.py).

Run after changing the icon: python android/make_launcher_icon.py
tests/test_app.py fails while the two differ.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from docknife.ui import app_icon  # noqa: E402

RES = HERE / "app" / "src" / "main" / "res"
BACKGROUND = "#F2FBFA"
HEADER = "<!-- Made by android/make_launcher_icon.py from docknife/ui/app_icon.py. Don't edit by hand. -->\n"


def _gradient(name: str, grid: int) -> str:
    if name == "paper":
        stops = [(0, app_icon._PAPER), (1, app_icon._PAPER_LOW)]
        y0, y1 = 0, grid
    else:
        stops = [(0, "#2C2D38"), (0.45, "#121218"), (1, "#08080C")]
        y0, y1 = 0.34 * grid, 0.86 * grid
    items = "".join(f'\n                <item android:offset="{o}" android:color="{c}"/>' for o, c in stops)
    return (
        '\n        <aapt:attr name="android:fillColor">'
        f'\n            <gradient android:type="linear" android:startX="0" android:startY="{y0:g}"'
        f' android:endX="0" android:endY="{y1:g}">{items}\n            </gradient>\n        </aapt:attr>'
    )


def paths(grid: int = 256) -> str:
    """The large drawing as vector-drawable paths."""
    out = []
    for element in re.findall(r"<path\s+([^>]*?)/>", app_icon._LARGE, re.S):
        attrs = dict(re.findall(r'([\w-]+)="([^"]*)"', element))
        d = " ".join(attrs["d"].split())
        fill = attrs.get("fill")
        parts = [f'android:pathData="{d}"']
        inner = ""
        if fill and fill.startswith("url(#"):
            inner = _gradient(fill[5:-1], grid)
        elif fill:
            parts.append(f'android:fillColor="{fill}"')
        if "stroke" in attrs:
            parts += [
                f'android:strokeColor="{attrs["stroke"]}"',
                f'android:strokeWidth="{attrs.get("stroke-width", "1")}"',
                f'android:strokeLineCap="{attrs.get("stroke-linecap", "butt")}"',
            ]
            if "stroke-opacity" in attrs:
                parts.append(f'android:strokeAlpha="{float(attrs["stroke-opacity"]):g}"')
        attributes = "\n        ".join(parts)
        out.append(f"    <path\n        {attributes}>{inner}\n    </path>" if inner else f"    <path\n        {attributes}/>")
    return "\n".join(out)


def vector(size_dp: int, viewport: float, group: str) -> str:
    return (
        f'<?xml version="1.0" encoding="utf-8"?>\n{HEADER}'
        '<vector xmlns:android="http://schemas.android.com/apk/res/android"\n'
        '    xmlns:aapt="http://schemas.android.com/aapt"\n'
        f'    android:width="{size_dp}dp" android:height="{size_dp}dp"\n'
        f'    android:viewportWidth="{viewport:g}" android:viewportHeight="{viewport:g}">\n'
        f"{group}\n</vector>\n"
    )


def files() -> dict[Path, str]:
    # Adaptive icons are 108 dp with a 66 dp safe circle; the sheet (256 units) gets 60 dp of it.
    scale = 60 / 256
    shift = (108 - 60) / 2
    foreground = f'<group android:translateX="{shift:g}" android:translateY="{shift:g}" android:scaleX="{scale:g}" android:scaleY="{scale:g}">\n{paths()}\n</group>'
    legacy_background = f'    <path android:pathData="M24 0H232a24 24 0 0 1 24 24V232a24 24 0 0 1-24 24H24a24 24 0 0 1-24-24V24A24 24 0 0 1 24 0Z" android:fillColor="{BACKGROUND}"/>'
    legacy = f'{legacy_background}\n<group android:translateX="24" android:translateY="24" android:scaleX="0.8125" android:scaleY="0.8125">\n{paths()}\n</group>'
    return {
        RES / "drawable" / "ic_launcher_foreground.xml": vector(108, 108, foreground),
        RES / "mipmap" / "ic_launcher.xml": vector(48, 256, legacy),
        RES / "mipmap-anydpi-v26" / "ic_launcher.xml": (
            f'<?xml version="1.0" encoding="utf-8"?>\n{HEADER}'
            '<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">\n'
            '    <background android:drawable="@color/ic_launcher_background"/>\n'
            '    <foreground android:drawable="@drawable/ic_launcher_foreground"/>\n'
            '    <monochrome android:drawable="@drawable/ic_launcher_foreground"/>\n'
            "</adaptive-icon>\n"
        ),
        RES / "values" / "ic_launcher_background.xml": (
            f'<?xml version="1.0" encoding="utf-8"?>\n{HEADER}'
            f'<resources>\n    <color name="ic_launcher_background">{BACKGROUND}</color>\n</resources>\n'
        ),
    }


if __name__ == "__main__":
    for path, text in files().items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        print(path.relative_to(HERE))
