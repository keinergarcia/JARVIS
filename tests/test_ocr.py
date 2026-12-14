from __future__ import annotations

from pathlib import Path

import cv2

from jarvis.perception.ocr import ocr_image

FIXTURE = Path(__file__).parent / "fixtures" / "vlm-test.png"


def test_windows_ocr_reads_fixture():
    if not FIXTURE.exists():
        import pytest

        pytest.skip("fixture OCR no disponible")
    image = cv2.cvtColor(cv2.imread(str(FIXTURE)), cv2.COLOR_BGR2RGB)
    result = ocr_image(image, preferred_languages=["es-ES", "en-US"], max_width=1600)
    if not result.available:
        import pytest

        pytest.skip(f"Windows OCR no disponible: {result.error}")
    assert "4729-GAMMA" in result.text
    assert "JARVIS" in result.text
    assert result.language in {"es-ES", "es-MX", "en-US"}
