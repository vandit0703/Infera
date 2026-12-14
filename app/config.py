import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


class Config:
	SECRET_KEY = os.getenv("SECRET_KEY", "dev-only-change-me")
	SQLALCHEMY_DATABASE_URI = os.getenv(
		"DATABASE_URL", f"sqlite:///{(BASE_DIR / 'instance' / 'infera.db').as_posix()}"
	)
	SQLALCHEMY_TRACK_MODIFICATIONS = False
	MAX_CONTENT_LENGTH = int(os.getenv("MAX_CONTENT_LENGTH", 100 * 1024 * 1024))
	MAX_UPLOAD_FILE_SIZE = int(os.getenv("MAX_UPLOAD_FILE_SIZE", 25 * 1024 * 1024))
	UPLOAD_FOLDER = os.getenv("UPLOAD_FOLDER", str(BASE_DIR / "uploads"))
	VECTOR_STORE_FOLDER = os.getenv("VECTOR_STORE_FOLDER", str(BASE_DIR / "vector_store"))
	CHUNK_SIZE = int(os.getenv("CHUNK_SIZE", 1200))
	CHUNK_OVERLAP = int(os.getenv("CHUNK_OVERLAP", 180))
	ALLOWED_EXTENSIONS = {"pdf", "docx", "txt", "csv", "xlsx", "png", "jpg", "jpeg", "tif", "tiff", "webp"}
	GROK_API = os.getenv("GROK_API") or os.getenv("GROK_API_KEY", "")
	GROK_API_KEY = GROK_API
	GROK_API_URL = os.getenv("GROK_API_URL", "https://api.x.ai/v1/responses")
	GROK_MODEL = os.getenv("GROK_MODEL", "grok-4.7")
	GROK_MAX_OUTPUT_TOKENS = int(os.getenv("GROK_MAX_OUTPUT_TOKENS", "1200"))
	GROK_CONNECT_TIMEOUT = float(os.getenv("GROK_CONNECT_TIMEOUT", "8"))
	GROK_READ_TIMEOUT = float(os.getenv("GROK_READ_TIMEOUT", "60"))
	RAG_CONTEXT_CHAR_BUDGET = int(os.getenv("RAG_CONTEXT_CHAR_BUDGET", "12000"))
	MAX_CHAT_QUESTION_LENGTH = int(os.getenv("MAX_CHAT_QUESTION_LENGTH", "4000"))
	JOB_POLL_INTERVAL = float(os.getenv("JOB_POLL_INTERVAL", "2"))
	JOB_STALE_SECONDS = int(os.getenv("JOB_STALE_SECONDS", "3600"))
	EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "sentence-transformers/all-MiniLM-L6-v2")
	TESSERACT_CMD = os.getenv("TESSERACT_CMD", "")
	SESSION_COOKIE_HTTPONLY = True
	SESSION_COOKIE_SAMESITE = "Lax"


class DevelopmentConfig(Config):
	DEBUG = True


class ProductionConfig(Config):
	DEBUG = False
	SESSION_COOKIE_SECURE = True
