from datetime import datetime, timezone

from app.extensions import db


class Message(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    conversation_id = db.Column(db.Integer, db.ForeignKey("conversation.id", ondelete="CASCADE"), nullable=False, index=True)
    role = db.Column(db.String(20), nullable=False)
    content = db.Column(db.Text, nullable=False)
    sources_json = db.Column(db.Text, nullable=False, default="[]")
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)

    conversation = db.relationship("Conversation", back_populates="messages")
    sources = db.relationship("MessageSource", back_populates="message", cascade="all, delete-orphan", order_by="MessageSource.id")

    __table_args__ = (db.CheckConstraint("role IN ('user', 'assistant', 'system')", name="ck_message_role"),)


class MessageSource(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    message_id = db.Column(db.Integer, db.ForeignKey("message.id", ondelete="CASCADE"), nullable=False, index=True)
    document_id = db.Column(db.Integer, db.ForeignKey("document.id", ondelete="CASCADE"), nullable=False, index=True)
    chunk_id = db.Column(db.Integer, db.ForeignKey("document_chunk.id", ondelete="SET NULL"), nullable=True, index=True)
    page_number = db.Column(db.Integer, nullable=True)
    sheet_name = db.Column(db.String(120), nullable=True)
    source_excerpt = db.Column(db.Text, nullable=False)
    relevance_score = db.Column(db.Float, nullable=False)

    message = db.relationship("Message", back_populates="sources")
    document = db.relationship("Document", back_populates="message_sources")
    chunk = db.relationship("DocumentChunk")