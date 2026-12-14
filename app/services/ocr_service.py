from flask import current_app, has_app_context

def extract_image_text(path):
    import pytesseract
    from PIL import Image

    tesseract_cmd = current_app.config.get("TESSERACT_CMD", "") if has_app_context() else ""
    if tesseract_cmd:
        pytesseract.pytesseract.tesseract_cmd = tesseract_cmd
    try:
        with Image.open(path) as image:
            return pytesseract.image_to_string(image)
    except pytesseract.TesseractNotFoundError as error:
        raise RuntimeError("Tesseract OCR is not installed or TESSERACT_CMD is not configured") from error