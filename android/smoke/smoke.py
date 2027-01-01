"""Drive the installed debug app on a connected emulator, like a person would, and keep screenshots.

Used by .github/workflows/android-app.yml. Needs adb on PATH and one device.
Exits non-zero when the app crashes or a step doesn't show what it should.
"""

from __future__ import annotations

import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

APP = "app.breadknife"
OUT = Path(sys.argv[2] if len(sys.argv) > 2 else "smoke-out")


def adb(*args: str, check: bool = True) -> str:
    result = subprocess.run(["adb", *args], capture_output=True, text=True, check=False, timeout=120)
    if check and result.returncode != 0:
        raise RuntimeError(f"adb {' '.join(args)}: {result.stderr.strip()}")
    return result.stdout


def shot(name: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    data = subprocess.run(["adb", "exec-out", "screencap", "-p"], capture_output=True, check=True, timeout=60).stdout
    (OUT / f"{name}.png").write_bytes(data)
    print(f"screenshot {name}")


def alive() -> bool:
    return bool(adb("shell", "pidof", APP, check=False).strip())


def screen() -> list[tuple[str, tuple[int, int]]]:
    """Visible texts and content descriptions with the centre of their bounds."""
    adb("shell", "uiautomator", "dump", "/sdcard/ui.xml", check=False)
    xml = adb("shell", "cat", "/sdcard/ui.xml", check=False)
    found = []
    try:
        root = ET.fromstring(xml[xml.find("<?xml") :] if "<?xml" in xml else xml)
    except ET.ParseError:
        return found
    for node in root.iter("node"):
        label = node.get("text") or node.get("content-desc") or ""
        numbers = [int(n) for n in re.findall(r"\d+", node.get("bounds", ""))]
        if label and len(numbers) == 4:
            found.append((label, ((numbers[0] + numbers[2]) // 2, (numbers[1] + numbers[3]) // 2)))
    return found


def wait_for(pattern: str, seconds: float = 90) -> tuple[int, int]:
    end = time.time() + seconds
    while time.time() < end:
        if not alive():
            raise RuntimeError(f"the app stopped while waiting for {pattern!r}")
        labels = screen()
        for label, centre in labels:
            if re.search(pattern, label):
                return centre
        # A slow emulator sometimes shows "<other app> isn't responding" on top of ours.
        if any(label.endswith("isn't responding") for label, _ in labels):
            for label, (x, y) in labels:
                if label == "Wait":
                    adb("shell", "input", "tap", str(x), str(y))
        time.sleep(1.5)
    shot("timeout")
    raise RuntimeError(f"{pattern!r} never appeared; on screen: {[label for label, _ in screen()]}")


def tap(pattern: str) -> None:
    x, y = wait_for(pattern)
    adb("shell", "input", "tap", str(x), str(y))


def tick(label: str) -> None:
    """Tap the tick box on the same line as a text."""
    _, wanted = wait_for(label)
    xml = adb("shell", "cat", "/sdcard/ui.xml")
    boxes = []
    for node in ET.fromstring(xml[xml.find("<?xml") :]).iter("node"):
        if node.get("checkable") == "true":
            x0, y0, x1, y1 = (int(n) for n in re.findall(r"\d+", node.get("bounds", "")))
            boxes.append((abs((y0 + y1) // 2 - wanted), (x0 + x1) // 2, (y0 + y1) // 2))
    _, x, y = min(boxes)
    adb("shell", "input", "tap", str(x), str(y))


def main() -> None:
    pdf = sys.argv[1]
    adb("logcat", "-c")
    adb("shell", "am", "start", "-W", "-n", f"{APP}/.MainActivity")
    wait_for(r"^Open files$", 180)  # the engine has started
    shot("1-welcome")

    # Open a PDF as if another app shared it.
    adb("push", pdf, "/data/local/tmp/letter.pdf")
    adb("shell", "run-as", APP, "cp", "/data/local/tmp/letter.pdf", "files/letter.pdf")
    uri = f"file:///data/user/0/{APP}/files/letter.pdf"
    adb("shell", "am", "start", "-W", "-a", "android.intent.action.VIEW", "-d", uri, "-t", "application/pdf",
        "-n", f"{APP}/.MainActivity")  # fmt: skip
    wait_for(r"^2 pages$")
    time.sleep(3)  # thumbnails
    shot("2-pages")

    tap(r"^Redact$")
    tap(r"^Text to remove$")
    adb("shell", "input", "text", "SECRET")
    adb("shell", "input", "keyevent", "66")  # Enter adds the rule
    wait_for(r"^Found 1$")
    shot("3-rules")

    adb("shell", "input", "keyevent", "4")  # Back closes the keyboard
    time.sleep(1)

    # Put the rule in a new group and switch that off and on.
    tap(r"^New group$")
    tap(r"^Name of the group$")
    adb("shell", "input", "text", "Family")
    time.sleep(1)
    tap(r"^SECRET$")
    time.sleep(1)
    shot("3b-new-group")
    tap(r"^Save$")
    wait_for(r"^Add to: Family$")
    time.sleep(1)  # the keyboard goes away
    x, y = wait_for(r"^IBAN$")
    adb("shell", "input", "swipe", str(x), str(y), str(x), "0", "400")  # the list is below the small screen's edge
    wait_for(r"^1 text · Found 1$")
    shot("3c-group")
    tick(r"^Family$")
    wait_for(r"^Off with its group$")
    shot("3d-group-off")
    tick(r"^Family$")
    wait_for(r"^1 text · Found 1$")

    tap(r"^\d+ pages?$")  # the Pages tab, back to the grid
    time.sleep(2)
    shot("4-pages-marked")
    tap(r"^Page 1")
    wait_for(r"^Page 1 of 2$")
    time.sleep(3)
    shot("5-viewer")

    # Draw a box over the lower half of the page, then choose it by tapping.
    tap(r"^Draw boxes$")
    x, y = wait_for(r"^Page$")  # the page picture
    adb("shell", "input", "swipe", str(x - 80), str(y + 40), str(x + 80), str(y + 120), "600")
    time.sleep(2)
    tap(r"^Draw boxes$")  # back to zoom and swipe
    adb("shell", "input", "tap", str(x), str(y + 80))
    wait_for(r"^Remove box$")
    shot("6-box")
    if not alive():
        raise RuntimeError("the app stopped")
    print("smoke test passed")


if __name__ == "__main__":
    try:
        main()
    finally:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "logcat.txt").write_text(adb("logcat", "-d", check=False), encoding="utf-8")
