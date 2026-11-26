"""Text extraction: PDF (PyMuPDF, OCR fallback), images (Tesseract), CSV/XLSX (pandas)."""
def _ocr(img):
    try:
        import pytesseract
        return pytesseract.image_to_string(img)
    except Exception:
        return ""

def extract(path, ext):
    """Returns (text, pages)."""
    try:
        if ext == "pdf":
            import fitz
            doc = fitz.open(path)
            text = "\n".join(p.get_text() for p in doc)
            if len(text.strip()) < 30:  # scanned PDF -> OCR
                from PIL import Image
                import io
                text = ""
                for p in doc:
                    text += _ocr(Image.open(io.BytesIO(p.get_pixmap(dpi=200).tobytes("png")))) + "\n"
            return text.strip(), len(doc)
        if ext in ("jpg", "jpeg", "png"):
            from PIL import Image
            return _ocr(Image.open(path)).strip(), 1
        import pandas as pd
        df = pd.read_csv(path) if ext == "csv" else pd.read_excel(path)
        return df.to_string(index=False), 1
    except Exception:
        return "", 0
