from app.services.llm_service import get_provider, supports_history
from app.services.retrieval_service import retrieve


def build_grounded_context(sources, character_budget=12000):
    """Return bounded prompt text and citation metadata from retrieved chunks only."""
    remaining = max(0, character_budget)
    context_sections = []
    selected_sources = []
    for source in sources:
        if remaining <= 0:
            break
        reference = source["document_name"]
        if source.get("page_number") is not None:
            reference += f", page {source['page_number']}"
        elif source.get("source_ref"):
            reference += f", {source['source_ref']}"
        citation_id = str(len(selected_sources) + 1)
        prefix = f"[{citation_id}] {reference}\n"
        available = remaining - len(prefix)
        if available <= 0:
            break
        excerpt = source["content"][:available].strip()
        if not excerpt:
            continue
        selected = {
            **source,
            "citation_id": citation_id,
            "citation": f"[{citation_id}] {reference}",
            "source_excerpt": excerpt,
        }
        selected_sources.append(selected)
        context_sections.append(prefix + excerpt)
        remaining -= len(prefix) + len(excerpt) + 2
    return "\n\n".join(context_sections), selected_sources


def answer_question(question, owner_id, knowledge_space, history=None):
    if knowledge_space is None or knowledge_space.owner_id != owner_id:
        return "This conversation's knowledge space is unavailable.", []
    completed_documents = [
        document for document in knowledge_space.documents
        if document.owner_id == owner_id and document.status == "completed"
    ]
    if not completed_documents:
        if any(document.owner_id == owner_id and document.status in {"queued", "processing", "extracting", "ocr_processing", "chunking", "generating_embeddings", "indexing"} for document in knowledge_space.documents):
            return "Documents in this knowledge space are still being processed and are not ready to search yet.", []
        return "There are no indexed documents in this knowledge space yet.", []
    sources = retrieve(question, owner_id, knowledge_space)
    if not sources:
        return "I could not find an answer in the uploaded documents.", []
    from flask import current_app

    prompt, selected_sources = build_grounded_context(
        sources,
        current_app.config.get("RAG_CONTEXT_CHAR_BUDGET", 12000),
    )
    if not selected_sources:
        return "I could not find an answer in the uploaded documents.", []
    provider = get_provider()
    if supports_history(provider.generate):
        answer = provider.generate(prompt, question, history=history)
    else:
        answer = provider.generate(prompt, question)
    return answer, selected_sources
