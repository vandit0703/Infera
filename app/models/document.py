from datetime import datetime, timezone

from app.extensions import db


class Document(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    original_name = db.Column(db.String(255), nullable=False)
    stored_name = db.Column(db.String(255), nullable=False, unique=True)
    mime_type = db.Column(db.String(120), nullable=False, default="application/octet-stream")
    extension = db.Column(db.String(16), nullable=False)
    size_bytes = db.Column(db.BigInteger, nullable=False, default=0)
    status = db.Column(db.String(32), nullable=False, default="pending", index=True)
    progress = db.Column(db.Integer, nullable=False, default=0)
    processing_stage = db.Column(db.String(40), nullable=False, default="uploaded")
    error_message = db.Column(db.String(500), nullable=True)
    extracted_text = db.Column(db.Text, nullable=True)
    processing_started_at = db.Column(db.DateTime, nullable=True)
    processing_completed_at = db.Column(db.DateTime, nullable=True)
    retry_count = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False, index=True)
    updated_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), nullable=False)

    owner = db.relationship("User", back_populates="documents")
    chunks = db.relationship("DocumentChunk", back_populates="document", cascade="all, delete-orphan")
    message_sources = db.relationship("MessageSource", back_populates="document", cascade="all, delete-orphan")
    processing_job = db.relationship("ProcessingJob", back_populates="document", uselist=False, cascade="all, delete-orphan")
    knowledge_spaces = db.relationship("KnowledgeSpace", secondary="space_documents", back_populates="documents")

    __table_args__ = (db.CheckConstraint("status IN ('pending', 'uploaded', 'queued', 'processing', 'extracting', 'ocr_processing', 'chunking', 'generating_embeddings', 'indexing', 'completed', 'failed')", name="ck_document_status"),)


class ProcessingJob(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    document_id = db.Column(db.Integer, db.ForeignKey("document.id", ondelete="CASCADE"), nullable=False, unique=True)
    status = db.Column(db.String(16), nullable=False, default="queued", index=True)
    attempts = db.Column(db.Integer, nullable=False, default=0)
    error_message = db.Column(db.String(500), nullable=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)
    started_at = db.Column(db.DateTime, nullable=True)
    completed_at = db.Column(db.DateTime, nullable=True)
    locked_at = db.Column(db.DateTime, nullable=True, index=True)

    document = db.relationship("Document", back_populates="processing_job")

    __table_args__ = (db.CheckConstraint("status IN ('queued', 'running', 'completed', 'failed')", name="ck_processing_job_status"),)
