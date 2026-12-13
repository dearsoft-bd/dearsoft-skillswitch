#!/usr/bin/env python3
"""Build the desktop app icons (Linux PNG + Windows ICO) from the SkillSwitch artwork."""
from pathlib import Path
import platform
import subprocess
from PIL import Image

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "build" / "icon-source.png"
SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]

def main():
    image = Image.open(SOURCE).convert("RGBA")
    if min(image.size) < 512:
        raise SystemExit(f"source too small: {image.size}")
    (ROOT / "build").mkdir(exist_ok=True)
    image.resize((512, 512), Image.LANCZOS).save(ROOT / "build" / "icon.png")
    image.save(ROOT / "build" / "icon.ico", format="ICO", sizes=SIZES)
    if platform.system() == "Darwin":
        iconset = ROOT / "build" / "icon.iconset"
        iconset.mkdir(exist_ok=True)
        base = image.resize((1024, 1024), Image.LANCZOS)
        for size, suffix in [(16, "16x16"), (32, "16x16@2x"), (32, "32x32"),
                             (64, "32x32@2x"), (128, "128x128"), (256, "128x128@2x"),
                             (256, "256x256"), (512, "256x256@2x"), (512, "512x512"),
                             (1024, "512x512@2x")]:
            base.resize((size, size), Image.LANCZOS).save(iconset / f"icon_{suffix}.png")
        subprocess.run(["iconutil", "-c", "icns", "-o", str(ROOT / "build" / "icon.icns"), str(iconset)], check=True)
        print("macOS icon written: build/icon.icns")
    (ROOT / "renderer" / "assets").mkdir(exist_ok=True)
    image.resize((512, 512), Image.LANCZOS).save(ROOT / "renderer" / "assets" / "icon.png")
    print("icons written: build/icon.png, build/icon.ico, renderer/assets/icon.png")

if __name__ == "__main__":
    main()
