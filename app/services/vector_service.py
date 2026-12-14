import json
import os
from pathlib import Path
from uuid import uuid4

from flask import current_app


def _paths(owner_id, document_id):
    root = Path(current_app.config["VECTOR_STORE_FOLDER"])
    stem = f"user_{owner_id}_document_{document_id}"
    return root / f"{stem}.faiss", root / f"{stem}.json"


def store_document_vectors(owner_id, document_id, chunk_ids, vectors):
    import faiss
    import numpy as np

    vectors = np.asarray(vectors, dtype="float32")
    if vectors.ndim != 2 or vectors.shape[0] == 0:
        raise ValueError("Cannot index an empty or invalid embedding matrix")
    if len(chunk_ids) != vectors.shape[0]:
        raise ValueError("Embedding count does not match document chunk count")
    if vectors.shape[1] == 0 or not np.isfinite(vectors).all():
        raise ValueError("Embeddings contain invalid values")
    vectors = np.ascontiguousarray(vectors)
    faiss.normalize_L2(vectors)
    index = faiss.IndexFlatIP(vectors.shape[1])
    index.add(vectors)
    index_path, metadata_path = _paths(owner_id, document_id)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    token = uuid4().hex
    temporary_index = index_path.with_name(f"{index_path.name}.{token}.tmp")
    temporary_metadata = metadata_path.with_name(f"{metadata_path.name}.{token}.tmp")
    try:
        faiss.write_index(index, str(temporary_index))
        temporary_metadata.write_text(json.dumps([int(chunk_id) for chunk_id in chunk_ids]), encoding="utf-8")
        os.replace(temporary_index, index_path)
        os.replace(temporary_metadata, metadata_path)
    except Exception:
        temporary_index.unlink(missing_ok=True)
        temporary_metadata.unlink(missing_ok=True)
        index_path.unlink(missing_ok=True)
        metadata_path.unlink(missing_ok=True)
        raise


def search_document_vectors(owner_id, document_id, query_vector, allowed_chunk_ids, limit=20):
    import faiss
    import numpy as np

    index_path, metadata_path = _paths(owner_id, document_id)
    if not index_path.exists() or not metadata_path.exists():
        return []
    index = faiss.read_index(str(index_path))
    chunk_ids = json.loads(metadata_path.read_text(encoding="utf-8"))
    if not chunk_ids or not allowed_chunk_ids or index.ntotal != len(chunk_ids):
        return []
    query = np.ascontiguousarray(query_vector, dtype="float32")
    if query.ndim != 2 or query.shape[1] != index.d:
        return []
    scores, positions = index.search(query, min(limit, index.ntotal))
    allowed = set(allowed_chunk_ids)
    return [(chunk_ids[int(position)], float(score)) for position, score in zip(positions[0], scores[0]) if position >= 0 and chunk_ids[int(position)] in allowed]


def delete_document_vectors(owner_id, document_id):
    for path in _paths(owner_id, document_id):
        path.unlink(missing_ok=True)