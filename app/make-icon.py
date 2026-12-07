#!/usr/bin/env python3
"""Build the desktop app icons (Linux PNG + Windows ICO) from the SkillSwitch artwork."""
from pathlib import Path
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
    (ROOT / "renderer" / "assets").mkdir(exist_ok=True)
    image.resize((512, 512), Image.LANCZOS).save(ROOT / "renderer" / "assets" / "icon.png")
    print("icons written: build/icon.png, build/icon.ico, renderer/assets/icon.png")

if __name__ == "__main__":
    main()
