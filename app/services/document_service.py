from pathlib import Path
from threading import Lock
from datetime import datetime, timezone

from flask import current_app

from app.extensions import db
from app.models import Document, DocumentChunk, MessageSource
from app.services.chunking_service import chunk_text, normalize_text
from app.services.embedding_service import embed_texts
from app.services.extraction_service import extract_sections
from app.services.vector_service import delete_document_vectors, store_document_vectors

_processing_locks_guard = Lock()
_processing_locks = {}


def _safe_processing_error(error):
    if isinstance(error, ModuleNotFoundError):
        if error.name == "sentence_transformers":
            return "Sentence Transformers is not installed; install the declared sentence-transformers dependency."
        if error.name == "pytesseract":
            return "The pytesseract package is not installed; install it and configure the Tesseract executable."
        return "A required document-processing dependency is unavailable."
    message = str(error)
    safe_prefixes = (
        "No readable text was found",
        "Embedding generation returned",
        "Cannot index an empty or invalid embedding matrix",
        "Embedding count does not match document chunk count",
        "Embeddings contain invalid values",
        "overlap must be non-negative and smaller than max_chars",
        "Tesseract OCR is not installed or TESSERACT_CMD is not configured",
    )
    if message.startswith(safe_prefixes):
        return message[:500]
    return "Document processing failed. Verify the file is valid and required processing dependencies are installed."


def process_document(document, force=False, job=None):
    key = (document.owner_id, document.id)
    with _processing_locks_guard:
        entry = _processing_locks.setdefault(key, [Lock(), 0])
        entry[1] += 1
        processing_lock = entry[0]
    try:
        with processing_lock:
            db.session.refresh(document)
            if document.status == "completed" and not force:
                return document
            return _process_document(document, job=job)
    finally:
        with _processing_locks_guard:
            entry[1] -= 1
            if entry[1] == 0:
                _processing_locks.pop(key, None)


def _process_document(document, job=None):
    """Extract, chunk and index a document; failures remain visible in its state."""
    document_id = document.id
    owner_id = document.owner_id
    document.status = "processing"
    document.processing_stage = "extracting"
    document.progress = 0
    document.processing_started_at = datetime.now(timezone.utc)
    document.processing_completed_at = None
    document.error_message = None
    db.session.commit()
    try:
        delete_document_vectors(owner_id, document_id)
        MessageSource.query.filter_by(document_id=document_id).update({MessageSource.chunk_id: None}, synchronize_session=False)
        DocumentChunk.query.filter_by(document_id=document_id, owner_id=owner_id).delete(synchronize_session=False)
        document.extracted_text = None
        db.session.commit()

        stored_path = Path(current_app.config["UPLOAD_FOLDER"]) / document.stored_name
        if document.extension.lower() in {"png", "jpg", "jpeg", "tif", "tiff", "webp"}:
            _set_stage(document, job, "ocr_processing", 0)
        else:
            _set_stage(document, job, "extracting", 0)
        sections = extract_sections(stored_path, document.extension)
        _set_stage(document, job, "chunking", 25)
        chunk_rows = []
        extracted = []
        for text, page_number, source_ref in sections:
            text = normalize_text(text or "")
            if not text:
                continue
            extracted.append(text)
            for content in chunk_text(text):
                chunk_rows.append(DocumentChunk(
                    document_id=document_id,
                    owner_id=owner_id,
                    content=content,
                    chunk_index=len(chunk_rows),
                    page_number=page_number,
                    source_ref=source_ref,
                ))
        if not chunk_rows:
            raise ValueError("No readable text was found in this document")
        _set_stage(document, job, "generating_embeddings", 50)
        vectors = embed_texts([chunk.content for chunk in chunk_rows])
        if vectors is None or len(vectors) != len(chunk_rows):
            raise ValueError("Embedding generation returned an incomplete result")
        db.session.add_all(chunk_rows)
        db.session.flush()
        _set_stage(document, job, "indexing", 75)
        store_document_vectors(owner_id, document_id, [chunk.id for chunk in chunk_rows], vectors)
        document.extracted_text = "\n\n".join(extracted)[:2_000_000]
        document.status = "completed"
        document.processing_stage = "completed"
        document.progress = 100
        document.processing_completed_at = datetime.now(timezone.utc)
        db.session.commit()
        return document
    except Exception as error:
        db.session.rollback()
        try:
            delete_document_vectors(owner_id, document_id)
        except OSError:
            current_app.logger.warning("Vector cleanup failed for document %s", document_id)
        failed = db.session.get(Document, document_id)
        if failed is not None:
            DocumentChunk.query.filter_by(document_id=document_id, owner_id=owner_id).delete(synchronize_session=False)
            failed.status = "failed"
            failed.processing_stage = "failed"
            failed.processing_completed_at = datetime.now(timezone.utc)
            failed.error_message = _safe_processing_error(error)
            failed.extracted_text = None
            db.session.commit()
        raise


def _set_stage(document, job, stage, progress):
    document.status = stage
    document.processing_stage = stage
    document.progress = progress
    db.session.commit()
    if job is not None:
        job.locked_at = datetime.now(timezone.utc)
        db.session.commit()
