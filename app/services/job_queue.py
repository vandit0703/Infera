from datetime import datetime, timedelta, timezone

from sqlalchemy import update
from sqlalchemy.exc import OperationalError

from app.extensions import db
from app.models import Document, ProcessingJob


def enqueue_document(document, retry=False):
    """Persist one durable job per document; repeated enqueue requests are idempotent."""
    job = ProcessingJob.query.filter_by(document_id=document.id).with_for_update().first()
    if job is None:
        job = ProcessingJob(owner_id=document.owner_id, document_id=document.id, status="queued")
        db.session.add(job)
    elif job.status in {"queued", "running"}:
        return job
    else:
        job.status = "queued"
        job.error_message = None
        job.completed_at = None
        job.locked_at = None
        job.started_at = None
        job.created_at = datetime.now(timezone.utc)
    document.status = "queued"
    document.processing_stage = "queued"
    document.progress = 0
    document.error_message = None
    document.processing_started_at = None
    document.processing_completed_at = None
    if retry:
        document.retry_count += 1
    db.session.flush()
    return job


def recover_stale_jobs(max_age_seconds=3600):
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=max_age_seconds)
    stale = ProcessingJob.query.filter(
        ProcessingJob.status == "running", ProcessingJob.locked_at < cutoff
    ).all()
    for job in stale:
        job.status = "queued"
        job.locked_at = None
        job.error_message = "Worker stopped during processing; job requeued automatically."
        document = db.session.get(Document, job.document_id)
        if document and document.status == "completed":
            job.status = "completed"
            job.completed_at = document.processing_completed_at or datetime.now(timezone.utc)
            job.error_message = None
        elif document:
            document.status = "queued"
            document.processing_stage = "queued"
            document.progress = 0
            document.error_message = None
    db.session.commit()
    return len(stale)


def claim_next_job():
    """Atomically claim one queued job, even when multiple worker processes poll."""
    while True:
        job_id = db.session.query(ProcessingJob.id).filter_by(status="queued").order_by(ProcessingJob.created_at, ProcessingJob.id).limit(1).scalar()
        if job_id is None:
            return None
        now = datetime.now(timezone.utc)
        try:
            result = db.session.execute(
                update(ProcessingJob)
                .where(ProcessingJob.id == job_id, ProcessingJob.status == "queued")
                .values(status="running", started_at=now, locked_at=now, attempts=ProcessingJob.attempts + 1, error_message=None)
            )
            db.session.commit()
        except OperationalError:
            db.session.rollback()
            return None
        if result.rowcount == 1:
            return db.session.get(ProcessingJob, job_id)


def process_job(job):
    from app.services.document_service import process_document
    from flask import current_app

    document = db.session.get(Document, job.document_id)
    if document is None or document.owner_id != job.owner_id:
        job.status = "failed"
        job.error_message = "The document for this processing job is unavailable."
        job.completed_at = datetime.now(timezone.utc)
        db.session.commit()
        return False

    try:
        process_document(document, force=True, job=job)
    except Exception as error:
        current_app.logger.warning("Document job %s failed (%s)", job.id, type(error).__name__)
        db.session.refresh(job)
        job.status = "failed"
        job.error_message = document.error_message or "Document processing failed."
        job.locked_at = None
        job.completed_at = datetime.now(timezone.utc)
        db.session.commit()
        return False
    job.status = "completed"
    job.error_message = None
    job.locked_at = None
    job.completed_at = datetime.now(timezone.utc)
    db.session.commit()
    return True


def run_worker(app, poll_interval=2, once=False):
    import time

    with app.app_context():
        recover_stale_jobs(app.config.get("JOB_STALE_SECONDS", 3600))
    while True:
        with app.app_context():
            job = claim_next_job()
            if job is not None:
                app.logger.info("Processing document job %s", job.id)
                process_job(job)
                if once:
                    return
                continue
        if once:
            return
        time.sleep(poll_interval)
