# Infera

Infera is a private document intelligence workspace built with Flask, SQLAlchemy, SQLite, Sentence Transformers, FAISS, BM25, and the Groq Chat Completions API. It supports PDF, DOCX, TXT, CSV, XLSX, and image uploads. Upload metadata and durable processing jobs are stored in SQLite; a separate worker extracts and indexes files.

## Requirements

- Python 3.10-3.12 (Python 3.12 is recommended on Windows)
- Microsoft Visual C++ 2015-2022 Redistributable (x64) on Windows for PyTorch and Sentence Transformers
- Tesseract OCR installed and available on `PATH` for image files
- A Groq API key for generated answers; without one, uploads, search, accounts, and spaces still work, while chat reports the missing configuration

## Setup

From the project directory in PowerShell:

```powershell
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Set a unique `SECRET_KEY` and `GROQ_API_KEY` in `.env`, and configure `GROQ_MODEL=openai/gpt-oss-20b`, then apply the schema:

```powershell
python -m flask --app run.py db upgrade
```

The default database is SQLite under `instance/infera.db`; set `DATABASE_URL` to a SQLAlchemy-compatible database URL for deployment. Never commit `.env`.

Install Tesseract for Windows from the UB Mannheim distribution, then either add its install directory to `PATH` or set `TESSERACT_CMD` to the full `tesseract.exe` path in `.env`. Non-image formats do not require Tesseract.

## Run

Start the Flask app in one PowerShell window and the durable job worker in another:

```powershell
python run.py
```

```powershell
python run_worker.py
```

Open http://127.0.0.1:5000. Apply future schema updates by running:

```powershell
flask --app run.py db upgrade
```

## Tests

```powershell
python -m pytest -q
```

The test suite uses a temporary SQLite database and stubs model/provider boundaries where network access or external credentials would make tests unreliable. Real document indexing downloads the configured Sentence Transformers model on first use; set `EMBEDDING_MODEL` to an available Sentence Transformers model to change it. On Windows, enable Developer Mode to allow Hugging Face model-cache symlinks, or allow additional cache disk usage.

## Processing and retrieval

Uploads are validated by extension and file content, assigned generated storage names, and isolated by owner in the relational database. Upload progress measures bytes transferred by the browser; after the original file and a queued job are committed, the HTTP request returns without extraction or indexing. The `processing_job` table is a durable SQLite queue and `run_worker.py` claims jobs atomically, so separate worker processes do not process the same document concurrently. On worker restart, jobs with expired leases are requeued. The worker can run on Windows for development and on a production host with SQLite; deployments that need distributed high-throughput queues can replace `job_queue.py` with Celery/RQ while keeping document stage updates.

Processing stage and percentage are stored on each document and polled by the Documents page. Stages include extraction (or image OCR), chunking, embedding generation, and indexing. A document becomes searchable only after the FAISS index and chunks are committed and status is `completed`. Failures preserve the original uploaded file and can be retried; retry clears old chunks and vectors before rebuilding. Extracted sections preserve PDF page and spreadsheet sheet labels. Chunk text and metadata live in SQLite; normalized embeddings are stored in per-owner/per-document FAISS indexes. `CHUNK_SIZE` and `CHUNK_OVERLAP` configure chunking (defaults: 1200 and 180). The total multipart request limit defaults to 100 MB (`MAX_CONTENT_LENGTH`); each file is limited to 25 MB (`MAX_UPLOAD_FILE_SIZE`). Retrieval restricts chunks to documents owned by the user and attached to the selected knowledge space, then combines FAISS similarity with BM25 keyword ranking and lexical reranking.

Groq answers are generated only when evidence is retrieved and the API key is configured. The browser uses a server-sent event stream from `/chat/api/conversations/<id>/messages`; processing stages and real Groq Chat Completions text deltas are sent as they happen. The final answer is saved only after citation validation. Interrupted requests leave the user message saved and can be retried by its ID without creating a duplicate. Without retrieved sources, Infera returns an explicit not-found or still-processing response and does not call the model. Chat sends CSRF tokens in the `X-CSRFToken` header and stores each source in `message_source`; the Groq key is only read by the server.


