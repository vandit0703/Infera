from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.extensions import db
from app.forms import SpaceForm
from app.models import Document, KnowledgeSpace
from app.services.retrieval_service import retrieve

spaces_bp = Blueprint("spaces", __name__, url_prefix="/spaces")


def _owned_space(space_id):
    space = KnowledgeSpace.query.filter_by(id=space_id, owner_id=current_user.id).first()
    if space is None:
        abort(404)
    return space


@spaces_bp.route("/", methods=["GET", "POST"])
@login_required
def index():
    form = SpaceForm()
    if form.validate_on_submit():
        space = KnowledgeSpace(owner_id=current_user.id, name=form.name.data.strip(), description=(form.description.data or "").strip())
        db.session.add(space)
        try:
            db.session.commit()
            flash("Knowledge space created.", "success")
            return redirect(url_for("spaces.index"))
        except Exception:
            db.session.rollback()
            form.name.errors.append("A space with this name already exists.")
    spaces = KnowledgeSpace.query.filter_by(owner_id=current_user.id).order_by(KnowledgeSpace.updated_at.desc()).all()
    return render_template("knowledge_spaces/index.html", spaces=spaces, form=form)


@spaces_bp.get("/<int:space_id>")
@login_required
def detail(space_id):
    space = _owned_space(space_id)
    query = request.args.get("q", "").strip()[:500]
    results = retrieve(query, current_user.id, space) if query else []
    documents = Document.query.filter_by(
        owner_id=current_user.id,
        status="completed",
    ).order_by(Document.original_name).all()
    return render_template("knowledge_spaces/detail.html", space=space, documents=documents, query=query, results=results)


@spaces_bp.post("/<int:space_id>/edit")
@login_required
def edit(space_id):
    space = _owned_space(space_id)
    form = SpaceForm()
    if form.validate_on_submit():
        space.name = form.name.data.strip()
        space.description = (form.description.data or "").strip()
        try:
            db.session.commit()
            flash("Knowledge space updated.", "success")
        except Exception:
            db.session.rollback()
            flash("That space name is already in use.", "danger")
    return redirect(url_for("spaces.detail", space_id=space.id))


@spaces_bp.post("/<int:space_id>/documents")
@login_required
def add_document(space_id):
    space = _owned_space(space_id)
    document = Document.query.filter_by(
        id=request.form.get("document_id", type=int),
        owner_id=current_user.id,
        status="completed",
    ).first()
    if document is None:
        abort(404)
    if document not in space.documents:
        space.documents.append(document)
        db.session.commit()
        flash("Document added to this space.", "success")
    return redirect(url_for("spaces.detail", space_id=space.id))


@spaces_bp.post("/<int:space_id>/documents/<int:document_id>/remove")
@login_required
def remove_document(space_id, document_id):
    space = _owned_space(space_id)
    document = Document.query.filter_by(id=document_id, owner_id=current_user.id).first()
    if document is None:
        abort(404)
    if document in space.documents:
        space.documents.remove(document)
        db.session.commit()
        flash("Document removed from this space.", "success")
    return redirect(url_for("spaces.detail", space_id=space.id))


@spaces_bp.post("/<int:space_id>/delete")
@login_required
def delete(space_id):
    space = _owned_space(space_id)
    db.session.delete(space)
    db.session.commit()
    flash("Knowledge space deleted.", "success")
    return redirect(url_for("spaces.index"))