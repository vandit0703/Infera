import json
import re
from datetime import datetime, timezone

from flask import Blueprint, Response, current_app, flash, jsonify, redirect, render_template, request, stream_with_context, url_for
from flask_login import current_user, login_required
from sqlalchemy.exc import SQLAlchemyError

from app.extensions import db
from app.models import Conversation, Document, DocumentChunk, KnowledgeSpace, Message, MessageSource
from app.services.llm_service import LLMError, supports_history
from app.services.rag_service import answer_question, build_grounded_context
from app.services.retrieval_service import retrieve
from app.services.llm_service import get_provider

chat_bp = Blueprint("chat", __name__, url_prefix="/chat")


def _owned_conversation(conversation_id, owner_id=None):
    if owner_id is None:
        owner_id = current_user.id

    conversation = Conversation.query.filter_by(
        id=conversation_id,
        owner_id=owner_id
    ).first()

    if conversation is None:
        from flask import abort
        abort(404)

    return conversation


def _utc_iso(value):
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    else:
        value = value.astimezone(timezone.utc)
    return value.isoformat()


def _serialize_source(source):
    document_id = source.document_id
    chunk_id = source.chunk_id
    target = url_for("documents.detail", document_id=document_id)
    if chunk_id is not None:
        target = f"{target}#chunk-{chunk_id}"
    return {
        "id": source.id,
        "document_id": document_id,
        "chunk_id": chunk_id,
        "document_name": source.document.original_name if source.document else "Document",
        "page_number": source.page_number,
        "sheet_name": source.sheet_name,
        "excerpt": source.source_excerpt,
        "relevance_score": source.relevance_score,
        "url": target,
    }


def _message_sources(message):
    if message.sources:
        try:
            stored_sources = json.loads(message.sources_json or "[]")
        except (TypeError, ValueError):
            stored_sources = []
        return [
            {
                **_serialize_source(source),
                "citation_label": stored_sources[index].get("citation_label", str(index + 1))
                if index < len(stored_sources) else str(index + 1),
            }
            for index, source in enumerate(message.sources)
        ]
    try:
        legacy_sources = json.loads(message.sources_json or "[]")
    except (TypeError, ValueError):
        return []
    return [
        {
            "document_id": source.get("document_id"),
            "chunk_id": source.get("chunk_id"),
            "document_name": source.get("document_name", "Document"),
            "page_number": source.get("page_number"),
            "sheet_name": source.get("sheet_name") or source.get("source_ref"),
            "excerpt": source.get("source_excerpt") or source.get("content", ""),
            "relevance_score": source.get("relevance_score", source.get("hybrid_score", 0)),
            "url": url_for("documents.detail", document_id=source["document_id"]) if source.get("document_id") else None,
            "citation_label": source.get("citation_label", str(index + 1)),
        }
        for index, source in enumerate(legacy_sources)
        if isinstance(source, dict)
    ]


def _serialize_message(message):
    return {
        "id": message.id,
        "role": message.role,
        "content": message.content,
        "created_at": _utc_iso(message.created_at),
        "sources": _message_sources(message),
    }


def _citation_segments(content, sources):
    content = re.sub(r"(?im)^\s*source\s*:\s*.*(?:\n|$)", "", content)
    labels = {source.get("citation_label"): source.get("url") for source in sources if source.get("url")}
    segments = []
    cursor = 0
    for match in re.finditer(r"\[(\d+)\]", content):
        if match.start() > cursor:
            segments.append({"text": content[cursor:match.start()], "url": None})
        label = match.group(1)
        segments.append({"text": match.group(0), "url": labels.get(label), "citation": True})
        cursor = match.end()
    if cursor < len(content):
        segments.append({"text": content[cursor:], "url": None})
    return segments or [{"text": content, "url": None}]


def _serialize_conversation(conversation, include_messages=True):
    value = {
        "id": conversation.id,
        "title": conversation.title,
        "knowledge_space_id": conversation.knowledge_space_id,
        "knowledge_space_name": conversation.knowledge_space.name if conversation.knowledge_space else None,
        "created_at": _utc_iso(conversation.created_at),
        "updated_at": _utc_iso(conversation.updated_at),
    }
    if include_messages:
        value["messages"] = [_serialize_message(message) for message in conversation.messages]
    return value


def _json_error(message, status):
    return jsonify({"error": message}), status


@chat_bp.before_request
def require_json_api_authentication():
    if request.endpoint and request.endpoint.startswith("chat.api_") and not current_user.is_authenticated:
        return _json_error("Authentication is required to use chat.", 401)


def _get_or_create_user_message(conversation, question, retry_user_message_id=None):
    if retry_user_message_id is not None:
        user_message = Message.query.join(Conversation).filter(
            Message.id == retry_user_message_id,
            Message.conversation_id == conversation.id,
            Message.role == "user",
            Conversation.owner_id == current_user.id,
        ).first()
        if user_message is None or user_message.content != question:
            raise LLMError("The message to retry is unavailable. Reload the conversation and try again.", 404)
        later_assistant = Message.query.filter(
            Message.conversation_id == conversation.id,
            Message.role == "assistant",
            Message.id > user_message.id,
        ).first()
        if later_assistant:
            raise LLMError("This question already has a saved answer. Reload the conversation.", 409)
        return user_message
    user_message = Message(conversation_id=conversation.id, role="user", content=question)
    db.session.add(user_message)
    if conversation.title == "New conversation":
        conversation.title = question[:77].rstrip() + ("..." if len(question) > 80 else "")
    conversation.updated_at = datetime.now(timezone.utc)
    db.session.commit()
    return user_message


def _conversation_history(conversation, exclude_message_id=None):
    budget = max(0, current_app.config.get("LLM_HISTORY_CHAR_BUDGET", 4000))
    history = []
    for message in reversed(conversation.messages):
        if budget <= 0:
            break
        if message.id == exclude_message_id or message.role not in {"user", "assistant"}:
            continue
        content = (message.content or "").strip()
        if not content:
            continue
        if len(content) > budget:
            content = content[-budget:].strip()
        if not content:
            break
        history.append({"role": message.role, "content": content})
        budget -= len(content)
        if budget <= 0:
            break
    history.reverse()
    return history


def _persist_assistant_answer(conversation, answer, sources, owner_id):
    assistant_message = Message(conversation_id=conversation.id, role="assistant", content=answer, sources_json="[]")
    db.session.add(assistant_message)
    db.session.flush()
    allowed_document_ids = {
        document.id for document in conversation.knowledge_space.documents
        if document.owner_id == owner_id
    }
    persisted_sources = []
    for source in sources:
        try:
            document_id = int(source["document_id"])
            chunk_id = int(source["chunk_id"])
        except (KeyError, TypeError, ValueError):
            continue
        if document_id not in allowed_document_ids:
            continue
        chunk = (
            DocumentChunk.query.join(Document)
            .filter(
                DocumentChunk.id == chunk_id,
                DocumentChunk.document_id == document_id,
                DocumentChunk.owner_id == owner_id,
                Document.owner_id == owner_id,
                Document.status == "completed",
            )
            .first()
        )
        if chunk is None:
            continue
        excerpt = source.get("source_excerpt")
        if not isinstance(excerpt, str) or not excerpt.strip() or excerpt not in chunk.content:
            excerpt = chunk.content[:1200]
        try:
            relevance_score = float(source.get("relevance_score", source.get("hybrid_score", 0)))
        except (TypeError, ValueError):
            relevance_score = 0.0
        safe_source = {
            "document_id": document_id,
            "chunk_id": chunk_id,
            "document_name": chunk.document.original_name,
            "page_number": chunk.page_number,
            "source_ref": chunk.source_ref,
            "source_excerpt": excerpt,
            "relevance_score": relevance_score,
            "citation_label": str(source.get("citation_id") or len(persisted_sources) + 1),
        }
        persisted_sources.append(safe_source)
        db.session.add(MessageSource(
            message_id=assistant_message.id,
            document_id=document_id,
            chunk_id=chunk_id,
            page_number=chunk.page_number,
            sheet_name=chunk.source_ref,
            source_excerpt=excerpt,
            relevance_score=relevance_score,
        ))
    allowed_labels = {source["citation_label"] for source in persisted_sources}
    assistant_message.content = re.sub(
        r"\[(\d+)\]",
        lambda match: match.group(0) if match.group(1) in allowed_labels else "",
        assistant_message.content,
    )
    if not assistant_message.content.strip():
        assistant_message.content = "I could not produce a supported answer from the selected documents."
    assistant_message.sources_json = json.dumps(persisted_sources)
    conversation.updated_at = datetime.now(timezone.utc)
    db.session.commit()
    return assistant_message


def _answer_and_save(conversation, question, retry_user_message_id=None):
    owner_id = current_user.id

    user_message = _get_or_create_user_message(
        conversation,
        question,
        retry_user_message_id
    )

    if conversation.knowledge_space is None or conversation.knowledge_space.owner_id != owner_id:
        raise LLMError(
            "This conversation's knowledge space is no longer available.",
            status_code=409
        )

    history = _conversation_history(conversation, user_message.id)
    if supports_history(answer_question):
        answer, sources = answer_question(
            question,
            owner_id,
            conversation.knowledge_space,
            history=history,
        )
    else:
        answer, sources = answer_question(
            question,
            owner_id,
            conversation.knowledge_space,
        )

    assistant_message = _persist_assistant_answer(
        conversation,
        answer,
        sources,
        owner_id
    )

    return user_message, assistant_message


def _sse(event, payload):
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")


def _stream_chat_response(conversation_id, question, user_id, user_message_id):
    @stream_with_context
    
    def generate():
        try:
            conversation = _owned_conversation(
                conversation_id,
                owner_id=user_id
            )

            saved_user = db.session.get(Message, user_message_id)

            if saved_user is None:
                yield _sse("error", {"error": "User message not found."})
                return

            yield _sse("accepted", {
                "user_message": _serialize_message(saved_user)
            })

            yield _sse("stage", {
                "stage": "Understanding your question"
            })

            space = conversation.knowledge_space

            if space is None or space.owner_id != user_id:
                raise LLMError(
                    "This conversation's knowledge space is no longer available.",
                    409
                )

            completed = [
                document for document in space.documents
                if document.owner_id == user_id
                and document.status == "completed"
            ]

            if not completed:
                active = any(
                    document.owner_id == user_id
                    and document.status in {
                        "queued", "processing", "extracting",
                        "ocr_processing", "chunking",
                        "generating_embeddings", "indexing"
                    }
                    for document in space.documents
                )

                answer = (
                    "Documents in this knowledge space are still being processed and are not ready to search yet."
                    if active
                    else "There are no indexed documents in this knowledge space yet."
                )
                sources = []

            else:
                yield _sse("stage", {
                    "stage": "Searching your documents"
                })

                sources = retrieve(question, user_id, space)

                yield _sse("stage", {
                    "stage": "Finding relevant information"
                })

                if not sources:
                    answer = "I could not find an answer in the uploaded documents."
                    sources = []

                else:
                    yield _sse("stage", {
                        "stage": "Preparing document context"
                    })

                    prompt, sources = build_grounded_context(
                        sources,
                        current_app.config.get(
                            "RAG_CONTEXT_CHAR_BUDGET", 12000
                        )
                    )

                    if not sources:
                        answer = "I could not find an answer in the uploaded documents."

                    else:
                        yield _sse("stage", {
                            "stage": "Generating your answer with Groq"
                        })

                        provider = get_provider()
                        pieces = []
                        history = _conversation_history(
                            conversation,
                            saved_user.id,
                        )

                        if hasattr(provider, "generate_stream"):
                            if supports_history(provider.generate_stream):
                                deltas = provider.generate_stream(
                                    prompt,
                                    question,
                                    history=history,
                                )
                            else:
                                deltas = provider.generate_stream(prompt, question)
                        elif supports_history(provider.generate):
                            deltas = [provider.generate(prompt, question, history=history)]
                        else:
                            deltas = [provider.generate(prompt, question)]

                        for delta in deltas:
                            pieces.append(delta)
                            yield _sse("token", {"text": delta})

                        answer = "".join(pieces).strip()

                        if not answer:
                            raise LLMError(
                                "Groq returned an empty response.", 502
                            )

            yield _sse("stage", {
                "stage": "Preparing source citations"
            })

            assistant_message = _persist_assistant_answer(
                conversation,
                answer,
                sources,
                user_id
            )

            saved_user = db.session.get(Message, user_message_id)

            yield _sse("complete", {
                "conversation": _serialize_conversation(
                    conversation,
                    include_messages=False
                ),
                "user_message": _serialize_message(saved_user),
                "assistant_message": _serialize_message(assistant_message),
            })

            yield _sse("stage", {
                "stage": "Answer completed"
            })

        except LLMError as error:
            db.session.rollback()

            current_app.logger.exception(
                "Streaming chat generation failed for conversation %s",
                conversation_id
            )

            saved_user = db.session.get(Message, user_message_id)

            yield _sse("error", {
                "error": str(error),
                "user_message": (
                    _serialize_message(saved_user) if saved_user else None
                )
            })

        except SQLAlchemyError:
            db.session.rollback()

            current_app.logger.exception(
                "Streaming chat database operation failed for conversation %s",
                conversation_id
            )

            yield _sse("error", {
                "error": "Your answer could not be saved. Please retry this question.",
                "user_message": None
            })

        except Exception:
            db.session.rollback()

            current_app.logger.exception(
                "Streaming chat failed for conversation %s",
                conversation_id
            )

            yield _sse("error", {
                "error": "The answer could not be generated. Please retry.",
                "user_message": None
            })

    return Response(generate(), content_type="text/event-stream; charset=utf-8", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@chat_bp.get("/")
@login_required
def index():
    conversations = Conversation.query.filter_by(owner_id=current_user.id).order_by(Conversation.updated_at.desc()).all()
    spaces = KnowledgeSpace.query.filter_by(owner_id=current_user.id).order_by(KnowledgeSpace.name).all()
    selected_id = request.args.get("conversation", type=int)
    conversation = _owned_conversation(selected_id) if selected_id else (conversations[0] if conversations else None)
    message_views = []
    if conversation:
        for message in conversation.messages:
            sources = _message_sources(message)
            message_views.append((message, sources, _citation_segments(message.content, sources), _utc_iso(message.created_at)))
    return render_template("chat/index.html", conversations=conversations, spaces=spaces, conversation=conversation, message_views=message_views)


@chat_bp.get("/api/conversations")
@login_required
def api_list_conversations():
    conversations = Conversation.query.filter_by(owner_id=current_user.id).order_by(Conversation.updated_at.desc()).all()
    return jsonify([_serialize_conversation(conversation, include_messages=False) for conversation in conversations])


@chat_bp.post("/api/conversations")
@login_required
def api_create_conversation():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _json_error("A JSON object is required.", 400)
    raw_space_id = payload.get("knowledge_space_id")
    if isinstance(raw_space_id, bool):
        return _json_error("Choose a knowledge space to start a conversation.", 400)
    try:
        space_id = int(raw_space_id)
    except (TypeError, ValueError):
        return _json_error("Choose a knowledge space to start a conversation.", 400)
    space = KnowledgeSpace.query.filter_by(id=space_id, owner_id=current_user.id).first()
    if space is None:
        return _json_error("That knowledge space was not found.", 404)
    conversation = Conversation(owner_id=current_user.id, knowledge_space=space)
    db.session.add(conversation)
    db.session.commit()
    return jsonify(_serialize_conversation(conversation)), 201


@chat_bp.get("/api/conversations/<int:conversation_id>")
@login_required
def api_get_conversation(conversation_id):
    return jsonify(_serialize_conversation(_owned_conversation(conversation_id)))


@chat_bp.get("/api/conversations/<int:conversation_id>/messages")
@login_required
def api_get_messages(conversation_id):
    conversation = _owned_conversation(conversation_id)
    return jsonify([_serialize_message(message) for message in conversation.messages])


@chat_bp.patch("/api/conversations/<int:conversation_id>")
@login_required
def api_rename_conversation(conversation_id):
    conversation = _owned_conversation(conversation_id)
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _json_error("A JSON object is required.", 400)
    title = payload.get("title")
    if not isinstance(title, str) or not title.strip() or len(title.strip()) > 180:
        return _json_error("Conversation title must contain 1 to 180 characters.", 400)
    conversation.title = title.strip()
    conversation.updated_at = datetime.now(timezone.utc)
    db.session.commit()
    return jsonify(_serialize_conversation(conversation, include_messages=False))


@chat_bp.delete("/api/conversations/<int:conversation_id>")
@login_required
def api_delete_conversation(conversation_id):
    conversation = _owned_conversation(conversation_id)
    db.session.delete(conversation)
    db.session.commit()
    return jsonify({"deleted": True, "id": conversation_id})


@chat_bp.post("/api/conversations/<int:conversation_id>/messages")
@login_required
def api_send_message(conversation_id):
    conversation = _owned_conversation(conversation_id)
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _json_error("A JSON object is required.", 400)
    question = payload.get("question")
    maximum = current_app.config.get("MAX_CHAT_QUESTION_LENGTH", 4000)
    if not isinstance(question, str) or not question.strip():
        return _json_error("Enter a question before sending.", 400)
    raw_space_id = payload.get("knowledge_space_id")
    if raw_space_id is not None:
        if isinstance(raw_space_id, bool):
            return _json_error("The selected knowledge space is invalid.", 400)
        try:
            selected_space_id = int(raw_space_id)
        except (TypeError, ValueError):
            return _json_error("The selected knowledge space is invalid.", 400)
        if selected_space_id != conversation.knowledge_space_id:
            return _json_error("The selected knowledge space does not match this conversation.", 409)
    question = question.strip()
    if len(question) > maximum:
        return _json_error(f"Questions must be {maximum} characters or fewer.", 413)
    retry_id = payload.get("retry_user_message_id")
    if retry_id is not None:
        if isinstance(retry_id, bool) or not isinstance(retry_id, int):
            return _json_error("The message to retry is invalid.", 400)
    
    if "text/event-stream" in request.headers.get("Accept", ""):
        try:
            # Capture primitive IDs before starting the stream
            user_id = current_user.id
            conversation_id_value = conversation.id

            user_message = _get_or_create_user_message(
                conversation,
                question,
                retry_id
            )
            user_message_id = user_message.id

        except LLMError as error:
            persisted = db.session.get(Message, retry_id) if retry_id else None
            return jsonify({
                "error": str(error),
                "user_message": _serialize_message(persisted) if persisted else None
            }), error.status_code

        return _stream_chat_response(
            conversation_id_value,
            question,
            user_id,
            user_message_id
        )

    try:
        _user_message, assistant_message = _answer_and_save(conversation, question, retry_id)
    except LLMError as error:
        db.session.rollback()
        persisted_question = Message.query.filter_by(conversation_id=conversation.id, role="user").order_by(Message.id.desc()).first()
        return jsonify({"error": str(error), "user_message": _serialize_message(persisted_question) if persisted_question else None}), error.status_code
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.warning("Chat database operation failed for conversation %s", conversation_id)
        return _json_error("Your message could not be saved. Please try again.", 500)
    except Exception as error:
        db.session.rollback()
        current_app.logger.warning("Chat request failed for conversation %s: %s", conversation_id, type(error).__name__)
        return _json_error("The answer could not be generated. Please try again.", 500)
    return jsonify({
        "conversation": _serialize_conversation(conversation, include_messages=False),
        "user_message": _serialize_message(_user_message),
        "assistant_message": _serialize_message(assistant_message),
    })


@chat_bp.post("/new")
@login_required
def new():
    space_id = request.form.get("knowledge_space_id", type=int)
    space = KnowledgeSpace.query.filter_by(id=space_id, owner_id=current_user.id).first() if space_id else None
    if space is None:
        flash("Choose one of your knowledge spaces.", "danger")
        return redirect(url_for("chat.index"))
    conversation = Conversation(owner_id=current_user.id, knowledge_space=space)
    db.session.add(conversation)
    db.session.commit()
    return redirect(url_for("chat.index", conversation=conversation.id))


@chat_bp.post("/<int:conversation_id>/message")
@login_required
def message(conversation_id):
    conversation = _owned_conversation(conversation_id)
    question = request.form.get("question", "").strip()
    if not question:
        flash("Write a question before sending.", "warning")
        return redirect(url_for("chat.index", conversation=conversation.id))
    maximum = current_app.config.get("MAX_CHAT_QUESTION_LENGTH", 4000)
    if len(question) > maximum:
        flash(f"Questions must be {maximum} characters or fewer.", "warning")
        return redirect(url_for("chat.index", conversation=conversation.id))
    try:
        _answer_and_save(conversation, question)
    except LLMError as error:
        db.session.rollback()
        flash(str(error), "warning")
    except Exception as error:
        db.session.rollback()
        current_app.logger.warning("Chat request failed for conversation %s: %s", conversation.id, type(error).__name__)
    return redirect(url_for("chat.index", conversation=conversation.id) + "#latest")


@chat_bp.post("/<int:conversation_id>/delete")
@login_required
def delete(conversation_id):
    conversation = _owned_conversation(conversation_id)
    db.session.delete(conversation)
    db.session.commit()
    flash("Conversation deleted.", "success")
    return redirect(url_for("chat.index"))
