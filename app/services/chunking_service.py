import re

from flask import current_app, has_app_context


def normalize_text(text):
    text = text.replace("\x00", " ").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[\t\f\v ]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def chunk_text(text, max_chars=None, overlap=None):
    """Split text at paragraph/sentence boundaries while retaining overlap."""
    if has_app_context():
        config = current_app.config
    else:
        config = {}
    max_chars = max_chars if max_chars is not None else config.get("CHUNK_SIZE", 1200)
    overlap = overlap if overlap is not None else config.get("CHUNK_OVERLAP", 180)
    normalized = normalize_text(text)
    if not normalized:
        return []
    if max_chars <= 0 or overlap < 0 or overlap >= max_chars:
        raise ValueError("overlap must be non-negative and smaller than max_chars")

    chunks = []
    start = 0
    while start < len(normalized):
        end = min(start + max_chars, len(normalized))
        if end < len(normalized):
            boundary = max(normalized.rfind(". ", start, end), normalized.rfind("; ", start, end))
            if boundary > start + max_chars // 2:
                end = boundary + 1
        chunk = normalized[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end == len(normalized):
            break
        start = max(start + 1, end - overlap)
    return chunks