from datetime import datetime, timezone

from app.extensions import db


class DocumentChunk(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    document_id = db.Column(db.Integer, db.ForeignKey("document.id", ondelete="CASCADE"), nullable=False, index=True)
    owner_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    content = db.Column(db.Text, nullable=False)
    chunk_index = db.Column(db.Integer, nullable=False)
    page_number = db.Column(db.Integer, nullable=True)
    source_ref = db.Column(db.String(120), nullable=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)

    document = db.relationship("Document", back_populates="chunks")

    __table_args__ = (
        db.UniqueConstraint("document_id", "chunk_index", name="uq_document_chunk_index"),
        db.Index("ix_chunk_owner_document", "owner_id", "document_id"),
    )