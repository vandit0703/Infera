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
    vectors = _get_model().encode(texts, normalize_embeddings=True, convert_to_numpy=True)
    return vectors.astype("float32")