"""Extract text from PDFs, images and spreadsheets, using OCR for scanned pages."""

import shutil
import subprocess
import zipfile
from xml.etree import ElementTree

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


def _docx_text(path):
    namespace = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    try:
        with zipfile.ZipFile(path) as document:
            root = ElementTree.fromstring(document.read("word/document.xml"))
    except (KeyError, zipfile.BadZipFile, ElementTree.ParseError) as error:
        raise ValueError("This DOCX file is invalid or unreadable.") from error
    body = root.find(f"{namespace}body")
    if body is None:
        return ""
    blocks = []
    for element in body:
        if element.tag == f"{namespace}p":
            text = "".join(node.text or "" for node in element.iter(f"{namespace}t"))
            if text.strip():
                blocks.append(text.strip())
        elif element.tag == f"{namespace}tbl":
            for row in element.findall(f"{namespace}tr"):
                cells = [
                    "".join(node.text or "" for node in cell.iter(f"{namespace}t")).strip()
                    for cell in row.findall(f"{namespace}tc")
                ]
                if any(cells):
                    blocks.append(" | ".join(cells))
    return "\n".join(blocks)


def _legacy_doc_text(path):
    converter = config.ANTIWORD_CMD or shutil.which("antiword")
    if not converter:
        raise ValueError(
            "Legacy .doc files need Antiword installed and available on PATH; "
            "save as DOCX or PDF if it is unavailable."
        )
    try:
        result = subprocess.run(
            [converter, path],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError("Could not read the legacy .doc file with Antiword.") from error
    return result.stdout.strip()


def extract_pages(path, ext):
    """Return one extracted text string per source page or worksheet."""
    ext = ext.lower()
    if ext == "pdf":
        import pymupdf
        from PIL import Image
        import io

        with pymupdf.open(path) as document:
            page_texts = [page.get_text(sort=True).strip() for page in document]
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

    if ext == "docx":
        return [_docx_text(path)]
    if ext == "doc":
        return [_legacy_doc_text(path)]

    import pandas as pd

    if ext == "csv":
        frame = pd.read_csv(path)
    else:
        try:
            frame = pd.read_excel(path, engine="xlrd" if ext == "xls" else None)
        except ImportError as error:
            raise ValueError("Reading .xls spreadsheets requires the xlrd package.") from error
    return [frame.to_string(index=False)]


def extract_pdf_tables(path):
    """Extract row/cell data from PDF tables, preserving tables across pages."""
    import pymupdf

    tables = []
    with pymupdf.open(path) as document:
        for page in document:
            for table in page.find_tables().tables:
                rows = table.extract()
                if rows:
                    tables.append(rows)
    return tables


def extract(path, ext):
    """Compatibility wrapper returning (combined text, number of pages)."""
    page_texts = extract_pages(path, ext)
    return "\n".join(page_texts).strip(), len(page_texts)
