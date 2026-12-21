"""Read the text layer first, rendering only pages that need OCR."""

import unicodedata
from contextlib import closing
from math import ceil
from pathlib import Path

from app.errors import ProcessingError
from app.extractors.media import image_error, recognize_image
from app.extractors.text import text_error, validate_text

PDF_ERRORS = {"invalid_pdf": "Не удалось прочитать PDF. Проверьте файл и защиту паролем."}


def clean_layer(text):
    return "".join(char for char in text if char in "\n\r\t" or unicodedata.category(char) != "Cc")


def page_text(page, settings):
    with closing(page.get_textpage()) as layer:
        text = clean_layer(layer.get_text_bounded()).strip()
    if text:
        return text

    scale = 3  # 216 dpi
    width, height = (ceil(n * scale) for n in page.get_size())
    if width * height > settings.image_max_pixels:
        raise image_error("image_too_large")
    with closing(page.render(scale=scale, grayscale=True)) as bitmap:
        return recognize_image(bitmap.to_pil(), settings).strip()


def extract_pdf(path: Path, settings) -> str:
    import pypdfium2 as pdfium

    if path.stat().st_size > settings.pdf_max_bytes:
        raise text_error("file_too_large")
    pages = []
    length = 0
    try:
        with pdfium.PdfDocument(path) as document:
            for page in document:
                with closing(page):
                    text = page_text(page, settings)
                if text:
                    length += len(text) + (2 if pages else 0)
                    if length > settings.text_max_chars:
                        raise text_error("text_too_large")
                    pages.append(text)
    except (pdfium.PdfiumError, ValueError, OverflowError) as exc:
        raise ProcessingError("invalid_pdf", PDF_ERRORS["invalid_pdf"]) from exc
    return validate_text("\n\n".join(pages), settings.text_max_chars)
