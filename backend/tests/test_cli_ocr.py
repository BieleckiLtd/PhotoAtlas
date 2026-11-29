from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from photoatlas import RESOURCES_DIR
from photoatlas.__main__ import main

BACKEND = Path(__file__).resolve().parents[1]


def test_cli_status_and_scan(cfg, capsys):
    """The supervisor launches `python -m photoatlas --config X ocr-worker`; check that arg order parses."""
    assert main(["--config", str(cfg.config_path), "scan"]) == 0
    assert main(["--config", str(cfg.config_path), "status"]) == 0
    out = capsys.readouterr().out
    assert "home:alice" in out and "shared" in out


def test_ocr_worker_command_line_is_valid(cfg):
    r = subprocess.run(
        [sys.executable, "-m", "photoatlas", "--config", str(cfg.config_path), "ocr-worker", "--help"],
        cwd=BACKEND, capture_output=True, text=True,
    )
    assert r.returncode == 0, r.stderr


@pytest.mark.ocr
@pytest.mark.skipif(not list((RESOURCES_DIR / "models").glob("*.onnx")), reason="OCR models not downloaded")
def test_real_ocr_reads_polish_sign(tmp_path):
    from photoatlas.ocr import OcrEngine
    from photoatlas.textnorm import build_match_query, fold

    font = None
    for cand in ("C:/Windows/Fonts/arialbd.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"):
        if Path(cand).exists():
            font = ImageFont.truetype(cand, 72)
    if font is None:
        pytest.skip("no TrueType font available")
    im = Image.new("RGB", (1200, 300), "white")
    ImageDraw.Draw(im).text((40, 100), "Apteka Wrocław Główny", fill="black", font=font)
    lines = OcrEngine(RESOURCES_DIR / "models").recognize_image(im)
    text = fold(" ".join(t for t, _ in lines))
    assert "apteka" in text
    assert "wroclaw" in text or "wroctaw" in text  # ł is often read as t; search handles both
    assert "wroctaw" in build_match_query("wroclaw")
