import os
import uuid
import zipfile
from pathlib import Path

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.utils import secure_filename

from app.extensions import db
from app.models import Document, ProcessingJob
from app.services.job_queue import enqueue_document
from app.services.vector_service import delete_document_vectors

documents_bp = Blueprint("documents", __name__, url_prefix="/documents")


def _owned_document(document_id):
    document = Document.query.filter_by(id=document_id, owner_id=current_user.id).first()
    if document is None:
        abort(404)
    return document


def _validate_content(file_storage, extension):
    stream = file_storage.stream
    stream.seek(0)
    header = stream.read(8)
    stream.seek(0)
    if extension == "pdf":
        valid = header.startswith(b"%PDF-")
    elif extension in {"docx", "xlsx"}:
        try:
            valid = zipfile.is_zipfile(stream)
            if valid:
                with zipfile.ZipFile(stream) as archive:
                    required = "word/document.xml" if extension == "docx" else "xl/workbook.xml"
                    valid = required in archive.namelist()
        except (OSError, zipfile.BadZipFile):
            valid = False
        stream.seek(0)
    elif extension in {"png", "jpg", "jpeg", "tif", "tiff", "webp"}:
        try:
            from PIL import Image

            with Image.open(stream) as image:
                image.verify()
            valid = True
        except (ImportError, OSError):
            valid = False
        stream.seek(0)
    else:
        try:
            stream.read(1024 * 1024).decode("utf-8-sig")
            valid = True
        except UnicodeDecodeError:
            valid = False
        stream.seek(0)
    return valid


@documents_bp.route("/", methods=["GET", "POST"])
@login_required
def index():
    if request.method == "POST":
        uploads = request.files.getlist("files")
        queued_documents = []
        errors = []
        for uploaded in uploads:
            if not uploaded or not uploaded.filename:
                continue
            safe_name = secure_filename(uploaded.filename.replace("\\", "/").split("/")[-1])
            extension = Path(safe_name).suffix.lower().lstrip(".")
            if not safe_name or extension not in current_app.config["ALLOWED_EXTENSIONS"]:
                message = f"{safe_name or 'A file'} was skipped: unsupported file type."
                errors.append(message)
                flash(message, "warning")
                continue
            uploaded.stream.seek(0, os.SEEK_END)
            size_bytes = uploaded.stream.tell()
            uploaded.stream.seek(0)
            if not size_bytes or size_bytes > current_app.config["MAX_UPLOAD_FILE_SIZE"]:
                message = f"{safe_name} was skipped: empty or larger than the upload limit."
                errors.append(message)
                flash(message, "warning")
                continue
            if not _validate_content(uploaded, extension):
                message = f"{safe_name} was skipped: its contents do not match the file type."
                errors.append(message)
                flash(message, "warning")
                continue
            stored_name = f"{uuid.uuid4().hex}.{extension}"
            upload_folder = Path(current_app.config["UPLOAD_FOLDER"])
            destination = upload_folder / stored_name
            try:
                upload_folder.mkdir(parents=True, exist_ok=True)
                uploaded.save(destination)
            except OSError:
                try:
                    destination.unlink(missing_ok=True)
                except OSError:
                    pass
                message = f"{safe_name} could not be saved. Check the upload folder and try again."
                errors.append(message)
                flash(message, "danger")
                continue
            document = Document(
                owner_id=current_user.id, original_name=safe_name[:255], stored_name=stored_name,
                extension=extension, size_bytes=size_bytes, mime_type="application/octet-stream",
            )
            db.session.add(document)
            try:
                db.session.flush()
                enqueue_document(document)
                db.session.commit()
            except SQLAlchemyError as error:
                db.session.rollback()
                destination.unlink(missing_ok=True)
                current_app.logger.warning("Document metadata save failed: %s", type(error).__name__)
                errors.append(f"{safe_name} could not be added to your library. Please try again.")
                flash(errors[-1], "danger")
                continue
            queued_documents.append({"id": document.id, "name": document.original_name, "status": document.status})
        if queued_documents:
            flash(f"Upload complete — Processing queued for {len(queued_documents)} document{'' if len(queued_documents) == 1 else 's'}.", "success")
        if request.headers.get("X-Requested-With") == "XMLHttpRequest" or request.accept_mimetypes.best == "application/json":
            status = 207 if errors and queued_documents else (400 if errors else 201)
            return jsonify({"uploaded": queued_documents, "errors": errors, "message": "Upload complete — Processing queued."}), status
        return redirect(url_for("documents.index"))
    documents = Document.query.filter_by(owner_id=current_user.id).order_by(Document.created_at.desc()).all()
    return render_template("documents/index.html", documents=documents)


@documents_bp.get("/<int:document_id>")
@login_required
def detail(document_id):
    document = _owned_document(document_id)
    return render_template("documents/detail.html", document=document)


@documents_bp.post("/<int:document_id>/reprocess")
@login_required
def reprocess(document_id):
    document = _owned_document(document_id)
    if document.status in {"queued", "processing", "extracting", "ocr_processing", "chunking", "generating_embeddings", "indexing"}:
        flash(f"{document.original_name} is already being processed.", "warning")
        return redirect(url_for("documents.detail", document_id=document.id))
    enqueue_document(document, retry=document.status == "failed")
    db.session.commit()
    flash(f"{document.original_name} was queued for processing.", "success")
    return redirect(url_for("documents.detail", document_id=document.id))


@documents_bp.get("/api/status")
@login_required
def api_status():
    documents = Document.query.filter_by(owner_id=current_user.id).order_by(Document.created_at.desc()).all()
    return jsonify([_serialize_status(document) for document in documents])


@documents_bp.post("/<int:document_id>/retry")
@login_required
def retry(document_id):
    document = _owned_document(document_id)
    if document.status != "failed":
        return jsonify({"error": "Only failed document processing can be retried."}), 409
    enqueue_document(document, retry=True)
    db.session.commit()
    return jsonify(_serialize_status(document)), 202


def _serialize_status(document):
    job = ProcessingJob.query.filter_by(document_id=document.id, owner_id=current_user.id).first()
    return {
        "id": document.id,
        "name": document.original_name,
        "status": document.status,
        "stage": document.processing_stage,
        "progress": document.progress,
        "error": document.error_message,
        "retry_count": document.retry_count,
        "job_status": job.status if job else None,
    }


@documents_bp.post("/<int:document_id>/delete")
@login_required
def delete(document_id):
    document = _owned_document(document_id)
    delete_document_vectors(document.owner_id, document.id)
    (Path(current_app.config["UPLOAD_FOLDER"]) / document.stored_name).unlink(missing_ok=True)
    db.session.delete(document)
    db.session.commit()
    flash("Document deleted.", "success")
    return redirect(url_for("documents.index"))
