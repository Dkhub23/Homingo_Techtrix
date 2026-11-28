"""Extract text from PDFs, images and spreadsheets, using OCR for scanned pages."""

import config


class OCRUnavailableError(RuntimeError):
    def __init__(self, message, page_count=1):
        super().__init__(message)
        self.page_count = page_count


def _ocr(image):
    try:
        import pytesseract
    except ImportError as error:
        raise OCRUnavailableError("Install pytesseract and the Tesseract OCR application.") from error
    if config.TESSERACT_CMD:
        pytesseract.pytesseract.tesseract_cmd = config.TESSERACT_CMD
    try:
        return pytesseract.image_to_string(image)
    except pytesseract.pytesseract.TesseractNotFoundError as error:
        raise OCRUnavailableError(
            "Tesseract OCR is not installed or is not available on PATH."
        ) from error


def extract_pages(path, ext):
    """Return one extracted text string per source page or worksheet."""
    ext = ext.lower()
    if ext == "pdf":
        import fitz
        from PIL import Image
        import io

        with fitz.open(path) as document:
            page_texts = [page.get_text().strip() for page in document]
            sparse_pages = [
                index for index, text in enumerate(page_texts) if len(text) < 30
            ]
            for index in sparse_pages:
                page = document[index]
                image = Image.open(io.BytesIO(page.get_pixmap(dpi=200).tobytes("png")))
                try:
                    page_texts[index] = _ocr(image).strip()
                except OCRUnavailableError as error:
                    raise OCRUnavailableError(str(error), len(document)) from error
            return page_texts

    if ext in ("jpg", "jpeg", "png"):
        from PIL import Image

        return [_ocr(Image.open(path)).strip()]

    import pandas as pd

    frame = pd.read_csv(path) if ext == "csv" else pd.read_excel(path)
    return [frame.to_string(index=False)]


def extract(path, ext):
    """Compatibility wrapper returning (combined text, number of pages)."""
    page_texts = extract_pages(path, ext)
    return "\n".join(page_texts).strip(), len(page_texts)
