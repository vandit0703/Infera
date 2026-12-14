from datetime import datetime, timedelta, timezone

from app.extensions import db
from app.models import Document, ProcessingJob, User
from app.services import job_queue
from app.services.vector_service import _paths, search_document_vectors
import numpy as np
from pathlib import Path


def _document():
    owner = User(name="Queue User", email=f"queue-{datetime.now().timestamp()}@example.com")
    owner.set_password("long-password-123")
    db.session.add(owner)
    db.session.flush()
    document = Document(owner_id=owner.id, original_name="queued.txt", stored_name=f"{owner.id}.txt", extension="txt", size_bytes=5)
    db.session.add(document)
    db.session.flush()
    return document


def test_claim_is_atomic_and_job_completes_with_worker(app, monkeypatch):
    with app.app_context():
        document = _document()
        job_queue.enqueue_document(document)
        db.session.commit()
        claimed = job_queue.claim_next_job()
        assert claimed.status == "running"
        assert claimed.attempts == 1
        assert job_queue.claim_next_job() is None

        def finish(doc, force=False, job=None):
            doc.status = "completed"
            doc.processing_stage = "completed"
            doc.progress = 100
            db.session.commit()

        monkeypatch.setattr("app.services.document_service.process_document", finish)
        assert job_queue.process_job(claimed)
        db.session.refresh(document)
        db.session.refresh(claimed)
        assert document.status == "completed"
        assert document.progress == 100
        assert claimed.status == "completed"


def test_stale_worker_job_is_requeued_for_restart_recovery(app):
    with app.app_context():
        document = _document()
        job = ProcessingJob(owner_id=document.owner_id, document=document, status="running", locked_at=datetime.now(timezone.utc) - timedelta(hours=2))
        db.session.add(job)
        document.status = "generating_embeddings"
        document.processing_stage = "generating_embeddings"
        document.progress = 55
        db.session.commit()

        assert job_queue.recover_stale_jobs(max_age_seconds=60) == 1
        db.session.refresh(document)
        db.session.refresh(job)
        assert job.status == "queued"
        assert document.status == "queued"
        assert document.progress == 0


def test_worker_runs_extraction_chunk_embeddings_and_faiss_index(app, monkeypatch):
    with app.app_context():
        document = _document()
        source = Path(app.config["UPLOAD_FOLDER"]) / document.stored_name
        source.write_text("A worker indexed this searchable sentence.", encoding="utf-8")
        job_queue.enqueue_document(document)
        db.session.commit()
        monkeypatch.setattr("app.services.document_service.embed_texts", lambda texts: np.ones((len(texts), 4), dtype="float32"))

        job = job_queue.claim_next_job()
        assert job_queue.process_job(job)
        db.session.refresh(document)
        db.session.refresh(job)
        chunk_ids = [chunk.id for chunk in document.chunks]
        assert document.status == "completed"
        assert document.processing_stage == "completed"
        assert document.progress == 100
        assert job.status == "completed"
        assert chunk_ids
        assert _paths(document.owner_id, document.id)[0].is_file()
        assert search_document_vectors(document.owner_id, document.id, np.ones((1, 4), dtype="float32"), chunk_ids)
