"""Reads JPJ's login CAPTCHA ("Kod Sekuriti") image."""

import io

import ddddocr
from PIL import Image

_ocr = None


def solve(image: bytes) -> str:
    global _ocr
    if _ocr is None:
        _ocr = ddddocr.DdddOcr(show_ad=False, beta=True)
    # The real code is black; the grey background, orange ghosts and blue line only confuse OCR.
    gray = Image.open(io.BytesIO(image)).convert("L").point(lambda p: 0 if p < 60 else 255)
    buf = io.BytesIO()
    gray.save(buf, "PNG")
    return _ocr.classification(buf.getvalue()).upper().strip()
