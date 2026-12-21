import re

from flask import current_app, has_app_context

from app.models import Document, DocumentChunk
from app.services.embedding_service import embed_texts
from app.services.reranking_service import rerank
from app.services.vector_service import search_document_vectors


def retrieve(query, owner_id, knowledge_space):
    """Rank eligible chunks with 55% normalized FAISS similarity and 45% normalized BM25, then lexical-rerank."""
    if knowledge_space.owner_id != owner_id:
        return []
    document_ids = [document.id for document in knowledge_space.documents if document.owner_id == owner_id and document.status == "completed"]
    if not document_ids:
        return []
    chunks = (
        DocumentChunk.query.join(Document)
        .filter(DocumentChunk.owner_id == owner_id, DocumentChunk.document_id.in_(document_ids), Document.status == "completed")
        .all()
    )
    if not chunks:
        return []

    tokenized = [re.findall(r"\w+", chunk.content.lower()) for chunk in chunks]
    query_terms = re.findall(r"\w+", query.lower())
    from rank_bm25 import BM25Okapi

    bm25_scores = BM25Okapi(tokenized).get_scores(query_terms)
    bm25_max = max(bm25_scores, default=0) or 1
    by_id = {chunk.id: chunk for chunk in chunks}
    bm25 = {chunk.id: float(score / bm25_max) for chunk, score in zip(chunks, bm25_scores)}

    query_vector = None
    try:
        query_vector = embed_texts([query])
    except Exception:
        current_app.logger.exception(
            "Query embedding failed. Falling back to BM25-only retrieval."
        )
    vector_hits = {}
    if query_vector is not None:
        chunks_by_document = {}
        for chunk in chunks:
            chunks_by_document.setdefault(chunk.document_id, []).append(chunk.id)
        for document_id, allowed_ids in chunks_by_document.items():
            try:
                hits = search_document_vectors(owner_id, document_id, query_vector, allowed_ids)
            except Exception as error:
                current_app.logger.warning("Vector search failed for document %s: %s", document_id, type(error).__name__)
                continue
            for chunk_id, score in hits:
                vector_hits[chunk_id] = max(score, vector_hits.get(chunk_id, 0))
    vector_max = max(vector_hits.values(), default=0) or 1

    candidates = []
    for chunk in chunks:
        vector_score = max(vector_hits.get(chunk.id, 0), 0) / vector_max
        keyword_score = bm25.get(chunk.id, 0)
        if vector_score == 0 and keyword_score == 0:
            continue
        document = by_id[chunk.id].document
        candidates.append({
            "chunk_id": chunk.id,
            "document_id": document.id,
            "content": chunk.content,
            "document_name": document.original_name,
            "page_number": chunk.page_number,
            "source_ref": chunk.source_ref,
            "relevance_score": 0.55 * vector_score + 0.45 * keyword_score,
            "hybrid_score": 0.55 * vector_score + 0.45 * keyword_score,
        })
    limit = current_app.config.get("RETRIEVAL_LIMIT", 6) if has_app_context() else 6
    return rerank(query, candidates, limit)