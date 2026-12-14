from types import SimpleNamespace

from app.models import Document, DocumentChunk, KnowledgeSpace, User
from app.services.chunking_service import chunk_text
from app.services.rag_service import answer_question
from app.extensions import db


def test_chunking_normalizes_and_overlaps():
    chunks = chunk_text("First sentence. Second sentence. Third sentence.", max_chars=24, overlap=6)
    assert len(chunks) > 1
    assert all(chunk.strip() == chunk for chunk in chunks)
    assert chunks[0][-6:] in chunks[1]


def test_hybrid_retrieval_scopes_chunks_and_returns_sources(app, monkeypatch):
    from app.services import retrieval_service

    with app.app_context():
        owner = User(name="Reader", email="reader@example.com")
        owner.set_password("long-password-123")
        other = User(name="Other", email="other@example.com")
        other.set_password("long-password-123")
        db.session.add_all([owner, other])
        db.session.flush()
        space = KnowledgeSpace(owner_id=owner.id, name="Policies")
        doc = Document(owner_id=owner.id, original_name="policy.txt", stored_name="policy.txt", extension="txt", size_bytes=10, status="completed")
        foreign_doc = Document(owner_id=other.id, original_name="private.txt", stored_name="private.txt", extension="txt", size_bytes=10, status="completed")
        db.session.add_all([space, doc, foreign_doc])
        db.session.flush()
        space.documents.append(doc)
        local_chunk = DocumentChunk(document_id=doc.id, owner_id=owner.id, content="Retention policies require review every year.", chunk_index=0, page_number=2)
        foreign_chunk = DocumentChunk(document_id=foreign_doc.id, owner_id=other.id, content="Confidential unrelated policy details.", chunk_index=0)
        db.session.add_all([local_chunk, foreign_chunk])
        db.session.commit()
        monkeypatch.setattr(retrieval_service, "embed_texts", lambda texts: [[1.0, 0.0]])
        monkeypatch.setattr(retrieval_service, "search_document_vectors", lambda owner_id, document_id, vector, allowed: [(local_chunk.id, 0.9)] if document_id == doc.id else [])
        results = retrieval_service.retrieve("retention review", owner.id, space)
        assert results
        assert results[0]["document_name"] == "policy.txt"
        assert results[0]["page_number"] == 2
        assert all("private" not in result["document_name"] for result in results)
        monkeypatch.setattr(retrieval_service, "search_document_vectors", lambda *args: (_ for _ in ()).throw(OSError("corrupt index")))
        keyword_results = retrieval_service.retrieve("retention review", owner.id, space)
        assert keyword_results
        assert keyword_results[0]["document_name"] == "policy.txt"
        foreign_space = KnowledgeSpace(owner_id=other.id, name="Private")
        db.session.add(foreign_space)
        db.session.commit()
        assert retrieval_service.retrieve("retention review", owner.id, foreign_space) == []


def test_citation_generation_uses_retrieved_sources(app, monkeypatch):
    import app.services.rag_service as rag

    source = {
        "document_name": "brief.pdf", "page_number": 4, "source_ref": None,
        "content": "The pilot starts in April.", "hybrid_score": 0.8,
    }

    class Provider:
        def generate(self, prompt, question):
            assert "brief.pdf, page 4" in prompt
            assert question == "When does the pilot start?"
            return "The pilot starts in April [1]."

    monkeypatch.setattr(rag, "retrieve", lambda *args: [source.copy()])
    monkeypatch.setattr(rag, "get_provider", lambda: Provider())
    space = SimpleNamespace(owner_id=1, documents=[SimpleNamespace(owner_id=1, status="completed")])
    answer, sources = answer_question("When does the pilot start?", 1, space)
    assert answer.endswith("[1].")
    assert sources[0]["citation"] == "[1] brief.pdf, page 4"


def test_no_evidence_does_not_call_llm(monkeypatch):
    import app.services.rag_service as rag

    monkeypatch.setattr(rag, "retrieve", lambda *args: [])
    monkeypatch.setattr(rag, "get_provider", lambda: (_ for _ in ()).throw(AssertionError("provider should not run")))
    space = SimpleNamespace(owner_id=1, documents=[SimpleNamespace(owner_id=1, status="completed")])
    answer, sources = answer_question("Unknown?", 1, space)
    assert "could not find" in answer
    assert sources == []


def test_grounded_context_respects_character_budget_and_only_labels_retrieved_sources():
    from app.services.rag_service import build_grounded_context

    sources = [
        {"document_name": "brief.pdf", "page_number": 2, "source_ref": None, "content": "A" * 100, "chunk_id": 1},
        {"document_name": "notes.xlsx", "page_number": None, "source_ref": "Costs", "content": "B" * 100, "chunk_id": 2},
    ]
    prompt, selected = build_grounded_context(sources, character_budget=70)
    assert len(prompt) <= 70
    assert "[1] brief.pdf, page 2" in prompt
    assert len(selected) == 1
    assert selected[0]["citation"] == "[1] brief.pdf, page 2"
    assert selected[0]["chunk_id"] == 1