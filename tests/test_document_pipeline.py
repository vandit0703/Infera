from pathlib import Path

import numpy as np
import pytest

from app.extensions import db
from app.models import Document, DocumentChunk, User
from app.services import extraction_service, vector_service
from app.services.chunking_service import chunk_text, normalize_text
from app.services.document_service import process_document


def test_extract_supported_formats_preserves_page_and_sheet_provenance(tmp_path, monkeypatch):
    import fitz
    import pandas as pd
    from docx import Document as WordDocument

    pdf_path = tmp_path / "pages.pdf"
    pdf = fitz.open()
    for text in ("First page evidence", "Second page evidence"):
        page = pdf.new_page()
        page.insert_text((72, 72), text)
    pdf.save(pdf_path)
    pdf.close()

    docx_path = tmp_path / "notes.docx"
    docx = WordDocument()
    docx.add_paragraph("DOCX evidence")
    docx.save(docx_path)

    txt_path = tmp_path / "notes.txt"
    txt_path.write_text("\ufeff  text\r\n evidence  ", encoding="utf-8")
    csv_path = tmp_path / "table.csv"
    csv_path.write_text("name,value\nalpha,1\n", encoding="utf-8")
    xlsx_path = tmp_path / "sheets.xlsx"
    with pd.ExcelWriter(xlsx_path, engine="openpyxl") as writer:
        pd.DataFrame({"item": ["first"]}).to_excel(writer, sheet_name="Inventory", index=False)
        pd.DataFrame({"item": ["second"]}).to_excel(writer, sheet_name="Archive", index=False)
    image_path = tmp_path / "scan.png"
    image_path.write_bytes(b"mock image")
    monkeypatch.setattr(extraction_service, "extract_image_text", lambda path: "recognized image text")

    pdf_sections = extraction_service.extract_sections(pdf_path, "pdf")
    assert [section[1] for section in pdf_sections] == [1, 2]
    assert "First page evidence" in pdf_sections[0][0]
    assert "Second page evidence" in pdf_sections[1][0]
    assert "DOCX evidence" in extraction_service.extract_sections(docx_path, "docx")[0][0]
    assert "text" in extraction_service.extract_sections(txt_path, "txt")[0][0]
    assert "alpha" in extraction_service.extract_sections(csv_path, "csv")[0][0]
    xlsx_sections = extraction_service.extract_sections(xlsx_path, "xlsx")
    assert [section[2] for section in xlsx_sections] == ["Inventory", "Archive"]
    assert "recognized image text" in extraction_service.extract_sections(image_path, "png")[0][0]


def test_extraction_rejects_unsupported_and_corrupt_files(tmp_path):
    corrupt_pdf = tmp_path / "bad.pdf"
    corrupt_pdf.write_text("not a pdf", encoding="utf-8")
    with pytest.raises(Exception):
        extraction_service.extract_sections(corrupt_pdf, "pdf")
    with pytest.raises(ValueError, match="Unsupported"):
        extraction_service.extract_sections(tmp_path / "anything.bin", "bin")


def test_chunking_normalizes_text_and_uses_app_configuration(app):
    with app.app_context():
        app.config["CHUNK_SIZE"] = 18
        app.config["CHUNK_OVERLAP"] = 5
        text = normalize_text("  alpha\r\n\r\n beta\x00  gamma  ")
        assert text == "alpha\n\nbeta gamma"
        chunks = chunk_text("One. Two. Three. Four. Five.")
        assert all(len(chunk) <= 18 for chunk in chunks)
        assert len(chunks) > 1
        assert chunks[0][-5:] in chunks[1]


def test_vector_store_round_trip_and_chunk_isolation(app):
    with app.app_context():
        vectors = np.array([[1.0, 0.0], [0.0, 1.0]], dtype="float32")
        vector_service.store_document_vectors(10, 20, [101, 102], vectors)
        hits = vector_service.search_document_vectors(10, 20, np.array([[0.9, 0.1]], dtype="float32"), [101])
        assert hits and hits[0][0] == 101
        assert vector_service.search_document_vectors(11, 20, np.array([[1.0, 0.0]], dtype="float32"), [101]) == []
        vector_service.delete_document_vectors(10, 20)
        assert vector_service.search_document_vectors(10, 20, np.array([[1.0, 0.0]], dtype="float32"), [101]) == []


def test_embedding_service_uses_sentence_transformer_encode_contract(monkeypatch):
    from app.services import embedding_service

    class Model:
        def encode(self, texts, **kwargs):
            assert texts == ["a chunk"]
            assert kwargs == {"normalize_embeddings": True, "convert_to_numpy": True}
            return np.array([[0.5, 0.5]], dtype="float64")

    monkeypatch.setattr(embedding_service, "_get_model", lambda: Model())
    vectors = embedding_service.embed_texts(["a chunk"])
    assert vectors.dtype == np.float32
    assert vectors.shape == (1, 2)
    assert embedding_service.embed_texts([]) == []


def test_embedding_service_rejects_invalid_model_output(monkeypatch):
    from app.services import embedding_service

    class Model:
        def encode(self, texts, **kwargs):
            return np.array([0.5, 0.5], dtype="float32")

    monkeypatch.setattr(embedding_service, "_get_model", lambda: Model())
    with pytest.raises(ValueError, match="invalid vector shape"):
        embedding_service.embed_texts(["a chunk"])


def test_process_document_reindexes_chunks_and_cleans_vectors_on_failure(app, monkeypatch):
    with app.app_context():
        owner = User(name="Pipeline owner", email="pipeline@example.com")
        owner.set_password("long-password-123")
        db.session.add(owner)
        db.session.flush()
        source = Path(app.config["UPLOAD_FOLDER"]) / "pipeline.txt"
        source.write_text("Original searchable evidence.", encoding="utf-8")
        document = Document(owner_id=owner.id, original_name="pipeline.txt", stored_name=source.name, extension="txt", size_bytes=30)
        db.session.add(document)
        db.session.commit()
        def fake_embeddings(texts):
            if "Original" in texts[0]:
                return np.array([[1.0, 0.0, 0.0, 0.0]], dtype="float32")
            return np.array([[0.0, 1.0, 0.0, 0.0]], dtype="float32")

        monkeypatch.setattr("app.services.document_service.embed_texts", fake_embeddings)

        process_document(document)
        old_chunk_ids = [chunk.id for chunk in document.chunks]
        assert document.status == "completed"
        assert old_chunk_ids
        assert document.chunks[0].document_id == document.id
        assert document.chunks[0].chunk_index == 0

        monkeypatch.setattr("app.services.document_service.embed_texts", lambda texts: pytest.fail("Completed documents should not be indexed twice"))
        process_document(document)
        monkeypatch.setattr("app.services.document_service.embed_texts", fake_embeddings)
        source.write_text("Replacement indexed evidence.", encoding="utf-8")
        process_document(document, force=True)
        new_chunks = DocumentChunk.query.filter_by(document_id=document.id).all()
        assert document.status == "completed"
        assert len(new_chunks) == 1
        assert "Replacement" in new_chunks[0].content
        replacement_chunk_id = new_chunks[0].id
        new_hits = vector_service.search_document_vectors(owner.id, document.id, np.array([[0.0, 1.0, 0.0, 0.0]], dtype="float32"), [replacement_chunk_id])
        assert new_hits and new_hits[0][1] == pytest.approx(1.0)
        old_hits = vector_service.search_document_vectors(owner.id, document.id, np.array([[1.0, 0.0, 0.0, 0.0]], dtype="float32"), [replacement_chunk_id])
        assert old_hits and old_hits[0][1] == pytest.approx(0.0)

        monkeypatch.setattr("app.services.document_service.embed_texts", lambda texts: np.empty((0, 4), dtype="float32"))
        with pytest.raises(ValueError, match="incomplete"):
            process_document(document, force=True)
        db.session.refresh(document)
        assert document.status == "failed"
        assert "incomplete" in document.error_message
        assert DocumentChunk.query.filter_by(document_id=document.id).count() == 0
        assert vector_service.search_document_vectors(owner.id, document.id, np.ones((1, 4), dtype="float32"), [replacement_chunk_id]) == []


def test_process_pdf_persists_page_citations(app, monkeypatch):
    import fitz

    with app.app_context():
        owner = User(name="PDF owner", email="pdf-owner@example.com")
        owner.set_password("long-password-123")
        db.session.add(owner)
        db.session.flush()
        source = Path(app.config["UPLOAD_FOLDER"]) / "cited.pdf"
        pdf = fitz.open()
        for text in ("Evidence on page one.", "Evidence on page two."):
            page = pdf.new_page()
            page.insert_text((72, 72), text)
        pdf.save(source)
        pdf.close()
        document = Document(owner_id=owner.id, original_name="cited.pdf", stored_name=source.name, extension="pdf", size_bytes=source.stat().st_size)
        db.session.add(document)
        db.session.commit()
        monkeypatch.setattr("app.services.document_service.embed_texts", lambda texts: np.ones((len(texts), 4), dtype="float32"))

        process_document(document)
        chunks = DocumentChunk.query.filter_by(document_id=document.id).order_by(DocumentChunk.chunk_index).all()

        assert document.status == "completed"
        assert [(chunk.page_number, chunk.chunk_index) for chunk in chunks] == [(1, 0), (2, 1)]
        assert all(chunk.document.original_name == "cited.pdf" for chunk in chunks)


def test_process_corrupt_document_marks_failed_and_does_not_index(app, monkeypatch):
    with app.app_context():
        owner = User(name="Corrupt owner", email="corrupt@example.com")
        owner.set_password("long-password-123")
        db.session.add(owner)
        db.session.flush()
        source = Path(app.config["UPLOAD_FOLDER"]) / "corrupt.pdf"
        source.write_text("not a PDF", encoding="utf-8")
        document = Document(owner_id=owner.id, original_name="corrupt.pdf", stored_name=source.name, extension="pdf", size_bytes=9)
        db.session.add(document)
        db.session.commit()
        monkeypatch.setattr("app.services.document_service.embed_texts", lambda texts: pytest.fail("Corrupt PDF must not be embedded"))

        with pytest.raises(Exception):
            process_document(document)

        db.session.refresh(document)
        assert document.status == "failed"
        assert "Verify the file is valid" in document.error_message
        assert str(source) not in document.error_message
        assert DocumentChunk.query.filter_by(document_id=document.id).count() == 0
        assert not vector_service._paths(owner.id, document.id)[0].exists()


def test_process_document_recovers_stale_processing_status(app, monkeypatch):
    with app.app_context():
        owner = User(name="Interrupted owner", email="interrupted@example.com")
        owner.set_password("long-password-123")
        db.session.add(owner)
        db.session.flush()
        source = Path(app.config["UPLOAD_FOLDER"]) / "interrupted.txt"
        source.write_text("Recover this interrupted document.", encoding="utf-8")
        document = Document(owner_id=owner.id, original_name="interrupted.txt", stored_name=source.name, extension="txt", size_bytes=34, status="processing")
        db.session.add(document)
        db.session.commit()
        monkeypatch.setattr("app.services.document_service.embed_texts", lambda texts: np.ones((len(texts), 4), dtype="float32"))

        process_document(document)

        assert document.status == "completed"
        assert DocumentChunk.query.filter_by(document_id=document.id).count() == 1
        assert vector_service._paths(owner.id, document.id)[0].is_file()