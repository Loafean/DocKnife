"""Write docknife.ico from the drawing in docknife/ui/app_icon.py."""

import io
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image  # noqa: E402
from PySide6.QtCore import QBuffer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from docknife.ui.app_icon import SIZES, picture  # noqa: E402


def frames() -> list[Image.Image]:
    out = []
    for size in SIZES:
        buffer = QBuffer()
        buffer.open(QBuffer.OpenModeFlag.WriteOnly)
        picture(size).save(buffer, "PNG")
        out.append(Image.open(io.BytesIO(bytes(buffer.data()))).convert("RGBA"))
    return out


if __name__ == "__main__":
    app = QApplication.instance() or QApplication([])
    *rest, largest = frames()
    target = Path(__file__).with_name("docknife.ico")
    largest.save(target, sizes=[(s, s) for s in SIZES], append_images=rest)
    print(f"{target}: {', '.join(map(str, SIZES))} pixels")
