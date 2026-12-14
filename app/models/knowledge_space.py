from datetime import datetime, timezone

from app.extensions import db

space_documents = db.Table(
    "space_documents",
    db.Column("space_id", db.Integer, db.ForeignKey("knowledge_space.id", ondelete="CASCADE"), primary_key=True),
    db.Column("document_id", db.Integer, db.ForeignKey("document.id", ondelete="CASCADE"), primary_key=True),
)


class KnowledgeSpace(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.String(500), nullable=False, default="")
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)
    updated_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), nullable=False)

    owner = db.relationship("User", back_populates="knowledge_spaces")
    documents = db.relationship("Document", secondary=space_documents, back_populates="knowledge_spaces")
    conversations = db.relationship("Conversation", back_populates="knowledge_space")

    __table_args__ = (db.UniqueConstraint("owner_id", "name", name="uq_space_owner_name"),)