from pathlib import Path
from unittest.mock import Mock

import pypdfium2 as pdfium
import pytest
from PIL import Image

from app.config import Settings
from app.errors import ProcessingError
from app.extraction import ExtractHandler
from app.extractors.pdf import extract_pdf
from app.services.file_import import infer_source_type

TEXT_PDF = Path(__file__).parent / "fixtures" / "greenhouse.pdf"


@pytest.mark.parametrize("name", ["photo.JPG", "photo.jpeg", "photo.png"])
def test_image_ocr(name, tmp_path, monkeypatch):
    path = tmp_path / name
    Image.new("RGB", (80, 40), "white").save(path)
    ocr = Mock(return_value=" Привет, world!\n")
    monkeypatch.setattr("pytesseract.image_to_string", ocr)
    result = ExtractHandler("", Settings()).extract(path, infer_source_type(name))
    assert result.text == "Привет, world!"
    assert ocr.call_args.kwargs["lang"] == "rus+eng"


def test_mixed_pdf_only_blank_pages_use_ocr(tmp_path, monkeypatch):
    path = tmp_path / "mixed.pdf"
    with pdfium.PdfDocument(TEXT_PDF) as pdf:
        pdf.new_page(200, 100)
        pdf.save(path)
    ocr = Mock(return_value="Скан\n")
    monkeypatch.setattr("pytesseract.image_to_string", ocr)
    assert extract_pdf(path, Settings()) == "Greenhouse\n\nСкан"
    assert ocr.call_count == 1
    assert ocr.call_args.args[0].size == (600, 300)
    with pytest.raises(ProcessingError) as exc:
        extract_pdf(path, Settings(text_max_chars=15))
    assert exc.value.code == "text_too_large"


@pytest.mark.parametrize(
    "kind,limits,code",
    [
        ("image", {}, "empty_text"),
        ("image", {"image_max_pixels": 100}, "image_too_large"),
        ("image", {"image_max_bytes": 10}, "file_too_large"),
        ("pdf", {}, "empty_text"),
        ("pdf", {"image_max_pixels": 100}, "image_too_large"),
        ("pdf", {"pdf_max_bytes": 10}, "file_too_large"),
    ],
)
def test_empty_and_oversized_scans(kind, limits, code, tmp_path, monkeypatch):
    path = tmp_path / "original"
    Image.new("RGB", (80, 40), "white").save(path, "PDF" if kind == "pdf" else "PNG")
    ocr = Mock(return_value="  \n")
    monkeypatch.setattr("pytesseract.image_to_string", ocr)
    with pytest.raises(ProcessingError) as exc:
        ExtractHandler("", Settings(**limits)).extract(path, kind)
    assert exc.value.code == code
    assert ocr.called == (code == "empty_text")
