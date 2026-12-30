"""Reads JPJ's login CAPTCHA ("Kod Sekuriti") image."""

import ddddocr

_ocr = None


def solve(image: bytes) -> str:
    global _ocr
    if _ocr is None:
        _ocr = ddddocr.DdddOcr(show_ad=False)
    return _ocr.classification(image).upper().strip()
