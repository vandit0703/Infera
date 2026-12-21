from threading import Lock

from flask import current_app

_model = None
_model_name = None
_lock = Lock()


def _get_model():
    global _model, _model_name
    model_name = current_app.config["EMBEDDING_MODEL"]
    with _lock:
        if _model is None or _model_name != model_name:
            from sentence_transformers import SentenceTransformer

            _model = SentenceTransformer(model_name)
            _model_name = model_name
        return _model


def embed_texts(texts):
    if not texts:
        return []

    import numpy as np

    vectors = np.asarray(
        _get_model().encode(texts, normalize_embeddings=True, convert_to_numpy=True)
    )
    if vectors.ndim != 2 or vectors.shape[0] != len(texts) or vectors.shape[1] == 0:
        raise ValueError("Embedding model returned an invalid vector shape")
    if not np.isfinite(vectors).all():
        raise ValueError("Embedding model returned non-finite values")
    return vectors.astype("float32", copy=False)