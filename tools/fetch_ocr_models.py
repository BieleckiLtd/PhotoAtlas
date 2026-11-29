"""Download the OCR models (PP-OCR detection + Latin recognition, ONNX) into resources/models.

    python tools/fetch_ocr_models.py

The NAS has no need to reach the internet at runtime: the .spk ships these files.
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from photoatlas.ocr import OcrEngine  # noqa: E402


def main() -> None:
    model_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "resources" / "models"
    engine = OcrEngine(model_dir)
    im = Image.new("RGB", (480, 120), "white")
    ImageDraw.Draw(im).text((20, 40), "PhotoAtlas OCR test", fill="black", font_size=36)
    print("self-test:", engine.recognize_image(im))
    for p in sorted(model_dir.glob("*.onnx")):
        print(f"{p.name:45s} {p.stat().st_size / 1e6:6.1f} MB")


if __name__ == "__main__":
    main()
