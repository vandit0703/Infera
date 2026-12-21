from app.extensions import db
from app.models import Conversation, Document, DocumentChunk, KnowledgeSpace, Message, MessageSource, User


def _login(client, app, email):
    with app.app_context():
        user = User.query.filter_by(email=email).first()
        if user is None:
            user = User(name="Chat tester", email=email)
            user.set_password("long-password-123")
            db.session.add(user)
            db.session.commit()
        user_id = user.id
    response = client.post("/auth/login", data={"email": email, "password": "long-password-123"}, follow_redirects=True)
    assert response.status_code == 200
    return user_id


def _space(app, owner_id, name="Research"):
    with app.app_context():
        space = KnowledgeSpace(owner_id=owner_id, name=name)
        db.session.add(space)
        db.session.commit()
        return space.id


def test_conversation_api_crud_and_ownership(client, app):
    owner_id = _login(client, app, "chat-owner@example.com")
    space_id = _space(app, owner_id)

    created = client.post("/chat/api/conversations", json={"knowledge_space_id": space_id})
    assert created.status_code == 201
    conversation_id = created.json["id"]
    assert created.json["knowledge_space_name"] == "Research"
    assert client.get("/chat/api/conversations").json[0]["id"] == conversation_id
    assert client.get(f"/chat/api/conversations/{conversation_id}/messages").json == []

    renamed = client.patch(f"/chat/api/conversations/{conversation_id}", json={"title": "Quarterly review"})
    assert renamed.status_code == 200
    assert renamed.json["title"] == "Quarterly review"
    assert client.patch(f"/chat/api/conversations/{conversation_id}", json={"title": " "}).status_code == 400

    assert client.delete(f"/chat/api/conversations/{conversation_id}").json == {"deleted": True, "id": conversation_id}
    with app.app_context():
        assert db.session.get(Conversation, conversation_id) is None

    second_space_id = _space(app, owner_id, name="Notes")
    second = client.post("/chat/api/conversations", json={"knowledge_space_id": second_space_id})
    other_id = second.json["id"]
    client.post("/auth/logout")
    _login(client, app, "chat-other@example.com")
    assert client.get(f"/chat/api/conversations/{other_id}").status_code == 404
    assert client.get(f"/chat/api/conversations/{other_id}/messages").status_code == 404
    assert client.patch(f"/chat/api/conversations/{other_id}", json={"title": "stolen"}).status_code == 404
    assert client.delete(f"/chat/api/conversations/{other_id}").status_code == 404
    assert client.post(f"/chat/api/conversations/{other_id}/messages", json={"question": "secret?"}).status_code == 404


def test_unauthenticated_chat_api_returns_json_401(client):
    response = client.get("/chat/api/conversations")
    assert response.status_code == 401
    assert response.json["error"] == "Authentication is required to use chat."


def test_chat_json_mutations_require_csrf_header(client, app):
    owner_id = _login(client, app, "csrf-chat@example.com")
    space_id = _space(app, owner_id)
    app.config["WTF_CSRF_ENABLED"] = True
    page = client.get("/chat/")
    token_start = page.data.index(b'<meta name="csrf-token" content="') + len(b'<meta name="csrf-token" content="')
    token = page.data[token_start:page.data.index(b'"', token_start)].decode()
    assert client.post("/chat/api/conversations", json={"knowledge_space_id": space_id}).status_code == 400
    response = client.post("/chat/api/conversations", json={"knowledge_space_id": space_id}, headers={"X-CSRFToken": token})
    assert response.status_code == 201


def test_chat_message_rejects_mismatched_selected_space(client, app):
    owner_id = _login(client, app, "space-mismatch@example.com")
    space_id = _space(app, owner_id, name="First")
    other_space_id = _space(app, owner_id, name="Second")
    conversation_id = client.post("/chat/api/conversations", json={"knowledge_space_id": space_id}).json["id"]

    response = client.post(
        f"/chat/api/conversations/{conversation_id}/messages",
        json={"question": "Which space?", "knowledge_space_id": other_space_id},
    )

    assert response.status_code == 409
    assert "does not match" in response.json["error"]


def test_conversation_creation_rejects_foreign_or_missing_space(client, app):
    owner_id = _login(client, app, "space-owner@example.com")
    space_id = _space(app, owner_id)
    client.post("/auth/logout")
    _login(client, app, "space-other@example.com")
    assert client.post("/chat/api/conversations", json={"knowledge_space_id": space_id}).status_code == 404
    assert client.post("/chat/api/conversations", json={}).status_code == 400


def test_chat_saves_messages_and_normalized_citations(client, app, monkeypatch):
    owner_id = _login(client, app, "message-owner@example.com")
    space_id = _space(app, owner_id)
    with app.app_context():
        owner = db.session.get(User, owner_id)
        space = db.session.get(KnowledgeSpace, space_id)
        document = Document(owner_id=owner.id, original_name="policy.pdf", stored_name="policy.pdf", extension="pdf", size_bytes=20, status="completed")
        db.session.add(document)
        db.session.flush()
        chunk = DocumentChunk(document_id=document.id, owner_id=owner.id, content="Annual review is required.", chunk_index=0, page_number=3)
        db.session.add(chunk)
        db.session.flush()
        space.documents.append(document)
        db.session.commit()
        document_id, chunk_id = document.id, chunk.id

    source = {
        "document_id": document_id,
        "chunk_id": chunk_id,
        "document_name": "invented.pdf",
        "page_number": 99,
        "source_ref": "invented-sheet",
        "content": "untrusted input",
        "source_excerpt": "untrusted input",
        "relevance_score": 0.91,
        "citation": "[1] policy.pdf, page 3",
    }
    monkeypatch.setattr("app.routes.chat.answer_question", lambda *args: ("Annual review is required [1]. Unsupported [99].", [source]))
    created = client.post("/chat/api/conversations", json={"knowledge_space_id": space_id})
    conversation_id = created.json["id"]
    response = client.post(f"/chat/api/conversations/{conversation_id}/messages", json={"question": "When is review required?"})

    assert response.status_code == 200
    assert response.json["conversation"]["title"] == "When is review required?"
    assert response.json["user_message"]["content"] == "When is review required?"
    assistant = response.json["assistant_message"]
    assert "[1]" in assistant["content"]
    assert "[99]" not in assistant["content"]
    assert assistant["created_at"].endswith("+00:00")
    assert assistant["sources"][0]["url"] == f"/documents/{document_id}#chunk-{chunk_id}"
    assert assistant["sources"][0]["page_number"] == 3
    assert assistant["sources"][0]["document_name"] == "policy.pdf"
    assert assistant["sources"][0]["excerpt"] == "Annual review is required."
    rendered = client.get(f"/chat/?conversation={conversation_id}")
    assert rendered.status_code == 200
    assert b'SOURCES' not in rendered.data
    assert b'Annual review is required.' not in rendered.data
    assert b'Relevance' not in rendered.data
    assert b'policy.pdf' not in rendered.data
    assert f'href="/documents/{document_id}#chunk-{chunk_id}"'.encode() not in rendered.data
    assert b'class="inline-citation" href=' not in rendered.data
    assert b'Annual review is required . Unsupported .' in rendered.data
    with app.app_context():
        assert Message.query.filter_by(conversation_id=conversation_id).count() == 2
        saved_source = MessageSource.query.one()
        assert saved_source.document_id == document_id
        assert saved_source.chunk_id == chunk_id
        assert saved_source.page_number == 3
        history = client.get(f"/chat/api/conversations/{conversation_id}/messages")
        assert len(history.json) == 2
        assert history.json[1]["sources"][0]["document_name"] == "policy.pdf"


def test_chat_sse_streams_stages_and_deltas_then_persists_citations(client, app, monkeypatch):
    owner_id = _login(client, app, "stream-owner@example.com")
    space_id = _space(app, owner_id)
    with app.app_context():
        owner = db.session.get(User, owner_id)
        space = db.session.get(KnowledgeSpace, space_id)
        document = Document(owner_id=owner.id, original_name="stream.txt", stored_name="stream.txt", extension="txt", size_bytes=4, status="completed")
        db.session.add(document)
        db.session.flush()
        chunk = DocumentChunk(document_id=document.id, owner_id=owner.id, content="The release is in May.", chunk_index=0, page_number=1)
        db.session.add(chunk)
        db.session.flush()
        space.documents.append(document)
        db.session.commit()
        document_id, chunk_id = document.id, chunk.id

    monkeypatch.setattr("app.routes.chat.retrieve", lambda *args: [{
        "document_id": document_id, "chunk_id": chunk_id, "document_name": "stream.txt",
        "content": "The release is in May.", "page_number": 1, "source_ref": None,
        "relevance_score": 0.9,
    }])

    class Provider:
        def generate_stream(self, prompt, question):
            assert "The release is in May." in prompt
            assert question == "When is it?"
            yield "The release is "
            yield "in May [1]."

    monkeypatch.setattr("app.routes.chat.get_provider", Provider)
    conversation_id = client.post("/chat/api/conversations", json={"knowledge_space_id": space_id}).json["id"]
    response = client.post(
        f"/chat/api/conversations/{conversation_id}/messages",
        json={"question": "When is it?"},
        headers={"Accept": "text/event-stream"},
    )
    body = response.get_data(as_text=True)
    assert response.mimetype == "text/event-stream"
    assert "event: stage" in body and "Searching your documents" in body
    assert 'event: token\ndata: {"text": "The release is "}' in body
    assert "event: complete" in body
    assert f"/documents/{document_id}#chunk-{chunk_id}" in body
    with app.app_context():
        messages = Message.query.filter_by(conversation_id=conversation_id).order_by(Message.id).all()
        assert [message.role for message in messages] == ["user", "assistant"]
        assert messages[1].content == "The release is in May [1]."
        assert MessageSource.query.one().page_number == 1


def test_chat_sse_accepts_consecutive_questions_in_one_conversation(client, app):
    owner_id = _login(client, app, "consecutive-stream@example.com")
    space_id = _space(app, owner_id)
    conversation_id = client.post("/chat/api/conversations", json={"knowledge_space_id": space_id}).json["id"]
    endpoint = f"/chat/api/conversations/{conversation_id}/messages"

    for question in ("First question", "Second question"):
        response = client.post(
            endpoint,
            json={"question": question},
            headers={"Accept": "text/event-stream"},
        )
        body = response.get_data(as_text=True)
        assert response.status_code == 200
        assert "event: accepted" in body
        assert "event: complete" in body
        assert question in body

    with app.app_context():
        messages = Message.query.filter_by(conversation_id=conversation_id).order_by(Message.id).all()
        assert [(message.role, message.content) for message in messages] == [
            ("user", "First question"),
            ("assistant", "There are no indexed documents in this knowledge space yet."),
            ("user", "Second question"),
            ("assistant", "There are no indexed documents in this knowledge space yet."),
        ]


def test_chat_retry_reuses_persisted_question_without_duplicating_it(client, app, monkeypatch):
    from app.services.llm_service import LLMError

    owner_id = _login(client, app, "retry-chat@example.com")
    space_id = _space(app, owner_id)
    conversation_id = client.post("/chat/api/conversations", json={"knowledge_space_id": space_id}).json["id"]
    calls = {"count": 0}

    def answer(question, owner, space):
        calls["count"] += 1
        if calls["count"] == 1:
            raise LLMError("Temporary provider failure", 502)
        return "The answer is ready.", []

    monkeypatch.setattr("app.routes.chat.answer_question", answer)
    endpoint = f"/chat/api/conversations/{conversation_id}/messages"
    first = client.post(endpoint, json={"question": "Retry this question"})
    assert first.status_code == 502
    user_message_id = first.json["user_message"]["id"]
    retry = client.post(endpoint, json={"question": "Retry this question", "retry_user_message_id": user_message_id})
    assert retry.status_code == 200
    assert retry.json["assistant_message"]["content"] == "The answer is ready."
    with app.app_context():
        assert Message.query.filter_by(conversation_id=conversation_id, role="user").count() == 1
        assert Message.query.filter_by(conversation_id=conversation_id, role="assistant").count() == 1


def test_chat_stream_retry_reuses_question_without_duplicate_messages(client, app, monkeypatch):
    from app.services.llm_service import LLMError

    owner_id = _login(client, app, "stream-retry@example.com")
    space_id = _space(app, owner_id)
    with app.app_context():
        space = db.session.get(KnowledgeSpace, space_id)
        document = Document(owner_id=owner_id, original_name="retry.txt", stored_name="retry.txt", extension="txt", size_bytes=4, status="completed")
        db.session.add(document)
        db.session.flush()
        chunk = DocumentChunk(document_id=document.id, owner_id=owner_id, content="Retry evidence.", chunk_index=0)
        db.session.add(chunk)
        db.session.flush()
        space.documents.append(document)
        db.session.commit()
        document_id, chunk_id = document.id, chunk.id

    conversation_id = client.post("/chat/api/conversations", json={"knowledge_space_id": space_id}).json["id"]
    endpoint = f"/chat/api/conversations/{conversation_id}/messages"
    calls = {"count": 0}

    monkeypatch.setattr("app.routes.chat.retrieve", lambda *args: [{
        "document_id": document_id,
        "chunk_id": chunk_id,
        "document_name": "retry.txt",
        "content": "Retry evidence.",
        "page_number": None,
        "source_ref": None,
        "relevance_score": 1.0,
    }])

    class Provider:
        def generate_stream(self, prompt, question):
            calls["count"] += 1
            if calls["count"] == 1:
                yield "Partial "
                raise LLMError("Temporary provider failure", 502)
            yield "Completed answer"

    monkeypatch.setattr("app.routes.chat.get_provider", Provider)
    first = client.post(
        endpoint,
        json={"question": "Retry streamed answer"},
        headers={"Accept": "text/event-stream"},
    )
    assert "event: error" in first.get_data(as_text=True)
    user_message_id = first.json if first.is_json else None
    with app.app_context():
        user_message = Message.query.filter_by(conversation_id=conversation_id, role="user").one()
        user_message_id = user_message.id

    retry = client.post(
        endpoint,
        json={"question": "Retry streamed answer", "retry_user_message_id": user_message_id},
        headers={"Accept": "text/event-stream"},
    )
    assert "event: complete" in retry.get_data(as_text=True)
    with app.app_context():
        assert Message.query.filter_by(conversation_id=conversation_id, role="user").count() == 1
        assert Message.query.filter_by(conversation_id=conversation_id, role="assistant").count() == 1
        assert Message.query.filter_by(conversation_id=conversation_id, role="assistant").one().content == "Completed answer"


def test_chat_validates_question_and_saves_empty_space_fallback(client, app):
    owner_id = _login(client, app, "empty-space@example.com")
    space_id = _space(app, owner_id)
    conversation_id = client.post("/chat/api/conversations", json={"knowledge_space_id": space_id}).json["id"]
    endpoint = f"/chat/api/conversations/{conversation_id}/messages"
    assert client.post(endpoint, json={"question": " "}).status_code == 400
    app.config["MAX_CHAT_QUESTION_LENGTH"] = 3
    assert client.post(endpoint, json={"question": "four"}).status_code == 413
    app.config["MAX_CHAT_QUESTION_LENGTH"] = 4000

    response = client.post(endpoint, json={"question": "What is here?"})
    assert response.status_code == 200
    assert "no indexed documents" in response.json["assistant_message"]["content"].lower()
    assert response.json["assistant_message"]["sources"] == []


def test_missing_groq_key_returns_safe_error_and_preserves_question(client, app, monkeypatch):
    owner_id = _login(client, app, "missing-key@example.com")
    space_id = _space(app, owner_id)
    conversation_id = client.post("/chat/api/conversations", json={"knowledge_space_id": space_id}).json["id"]
    app.config["GROQ_API_KEY"] = ""
    monkeypatch.setattr("app.routes.chat.answer_question", lambda *args: __import__("app.services.llm_service", fromlist=["GroqProvider"]).GroqProvider().generate("context", "question"))

    response = client.post(f"/chat/api/conversations/{conversation_id}/messages", json={"question": "Preserve this question"})
    assert response.status_code == 503
    assert "GROQ_API_KEY" in response.json["error"]
    assert response.json["user_message"]["content"] == "Preserve this question"
    with app.app_context():
        assert Message.query.filter_by(conversation_id=conversation_id, role="user").count() == 1
