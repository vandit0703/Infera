from io import BytesIO
from pathlib import Path

from app.extensions import db
from app.models import Document, ProcessingJob, User


def _register_and_login(client, email):
    client.post("/auth/register", data={
        "name": "Document Owner", "email": email,
        "password": "long-password-123", "confirm_password": "long-password-123",
    })


def test_document_routes_require_login(client):
    response = client.get("/documents/")
    assert response.status_code == 302
    assert "/auth/login" in response.headers["Location"]


def test_valid_upload_stores_document_and_is_private(client, app, monkeypatch):
    _register_and_login(client, "owner@example.com")
    response = client.post("/documents/", data={
        "files": (BytesIO(b"%PDF-1.7 safe sample"), "report.pdf"),
    }, content_type="multipart/form-data", follow_redirects=True)
    assert response.status_code == 200
    assert b"Processing queued" in response.data

    with app.app_context():
        document = Document.query.one()
        assert document.owner.email == "owner@example.com"
        assert document.status == "queued"
        assert ProcessingJob.query.filter_by(document_id=document.id, status="queued").count() == 1
        assert (Path(app.config["UPLOAD_FOLDER"]) / document.stored_name).is_file()

    client.post("/auth/logout")
    _register_and_login(client, "other@example.com")
    assert client.get(f"/documents/{document.id}").status_code == 404
    assert client.post(f"/documents/{document.id}/delete").status_code == 404


def test_upload_page_submits_multiple_files_and_lists_saved_documents(client, app, monkeypatch):
    _register_and_login(client, "multi-upload@example.com")
    page = client.get("/documents/")
    assert b'enctype="multipart/form-data"' in page.data
    assert b'type="submit"' in page.data
    Path(app.config["UPLOAD_FOLDER"]).rmdir()

    response = client.post("/documents/", data={
        "files": [
            (BytesIO(b"plain text content"), "../private/report.txt"),
            (BytesIO(b"%PDF-1.7 sample"), "summary.pdf"),
        ],
    }, content_type="multipart/form-data", follow_redirects=True)

    assert response.status_code == 200
    assert b"Processing queued for 2 documents" in response.data
    assert b"report.txt" in response.data
    assert b"summary.pdf" in response.data
    with app.app_context():
        documents = Document.query.order_by(Document.original_name).all()
        assert [document.original_name for document in documents] == ["report.txt", "summary.pdf"]
        assert ProcessingJob.query.count() == 2
        assert all(document.owner.email == "multi-upload@example.com" for document in documents)
        assert all((Path(app.config["UPLOAD_FOLDER"]) / document.stored_name).is_file() for document in documents)


def test_upload_rejects_files_over_per_file_limit(client, app):
    _register_and_login(client, "large-upload@example.com")
    app.config["MAX_UPLOAD_FILE_SIZE"] = 4
    response = client.post("/documents/", data={
        "files": (BytesIO(b"valid"), "large.txt"),
    }, content_type="multipart/form-data", follow_redirects=True)

    assert response.status_code == 200
    assert b"larger than the upload limit" in response.data
    with app.app_context():
        assert Document.query.count() == 0
        assert not list(Path(app.config["UPLOAD_FOLDER"]).glob("*"))


def test_reprocess_is_post_only_and_owner_scoped(client, app, monkeypatch):
    _register_and_login(client, "reprocess-owner@example.com")
    with app.app_context():
        from app.extensions import db
        owner = User.query.filter_by(email="reprocess-owner@example.com").one()
        document = Document(owner_id=owner.id, original_name="retry.txt", stored_name="retry.txt", extension="txt", size_bytes=5, status="failed")
        db.session.add(document)
        db.session.commit()
        document_id = document.id

    assert client.get(f"/documents/{document_id}/reprocess").status_code == 405
    response = client.post(f"/documents/{document_id}/reprocess", follow_redirects=True)
    assert response.status_code == 200
    assert b"was queued for processing" in response.data
    with app.app_context():
        assert db.session.get(Document, document_id).status == "queued"

    client.post("/auth/logout")
    _register_and_login(client, "reprocess-other@example.com")
    assert client.post(f"/documents/{document_id}/reprocess").status_code == 404


def test_status_poll_and_failed_retry_are_owner_scoped(client, app):
    _register_and_login(client, "status-owner@example.com")
    with app.app_context():
        owner = User.query.filter_by(email="status-owner@example.com").one()
        document = Document(owner_id=owner.id, original_name="failed.txt", stored_name="failed.txt", extension="txt", size_bytes=5, status="failed", processing_stage="failed", error_message="safe failure")
        db.session.add(document)
        db.session.commit()
        document_id = document.id

    response = client.get("/documents/api/status")
    assert response.status_code == 200
    assert response.json[0]["status"] == "failed"
    retried = client.post(f"/documents/{document_id}/retry")
    assert retried.status_code == 202
    assert retried.json["status"] == "queued"
    assert retried.json["retry_count"] == 1

    client.post("/auth/logout")
    _register_and_login(client, "status-other@example.com")
    assert client.post(f"/documents/{document_id}/retry").status_code == 404
    assert client.get("/documents/api/status").json == []


def test_document_deletion_removes_file_metadata_and_vectors(client, app):
    from app.extensions import db
    from app.services.vector_service import _paths, store_document_vectors
    import numpy as np

    _register_and_login(client, "delete-owner@example.com")
    with app.app_context():
        owner = User.query.filter_by(email="delete-owner@example.com").one()
        upload_path = Path(app.config["UPLOAD_FOLDER"]) / "delete-me.txt"
        upload_path.write_text("indexed content", encoding="utf-8")
        document = Document(owner_id=owner.id, original_name="delete-me.txt", stored_name=upload_path.name, extension="txt", size_bytes=15)
        db.session.add(document)
        db.session.commit()
        document_id = document.id
        store_document_vectors(owner.id, document.id, [1], np.array([[1.0, 0.0]], dtype="float32"))
        index_path, metadata_path = _paths(owner.id, document.id)

    response = client.post(f"/documents/{document_id}/delete", follow_redirects=True)
    assert response.status_code == 200
    with app.app_context():
        assert db.session.get(Document, document_id) is None
        assert not upload_path.exists()
        assert not index_path.exists()
        assert not metadata_path.exists()


def test_upload_rejects_mismatched_file_content(client, app):
    _register_and_login(client, "owner@example.com")
    response = client.post("/documents/", data={
        "files": (BytesIO(b"not a PDF"), "report.pdf"),
    }, content_type="multipart/form-data", follow_redirects=True)
    assert response.status_code == 200
    assert b"contents do not match" in response.data
    with app.app_context():
        assert Document.query.count() == 0
