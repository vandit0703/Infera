from pathlib import Path

from app.services.ocr_service import extract_image_text


def extract_sections(path, extension):
    """Return ordered text sections carrying page or sheet provenance."""
    path = Path(path)
    extension = extension.lower().lstrip(".")
    if extension == "pdf":
        import fitz

        with fitz.open(path) as pdf:
            return [(page.get_text("text"), page.number + 1, None) for page in pdf]
    if extension == "docx":
        from docx import Document as WordDocument

        document = WordDocument(path)
        paragraphs = [paragraph.text.strip() for paragraph in document.paragraphs if paragraph.text.strip()]
        tables = ["\n".join(" | ".join(cell.text.strip() for cell in row.cells) for row in table.rows) for table in document.tables]
        body = "\n".join(paragraphs + tables)
        return [(body, None, None)] if body else []
    if extension == "txt":
        return [(path.read_text(encoding="utf-8-sig"), None, None)]
    if extension == "csv":
        import pandas as pd

        frame = pd.read_csv(path, dtype=str, keep_default_na=False)
        text = frame.to_string(index=False, na_rep="") if len(frame.columns) else ""
        return [(text, None, "CSV")]
    if extension == "xlsx":
        import pandas as pd

        book = pd.ExcelFile(path, engine="openpyxl")
        try:
            sections = []
            for sheet in book.sheet_names:
                frame = pd.read_excel(book, sheet_name=sheet, dtype=str).fillna("")
                text = frame.to_string(index=False, na_rep="") if len(frame.columns) else ""
                sections.append((text, None, sheet))
            return sections
        finally:
            book.close()
    if extension in {"png", "jpg", "jpeg", "tif", "tiff", "webp"}:
        return [(extract_image_text(path), None, "OCR")]
    raise ValueError("Unsupported document type")