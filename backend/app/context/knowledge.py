"""Knowledge document storage — PostgreSQL RAG backend (Full-Text & Vector).

Public API:
  - ingest_document(filename, raw, tags, embedding) -> dict
  - delete_document(document_id) -> bool
  Every read takes a KnowledgeScope (app.context.scope); the default is general documents only.
  - list_documents(scope) -> list[dict]
  - load_chunks(scope) -> list[dict]
  - get_chunks_for_documents(doc_ids, scope=...) -> list[dict]
  - search_chunks_fts(query, top_k, tags) -> list[dict]
  - search_chunks_vector(query_vector, top_k, tags) -> list[dict]
  - search_chunks_trigram(query, top_k, tags) -> list[dict]
  - ensure_knowledge_dirs() -> None
  - get_db_status() -> dict

Connection parameters are managed via the DATABASE_URL environment variable.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from html import unescape
from pathlib import Path
from typing import Any, Generator

from app.ai.injection import detect_injection
from app.context.embeddings import embed_texts, get_embedding_dimension, get_embeddings_config, is_embeddings_configured
from app.context.scope import GENERAL_ONLY, SCOPE_SQL, KnowledgeScope
from app.core.settings import KNOWLEDGE_DATA_DIR, ensure_local_dirs, get_settings

logger = logging.getLogger(__name__)
SUSPICIOUS_TAG = "posible-inyeccion"

KNOWLEDGE_DIR = KNOWLEDGE_DATA_DIR
KNOWLEDGE_RAW_UPLOADS_DIR = KNOWLEDGE_DIR
DOCUMENTS_DIR = KNOWLEDGE_RAW_UPLOADS_DIR

CHUNK_SIZE = 900
CHUNK_OVERLAP = 120

# ---------------------------------------------------------------------------
# Path resolution — Server-local filesystem for uploaded raw documents
# ---------------------------------------------------------------------------


def get_knowledge_base_dir() -> Path:
  return KNOWLEDGE_DIR


def get_knowledge_documents_dir() -> Path:
  return KNOWLEDGE_RAW_UPLOADS_DIR


# ---------------------------------------------------------------------------
# PostgreSQL Connection Management
# ---------------------------------------------------------------------------

_PGVECTOR_AVAILABLE: bool | None = None


def is_postgres_configured() -> bool:
  url = get_settings().get_knowledge_db_url()
  return bool(url and url.strip())


_SCHEMA_INITIALIZED: bool = False


def _get_pg_connection():
  import psycopg
  from psycopg.rows import dict_row

  settings = get_settings()
  url = settings.get_knowledge_db_url()
  if not url:
    raise ConnectionError(
      "PostgreSQL no está configurado. Defina la variable de entorno DATABASE_URL."
    )

  conn = psycopg.connect(url, row_factory=dict_row, autocommit=False)
  if _PGVECTOR_AVAILABLE:
    _register_vector_adapter(conn)
  return conn


def _register_vector_adapter(conn) -> None:
  try:
    from pgvector.psycopg import register_vector
    register_vector(conn)
  except Exception as exc:
    logger.warning("Could not register pgvector with psycopg: %s", exc)


def _init_extensions(conn) -> None:
  global _PGVECTOR_AVAILABLE
  cur = conn.cursor()
  try:
    cur.execute("CREATE EXTENSION IF NOT EXISTS vector;")
    conn.commit()
    _PGVECTOR_AVAILABLE = True
  except Exception as exc:
    conn.rollback()
    _PGVECTOR_AVAILABLE = False
    logger.info("pgvector extension not enabled or available in PostgreSQL: %s", exc)

  try:
    cur.execute("CREATE EXTENSION IF NOT EXISTS unaccent;")
    conn.commit()
  except Exception:
    conn.rollback()

  # pg_trgm is required: the trigram fallback search depends on it.
  try:
    cur.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm;")
    conn.commit()
  except Exception as exc:
    conn.rollback()
    raise RuntimeError(
      "PostgreSQL extension pg_trgm is required but could not be created. "
      "Run 'CREATE EXTENSION pg_trgm;' as a superuser on the knowledge database."
    ) from exc

  if _PGVECTOR_AVAILABLE:
    _register_vector_adapter(conn)


def _init_tables(conn) -> None:
  cur = conn.cursor()
  try:
    cur.execute("""
        CREATE TABLE IF NOT EXISTS documents (
            id          VARCHAR(64) PRIMARY KEY,
            filename    TEXT NOT NULL,
            stored_as   TEXT NOT NULL,
            tags        JSONB NOT NULL DEFAULT '[]'::jsonb,
            chunk_count INTEGER NOT NULL DEFAULT 0,
            char_count  INTEGER NOT NULL DEFAULT 0,
            uploaded_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
    """)
    dim = get_embedding_dimension()
    vector_col = f"embedding vector({dim})," if _PGVECTOR_AVAILABLE else "embedding JSONB,"
    cur.execute(f"""
        CREATE TABLE IF NOT EXISTS chunks (
            chunk_id     VARCHAR(128) PRIMARY KEY,
            document_id  VARCHAR(64) NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            filename     TEXT NOT NULL,
            tags         JSONB NOT NULL DEFAULT '[]'::jsonb,
            chunk_index  INTEGER NOT NULL DEFAULT 0,
            text         TEXT NOT NULL,
            tsv          tsvector GENERATED ALWAYS AS (to_tsvector('spanish', text)) STORED,
            {vector_col}
            uploaded_at  TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
    """)
    conn.commit()
  except Exception:
    conn.rollback()
    raise


def _init_vector_column(conn) -> None:
  if not _PGVECTOR_AVAILABLE:
    return
  dim = get_embedding_dimension()
  cur = conn.cursor()
  try:
    cur.execute("""
        SELECT t.typname AS udt_name, a.atttypmod AS typmod
        FROM pg_attribute a
        JOIN pg_class c ON a.attrelid = c.oid
        JOIN pg_type t ON a.atttypid = t.oid
        JOIN pg_namespace n ON c.relnamespace = n.oid
        WHERE c.relname = 'chunks'
          AND a.attname = 'embedding'
          AND n.nspname = current_schema()
          AND NOT a.attisdropped;
    """)
    row = cur.fetchone()
    if row and (row.get("udt_name") != "vector" or row.get("typmod") != dim):
      cur.execute("DROP INDEX IF EXISTS idx_chunks_embedding;")
      cur.execute(
        f"ALTER TABLE chunks ALTER COLUMN embedding TYPE vector({dim}) USING NULL;"
      )
    conn.commit()
  except Exception as exc:
    conn.rollback()
    logger.warning("Could not migrate chunks embedding column to vector: %s", exc)


def _init_indexes(conn) -> None:
  cur = conn.cursor()
  try:
    cur.execute("CREATE INDEX IF NOT EXISTS idx_chunks_tsv ON chunks USING gin(tsv);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_chunks_doc_id ON chunks(document_id);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_chunks_tags ON chunks USING gin(tags);")
    conn.commit()
  except Exception:
    conn.rollback()

  if _PGVECTOR_AVAILABLE:
    try:
      cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_chunks_embedding ON chunks USING hnsw (embedding vector_cosine_ops);"
      )
      conn.commit()
    except Exception as exc:
      conn.rollback()
      logger.warning("Could not create vector hnsw index: %s", exc)

  try:
    cur.execute("CREATE INDEX IF NOT EXISTS idx_chunks_text_trgm ON chunks USING gin (text gin_trgm_ops);")
    conn.commit()
  except Exception as exc:
    conn.rollback()
    logger.warning("Could not create trigram index: %s", exc)


# Traceability columns added after the first release. ADD COLUMN IF NOT EXISTS keeps it idempotent
# and existing rows get the defaults (legacy documents: no author, version 1, already indexed).
_TRACEABILITY_COLUMNS = (
  "created_by TEXT",
  "checksum VARCHAR(64)",
  "version INTEGER NOT NULL DEFAULT 1",
  "source_type TEXT NOT NULL DEFAULT 'upload'",
  "source_uri TEXT",
  "embedding_model TEXT",
  "embedding_dimension INTEGER",
  "index_status TEXT NOT NULL DEFAULT 'indexed'",
  "project_id VARCHAR(36)",
  "index_error TEXT",
)


def _init_traceability_columns(conn) -> None:
  cur = conn.cursor()
  try:
    for column in _TRACEABILITY_COLUMNS:
      cur.execute(f"ALTER TABLE documents ADD COLUMN IF NOT EXISTS {column};")
    # Chunks repeat their document's project so searches filter without a join. NULL = general.
    cur.execute("ALTER TABLE chunks ADD COLUMN IF NOT EXISTS project_id VARCHAR(36);")
    cur.execute("ALTER TABLE chunks ADD COLUMN IF NOT EXISTS page INTEGER;")
    cur.execute("ALTER TABLE chunks ADD COLUMN IF NOT EXISTS section TEXT;")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_chunks_project ON chunks(project_id);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_documents_project ON documents(project_id);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_documents_checksum ON documents(checksum);")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_documents_filename ON documents(filename);")
    conn.commit()
  except Exception:
    conn.rollback()
    raise


def _init_metadata(conn) -> None:
  cur = conn.cursor()
  try:
    cur.execute("""
        CREATE TABLE IF NOT EXISTS db_meta (
            key   VARCHAR(64) PRIMARY KEY,
            value TEXT NOT NULL
        );
        INSERT INTO db_meta (key, value) VALUES ('schema_version', '2')
        ON CONFLICT (key) DO NOTHING;
    """)
    conn.commit()
  except Exception:
    conn.rollback()


def _ensure_pg_schema(conn) -> None:
  _init_extensions(conn)
  _init_tables(conn)
  _init_vector_column(conn)
  _init_traceability_columns(conn)
  _init_indexes(conn)
  _init_metadata(conn)


@contextmanager
def _db() -> Generator[Any, None, None]:
  """PostgreSQL DB context manager."""
  global _SCHEMA_INITIALIZED
  conn = _get_pg_connection()
  if not _SCHEMA_INITIALIZED:
    _ensure_pg_schema(conn)
    _SCHEMA_INITIALIZED = True
  try:
    yield conn
    conn.commit()
  except Exception:
    conn.rollback()
    raise
  finally:
    conn.close()


# ---------------------------------------------------------------------------
# Directory setup
# ---------------------------------------------------------------------------


def ensure_knowledge_dirs() -> None:
  ensure_local_dirs()
  KNOWLEDGE_DIR.mkdir(parents=True, exist_ok=True)
  if is_postgres_configured():
    try:
      with _db():
        pass
    except Exception as exc:
      logger.warning("Could not connect to PostgreSQL on ensure_knowledge_dirs: %s", exc)


# ---------------------------------------------------------------------------
# Text extraction
# ---------------------------------------------------------------------------


_IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")
_HTML_SUFFIXES = (".html", ".htm")


def _decode_text(raw: bytes) -> str:
  for encoding in ("utf-8", "utf-16"):
    try:
      return raw.decode(encoding)
    except UnicodeDecodeError:
      continue
  return raw.decode("latin-1")


def extract_text(filename: str, raw: bytes) -> str:
  lower = filename.lower()
  if lower.endswith(_IMAGE_SUFFIXES):
    return f"[Asset Imagen: {filename} ({len(raw)} bytes)]"
  if lower.endswith(".pdf"):
    return _extract_pdf(raw)
  if lower.endswith(".docx"):
    return _extract_docx(raw)
  if lower.endswith(_HTML_SUFFIXES):
    return _extract_html(raw)
  return _decode_text(raw)


def _extract_pdf(raw: bytes) -> str:
  try:
    from io import BytesIO
    from pypdf import PdfReader

    reader = PdfReader(BytesIO(raw))
    return "\n".join(page.extract_text() or "" for page in reader.pages)
  except Exception as exc:
    raise ValueError(f"Failed to read PDF: {exc}") from exc


def _table_as_markdown(table) -> str:
  """A Word table as a Markdown table, with a separator under the header when it is missing."""
  lines = []
  for row in table.rows:
    cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
    if any(cells):
      lines.append("| " + " | ".join(cells) + " |")
  if len(lines) > 1 and "---" not in lines[1]:
    lines.insert(1, "| " + " | ".join(["---"] * len(table.columns)) + " |")
  return "\n".join(lines)


def _extract_docx(raw: bytes) -> str:
  try:
    from io import BytesIO
    from docx import Document

    document = Document(BytesIO(raw))
    paragraphs = [p.text.strip() for p in document.paragraphs if p.text.strip()]
    tables = [markdown for markdown in map(_table_as_markdown, document.tables) if markdown]
    return "\n\n".join(paragraphs + tables)
  except Exception as exc:
    raise ValueError(f"Failed to read DOCX: {exc}") from exc


def _extract_html(raw: bytes) -> str:
  html = _decode_text(raw)
  html = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", html)
  html = re.sub(r"(?is)<(br|p|div|li|h[1-6]|tr)[^>]*>", "\n", html)
  text = re.sub(r"(?s)<[^>]+>", " ", html)
  return unescape(re.sub(r"\s+", " ", text)).strip()


# ---------------------------------------------------------------------------
# Chunking
# ---------------------------------------------------------------------------


def chunk_text(text: str) -> list[str]:
  cleaned = re.sub(r"\s+", " ", text).strip()
  if not cleaned:
    return []
  chunks: list[str] = []
  start = 0
  while True:
    end = min(start + CHUNK_SIZE, len(cleaned))
    chunks.append(cleaned[start:end])
    if end >= len(cleaned):
      return chunks
    start = end - CHUNK_OVERLAP


# ---------------------------------------------------------------------------
# Core CRUD (PostgreSQL)
# ---------------------------------------------------------------------------


# --- Segments: text with where it came from (page, section), for citations -------------------

_HEADING_STYLES = ("heading", "título", "titulo", "title")
_MD_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$")


def extract_segments(filename: str, raw: bytes) -> list[tuple[str, dict[str, Any]]]:
  """The document's text in pieces that keep their location: one per PDF page, one per DOCX or
  Markdown section (under its heading). Other formats are a single segment without location."""
  lower = filename.lower()
  if lower.endswith(".pdf"):
    return _pdf_segments(raw)
  if lower.endswith(".docx"):
    return _docx_segments(raw)
  if lower.endswith((".md", ".markdown")):
    return _markdown_segments(_decode_text(raw))
  return [(extract_text(filename, raw), {})]


def _pdf_segments(raw: bytes) -> list[tuple[str, dict[str, Any]]]:
  try:
    from io import BytesIO
    from pypdf import PdfReader

    pages = PdfReader(BytesIO(raw)).pages
    return [(page.extract_text() or "", {"page": number}) for number, page in enumerate(pages, start=1)]
  except Exception as exc:
    raise ValueError(f"Failed to read PDF: {exc}") from exc


def _sections(lines: list[tuple[str, str | None]]) -> list[tuple[str, dict[str, Any]]]:
  """Group (text, heading-or-None) lines: a heading opens a section that holds the lines after it."""
  segments: list[tuple[str, dict[str, Any]]] = []
  heading: str | None = None
  body: list[str] = []

  def close() -> None:
    if body or heading:
      text = "\n".join(([heading] if heading else []) + body)
      segments.append((text, {"section": heading} if heading else {}))

  for text, new_heading in lines:
    if new_heading:
      close()
      heading, body = new_heading, []
    elif text:
      body.append(text)
  close()
  return segments


def _docx_segments(raw: bytes) -> list[tuple[str, dict[str, Any]]]:
  try:
    from io import BytesIO
    from docx import Document

    document = Document(BytesIO(raw))
  except Exception as exc:
    raise ValueError(f"Failed to read DOCX: {exc}") from exc
  lines: list[tuple[str, str | None]] = []
  for paragraph in document.paragraphs:
    text = paragraph.text.strip()
    style = (getattr(paragraph.style, "name", "") or "").lower()
    is_heading = bool(text) and style.startswith(_HEADING_STYLES)
    lines.append((text, text if is_heading else None))
  segments = _sections(lines)
  tables = [markdown for markdown in map(_table_as_markdown, document.tables) if markdown]
  if tables:
    segments.append(("\n\n".join(tables), {"section": "Tablas"}))
  return segments


def _markdown_segments(text: str) -> list[tuple[str, dict[str, Any]]]:
  lines = []
  for line in text.splitlines():
    match = _MD_HEADING.match(line)
    lines.append((line.strip(), match.group(1).strip() if match else None))
  return _sections(lines)


def chunk_segments(segments: list[tuple[str, dict[str, Any]]]) -> list[tuple[str, dict[str, Any]]]:
  """Chunk each segment on its own so every chunk keeps a single page/section."""
  return [(piece, meta) for text, meta in segments for piece in chunk_text(text)]


# --- Ingestion: register (fast) then index (extract, chunk, store) ---------------------------


def _stored_path(stored_as: str) -> Path:
  return get_knowledge_documents_dir() / stored_as


def register_document(
  *,
  filename: str,
  raw: bytes,
  tags: list[str] | None = None,
  created_by: str | None = None,
  project_id: str | None = None,
) -> dict[str, Any]:
  """Save the file and create its document row as `pending`, without extracting anything, so an
  upload can answer at once and `index_document` runs later.

  Within the same project, identical bytes are not stored twice: the existing document is returned
  with `duplicate=True`, and a new file with the name of an existing one becomes its next version.
  The caller must have checked that the user may write to `project_id` (None = general)."""
  ensure_knowledge_dirs()
  checksum = hashlib.sha256(raw).hexdigest()
  existing = find_document_by_checksum(checksum, project_id=project_id)
  if existing:
    return {**existing, "duplicate": True}

  doc_id = str(uuid.uuid4())
  safe_name = re.sub(r"[^a-zA-Z0-9._-]+", "_", filename)
  stored_name = f"{doc_id}_{safe_name}"
  docs_dir = get_knowledge_documents_dir()
  docs_dir.mkdir(parents=True, exist_ok=True)
  (docs_dir / stored_name).write_bytes(raw)

  now = datetime.now(timezone.utc).isoformat()
  tags_clean = list(tags or [])
  with _db() as conn:
    cur = conn.cursor()
    cur.execute(
      "SELECT MAX(version) AS v FROM documents WHERE filename = %s AND project_id IS NOT DISTINCT FROM %s",
      (filename, project_id),
    )
    row = cur.fetchone()
    version = int((row or {}).get("v") or 0) + 1
    cur.execute(
      """INSERT INTO documents
             (id, filename, stored_as, tags, chunk_count, char_count, uploaded_at,
              created_by, checksum, version, project_id, index_status)
             VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
      (doc_id, filename, stored_name, json.dumps(tags_clean), 0, 0, now,
       created_by, checksum, version, project_id, "pending"),
    )
  return {
    "id": doc_id,
    "filename": filename,
    "stored_as": stored_name,
    "tags": tags_clean,
    "chunk_count": 0,
    "uploaded_at": now,
    "char_count": 0,
    "created_by": created_by,
    "checksum": checksum,
    "version": version,
    "source_type": "upload",
    "index_status": "pending",
    "index_error": None,
    "project_id": project_id,
    "duplicate": False,
  }


def _set_status(document_id: str, status: str, error: str | None = None) -> None:
  with _db() as conn:
    conn.cursor().execute(
      "UPDATE documents SET index_status = %s, index_error = %s WHERE id = %s",
      (status, error, document_id),
    )


def index_document(
  document_id: str,
  *,
  embeddings: list[list[float]] | None = None,
  embedding_model: str | None = None,
) -> dict[str, Any]:
  """Extract, chunk and store a registered document, replacing any chunks it had (so it also
  reindexes). Leaves the document `indexed`, or `failed` with the reason, and returns it."""
  document = get_document(document_id)
  if not document:
    raise KeyError(document_id)
  _set_status(document_id, "indexing")
  try:
    raw = _stored_path(document["stored_as"]).read_bytes()
    segments = [(text, meta) for text, meta in extract_segments(document["filename"], raw) if text.strip()]
    if not segments:
      raise ValueError("No extractable text found in document.")
    _store_chunks(document, segments, embeddings, embedding_model)
  except Exception as exc:
    reason = str(exc) if isinstance(exc, (ValueError, OSError)) else f"{type(exc).__name__}: {exc}"
    logger.warning("knowledge_index_failed document=%s error=%s", document_id, reason)
    _set_status(document_id, "failed", reason[:500])
    raise
  return get_document(document_id) or document


def reindex_all_documents(*, project_id: str | None = None) -> dict[str, Any]:
  """Reindex all documents (or those of one project), e.g. after changing the embeddings model."""
  from app.context.scope import EVERYTHING

  docs = list_documents(EVERYTHING.narrowed_to(project_id) if project_id else EVERYTHING)
  reindexed, failed = 0, []
  for doc in docs:
    try:
      index_document(doc["id"])
      reindexed += 1
    except Exception as exc:
      failed.append({"id": doc["id"], "filename": doc["filename"], "error": str(exc)})
  return {"reindexed": reindexed, "failed": failed}


def _store_chunks(
  document: dict[str, Any],
  segments: list[tuple[str, dict[str, Any]]],
  embeddings: list[list[float]] | None,
  embedding_model: str | None,
) -> None:
  text = "\n".join(segment for segment, _ in segments)
  tags = list(document.get("tags") or [])
  suspicious = detect_injection(text)
  if suspicious:
    # Kept and searchable, but flagged: the prompt-side check decides what the model gets to see.
    logger.warning("injection_detected_on_ingest filename=%s rules=%s", document["filename"], ",".join(suspicious))
    if SUSPICIOUS_TAG not in tags:
      tags.append(SUSPICIOUS_TAG)

  pieces = chunk_segments(segments)
  if embeddings is None and is_embeddings_configured():
    embeddings = embed_texts([piece for piece, _ in pieces], kind="passage")
    embedding_model = embedding_model or get_embeddings_config()["model"]
  doc_id = document["id"]
  tags_json = json.dumps(tags)
  with _db() as conn:
    cur = conn.cursor()
    cur.execute("DELETE FROM chunks WHERE document_id = %s", (doc_id,))
    for i, (piece, meta) in enumerate(pieces):
      chunk_emb = embeddings[i] if embeddings and i < len(embeddings) else None
      cur.execute(
        """INSERT INTO chunks
               (chunk_id, document_id, filename, tags, chunk_index, text, embedding, uploaded_at,
                project_id, page, section)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (f"{doc_id}:{i}", doc_id, document["filename"], tags_json, i, piece, chunk_emb,
         document["uploaded_at"], document.get("project_id"), meta.get("page"), meta.get("section")),
      )
    cur.execute(
      """UPDATE documents SET tags = %s, chunk_count = %s, char_count = %s, index_status = 'indexed',
             index_error = NULL, embedding_model = %s, embedding_dimension = %s WHERE id = %s""",
      (tags_json, len(pieces), len(text), embedding_model, len(embeddings[0]) if embeddings else None, doc_id),
    )


def ingest_document(
  *,
  filename: str,
  raw: bytes,
  tags: list[str] | None = None,
  embeddings: list[list[float]] | None = None,
  created_by: str | None = None,
  embedding_model: str | None = None,
  project_id: str | None = None,
) -> dict[str, Any]:
  """Register and index a document in one go. A document without text is not kept: it raises
  ValueError, as before. See `register_document` for duplicates and versions."""
  entry = register_document(filename=filename, raw=raw, tags=tags, created_by=created_by, project_id=project_id)
  if entry["duplicate"]:
    return entry
  try:
    indexed = index_document(entry["id"], embeddings=embeddings, embedding_model=embedding_model)
  except Exception:
    delete_document(entry["id"])
    raise
  return {**entry, **indexed, "duplicate": False}


def find_document_by_checksum(checksum: str, *, project_id: str | None = None) -> dict[str, Any] | None:
  with _db() as conn:
    cur = conn.cursor()
    cur.execute(
      "SELECT * FROM documents WHERE checksum = %s AND project_id IS NOT DISTINCT FROM %s ORDER BY uploaded_at LIMIT 1",
      (checksum, project_id),
    )
    row = cur.fetchone()
  return _document_dict(row) if row else None


def get_document(document_id: str) -> dict[str, Any] | None:
  ensure_knowledge_dirs()
  with _db() as conn:
    cur = conn.cursor()
    cur.execute("SELECT * FROM documents WHERE id = %s", (document_id,))
    row = cur.fetchone()
  return _document_dict(row) if row else None


def delete_document(document_id: str) -> bool:
  ensure_knowledge_dirs()
  with _db() as conn:
    cur = conn.cursor()
    cur.execute("SELECT stored_as FROM documents WHERE id = %s", (document_id,))
    row = cur.fetchone()
    if not row:
      return False
    (get_knowledge_documents_dir() / row["stored_as"]).unlink(missing_ok=True)
    cur.execute("DELETE FROM chunks WHERE document_id = %s", (document_id,))
    cur.execute("DELETE FROM documents WHERE id = %s", (document_id,))

  return True


def _tags_of(raw: Any) -> list[Any]:
  return raw if isinstance(raw, list) else json.loads(raw or "[]")


def _timestamp(value: Any) -> str:
  return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _chunk_dict(row: dict[str, Any], *, scored: bool = False) -> dict[str, Any]:
  chunk = {
    "id": row["chunk_id"],
    "document_id": row["document_id"],
    "filename": row["filename"],
    "tags": _tags_of(row["tags"]),
    "index": row["chunk_index"],
    "text": row["text"],
    "uploaded_at": _timestamp(row["uploaded_at"]),
    "project_id": row.get("project_id"),
    "page": row.get("page"),
    "section": row.get("section"),
  }
  if scored:
    chunk["score"] = float(row["score"])
  return chunk


def _document_dict(row: dict[str, Any]) -> dict[str, Any]:
  return {
    "id": row["id"],
    "filename": row["filename"],
    "stored_as": row["stored_as"],
    "tags": _tags_of(row["tags"]),
    "chunk_count": row["chunk_count"],
    "char_count": row["char_count"],
    "uploaded_at": _timestamp(row["uploaded_at"]),
    "created_by": row.get("created_by"),
    "checksum": row.get("checksum"),
    "version": row.get("version") or 1,
    "source_type": row.get("source_type") or "upload",
    "source_uri": row.get("source_uri"),
    "embedding_model": row.get("embedding_model"),
    "index_status": row.get("index_status") or "indexed",
    "index_error": row.get("index_error"),
    "project_id": row.get("project_id"),
  }


def list_documents(scope: KnowledgeScope = GENERAL_ONLY) -> list[dict[str, Any]]:
  ensure_knowledge_dirs()
  with _db() as conn:
    cur = conn.cursor()
    cur.execute(f"SELECT * FROM documents WHERE {SCOPE_SQL} ORDER BY uploaded_at DESC", scope.sql_params())
    rows = cur.fetchall()
  return [_document_dict(row) for row in rows]


_CHUNK_COLUMNS = "chunk_id, document_id, filename, tags, chunk_index, text, uploaded_at, project_id, page, section"


def load_chunks(scope: KnowledgeScope = GENERAL_ONLY) -> list[dict[str, Any]]:
  ensure_knowledge_dirs()
  with _db() as conn:
    cur = conn.cursor()
    cur.execute(f"SELECT {_CHUNK_COLUMNS} FROM chunks WHERE {SCOPE_SQL} ORDER BY document_id, chunk_index", scope.sql_params())
    rows = cur.fetchall()
  return [_chunk_dict(row) for row in rows]


def get_chunks_for_documents(
  document_ids: list[str], *, max_chunks: int = 48, scope: KnowledgeScope = GENERAL_ONLY
) -> list[dict[str, Any]]:
  if not document_ids:
    return []
  ensure_knowledge_dirs()
  with _db() as conn:
    cur = conn.cursor()
    cur.execute(
      f"""SELECT {_CHUNK_COLUMNS} FROM chunks WHERE document_id = ANY(%(ids)s) AND {SCOPE_SQL}
          ORDER BY document_id, chunk_index LIMIT %(limit)s""",
      {"ids": document_ids, "limit": max_chunks, **scope.sql_params()},
    )
    rows = cur.fetchall()
  return [_chunk_dict(row) for row in rows]


# ---------------------------------------------------------------------------
# Search: Full-Text Search (Spanish), vector similarity and trigram similarity
# ---------------------------------------------------------------------------


def _tags_sql(tags: list[str] | None) -> tuple[str, dict[str, Any]]:
  if not tags:
    return "", {}
  wanted = sorted({tag.strip().lower() for tag in tags if tag.strip()})
  if not wanted:
    return "", {}
  return " AND EXISTS (SELECT 1 FROM jsonb_array_elements_text(tags) AS t WHERE lower(t) = ANY(%(tags)s))", {"tags": wanted}


def _with_any_tag(rows: list[dict[str, Any]], tags: list[str] | None, top_k: int) -> list[dict[str, Any]]:
  if not tags:
    return rows[:top_k]
  wanted = {tag.lower() for tag in tags}
  return [row for row in rows if wanted & {str(tag).lower() for tag in _tags_of(row["tags"])}][:top_k]


def _search_chunks(fetch, *, top_k: int, tags: list[str] | None, failure: str, needs_vector: bool = False) -> list[dict[str, Any]]:
  """Run `fetch(cursor)` and return the chunks carrying one of the tags; a failing query yields no results."""
  with _db() as conn:
    if needs_vector and not _PGVECTOR_AVAILABLE:
      return []
    try:
      rows = fetch(conn.cursor())
    except Exception as exc:
      logger.warning(failure, exc)
      return []
  return [_chunk_dict(row, scored=True) for row in _with_any_tag(rows, tags, top_k)]


_FTS_SQL = """SELECT {columns}, ts_rank_cd(tsv, {tsquery}('spanish', %(query)s)) AS score
  FROM chunks
  WHERE tsv @@ {tsquery}('spanish', %(query)s) AND {scope}{tags_filter}
  ORDER BY score DESC
  LIMIT %(limit)s"""


def _fts_rows(cur, query: str, limit: int, scope: KnowledgeScope, tags: list[str] | None) -> list[dict[str, Any]]:
  """Web-style syntax first; a plain query when that matches nothing (e.g. a lone negated term)."""
  tags_sql, tags_params = _tags_sql(tags)
  params = {"query": query, "limit": limit, **scope.sql_params(), **tags_params}
  for tsquery in ("websearch_to_tsquery", "plainto_tsquery"):
    cur.execute(_FTS_SQL.format(columns=_CHUNK_COLUMNS, tsquery=tsquery, scope=SCOPE_SQL, tags_filter=tags_sql), params)
    rows = cur.fetchall()
    if rows:
      return rows
  return []


def search_chunks_fts(
  query: str, *, top_k: int = 8, tags: list[str] | None = None, scope: KnowledgeScope = GENERAL_ONLY
) -> list[dict[str, Any]]:
  """Full-Text Search with ranking and Spanish diacritics support via PostgreSQL tsvector."""
  ensure_knowledge_dirs()
  if not query.strip():
    return _with_any_tag(load_chunks(scope), tags, top_k)
  return _search_chunks(
    lambda cur: _fts_rows(cur, query, top_k, scope, tags),
    top_k=top_k, tags=tags, failure="PostgreSQL FTS error: %s",
  )


_VECTOR_SQL = """SELECT {columns}, 1 - (embedding <=> %(vector)s::vector) AS score
  FROM chunks
  WHERE embedding IS NOT NULL AND {scope}{tags_filter}
  ORDER BY embedding <=> %(vector)s::vector ASC
  LIMIT %(limit)s"""


def _query_rows(cur, sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
  cur.execute(sql, params)
  return cur.fetchall()


def search_chunks_vector(
  query_vector: list[float], *, top_k: int = 8, tags: list[str] | None = None, scope: KnowledgeScope = GENERAL_ONLY
) -> list[dict[str, Any]]:
  """Vector similarity search (cosine distance) using PostgreSQL pgvector."""
  if not is_postgres_configured() or not query_vector:
    return []
  tags_sql, tags_params = _tags_sql(tags)
  sql = _VECTOR_SQL.format(columns=_CHUNK_COLUMNS, scope=SCOPE_SQL, tags_filter=tags_sql)
  params = {"vector": query_vector, "limit": top_k, **scope.sql_params(), **tags_params}
  return _search_chunks(
    lambda cur: _query_rows(cur, sql, params),
    top_k=top_k, tags=tags, failure="Vector search query failed: %s", needs_vector=True,
  )


_TRIGRAM_SQL = """SELECT {columns}, word_similarity(%(query)s, text) AS score
  FROM chunks
  WHERE %(query)s <%% text AND {scope}{tags_filter}
  ORDER BY score DESC
  LIMIT %(limit)s"""


def search_chunks_trigram(
  query: str, *, top_k: int = 8, tags: list[str] | None = None, scope: KnowledgeScope = GENERAL_ONLY
) -> list[dict[str, Any]]:
  """Fuzzy lexical search via pg_trgm word similarity.

  Catches terms the Spanish tsvector misses, such as acronyms, IDs and English words.
  """
  if not is_postgres_configured() or not query.strip():
    return []
  tags_sql, tags_params = _tags_sql(tags)
  sql = _TRIGRAM_SQL.format(columns=_CHUNK_COLUMNS, scope=SCOPE_SQL, tags_filter=tags_sql)
  params = {"query": query, "limit": top_k, **scope.sql_params(), **tags_params}
  return _search_chunks(
    lambda cur: _query_rows(cur, sql, params),
    top_k=top_k, tags=tags, failure="Trigram search query failed: %s",
  )


# ---------------------------------------------------------------------------
# Diagnostics & Status
# ---------------------------------------------------------------------------


def _empty_status(params: dict[str, Any]) -> dict[str, Any]:
  return {
    "engine": "postgresql",
    "is_postgres": True,
    "pgvector_enabled": bool(_PGVECTOR_AVAILABLE),
    "spanish_fts_enabled": True,
    "documents_dir": str(get_knowledge_documents_dir()),
    "connected": False,
    "host": params["host"] or "remote",
    "database": params["database"] or "",
    "doc_count": 0,
    "chunk_count": 0,
  }


def _count(cur, table: str) -> int:
  cur.execute(f"SELECT COUNT(*) AS c FROM {table}")
  return cur.fetchone()["c"]


def _fill_live_status(status: dict[str, Any], params: dict[str, Any]) -> None:
  with _db() as conn:
    cur = conn.cursor()
    status["doc_count"] = _count(cur, "documents")
    status["chunk_count"] = _count(cur, "chunks")
    status["host"] = params["host"] or conn.info.host
    status["database"] = params["database"] or conn.info.dbname
    status["pgvector_enabled"] = bool(_PGVECTOR_AVAILABLE)
    status["connected"] = True


def get_db_status() -> dict[str, Any]:
  """Return current PostgreSQL database engine and capabilities status."""
  params = get_settings().get_knowledge_db_params()
  status = _empty_status(params)
  if not is_postgres_configured():
    status["error"] = "PostgreSQL no está configurado en las variables de entorno."
    return status
  try:
    _fill_live_status(status, params)
  except Exception as exc:
    logger.exception("Error al consultar el estado de la base de datos de conocimiento: %s", exc)
    status["connected"] = False
    status["error"] = "Error al conectar o consultar la base de datos de conocimiento."
  return status
