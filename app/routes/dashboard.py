from datetime import date, timedelta

from flask import Blueprint, render_template
from flask_login import current_user, login_required
from sqlalchemy import func

from app.extensions import db
from app.models import Conversation, Document, KnowledgeSpace, Message

dashboard_bp = Blueprint("dashboard", __name__, url_prefix="/dashboard")


@dashboard_bp.get("/")
@login_required
def index():
    documents = Document.query.filter_by(owner_id=current_user.id)
    spaces = KnowledgeSpace.query.filter_by(owner_id=current_user.id)
    conversations = Conversation.query.filter_by(owner_id=current_user.id)
    total_documents = documents.count()
    total_spaces = spaces.count()
    total_conversations = conversations.count()
    total_questions = Message.query.join(Conversation).filter(
        Conversation.owner_id == current_user.id, Message.role == "user"
    ).count()
    status_counts = {
        "completed": documents.filter_by(status="completed").count(),
        "uploaded": documents.filter(Document.status.in_(("pending", "uploaded"))).count(),
        "processing": documents.filter(Document.status.in_(("queued", "processing", "extracting", "ocr_processing", "chunking", "generating_embeddings", "indexing"))).count(),
        "failed": documents.filter_by(status="failed").count(),
    }
    recent_documents = documents.order_by(Document.created_at.desc()).limit(5).all()
    recent_conversations = conversations.order_by(Conversation.updated_at.desc()).limit(5).all()
    storage_used = db.session.query(func.coalesce(func.sum(Document.size_bytes), 0)).filter(Document.owner_id == current_user.id).scalar()
    today = date.today()
    chart_labels = [(today - timedelta(days=offset)).strftime("%b %d") for offset in range(6, -1, -1)]
    chart_values = []
    for offset in range(6, -1, -1):
        day = today - timedelta(days=offset)
        chart_values.append(Message.query.join(Conversation).filter(
            Conversation.owner_id == current_user.id,
            Message.role == "user",
            func.date(Message.created_at) == day.isoformat(),
        ).count())
    return render_template(
        "dashboard/index.html", total_documents=total_documents, total_spaces=total_spaces,
        total_conversations=total_conversations, total_questions=total_questions,
        recent_documents=recent_documents, recent_conversations=recent_conversations,
        storage_used=storage_used, chart_labels=chart_labels, chart_values=chart_values,
        status_counts=status_counts,
    )
