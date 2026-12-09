from __future__ import annotations

from pathlib import Path
import logging
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from app.api.deps import get_current_user
from app.context.knowledge import (
  delete_document,
  get_db_status,
  get_document,
  get_knowledge_base_dir,
  index_document,
  ingest_document,
  register_document,
  reindex_all_documents,
  list_documents,
)
from app.context.knowledge_migration import (
  export_to_json,
  rebuild_fts_index,
  verify_integrity,
)
from app.context.scope import KnowledgeScope, scope_for_user
from app.context.service import assemble_context

logger = logging.getLogger(__name__)

router = APIRouter(
  prefix="/knowledge",
  tags=["knowledge"],
  dependencies=[Depends(get_current_user)],
)


class RetrieveRequest(BaseModel):
  query: str = Field(min_length=1)
  sources: list[str] = Field(default_factory=lambda: ["knowledge"])
  top_k: int = 8
  project_id: str | None = None


async def knowledge_scope(current_user: dict[str, Any] = Depends(get_current_user)) -> KnowledgeScope:
  """What the current user can read: general documents plus their projects (all, for admins)."""
  return await scope_for_user(current_user)


def _writable_project(scope: KnowledgeScope, project_id: str | None) -> str | None:
  """The project a document goes to; anyone writes to general, members to their own projects."""
  project_id = (project_id or "").strip() or None
  if project_id and not scope.allows(project_id):
    raise HTTPException(status_code=403, detail="No perteneces a ese proyecto.")
  return project_id


class KnowledgeBasePathRequest(BaseModel):
  path: str = ""


@router.get("/documents")
async def get_documents(
  project_id: str | None = None,
  scope: KnowledgeScope = Depends(knowledge_scope),
) -> dict[str, Any]:
  """General documents plus the user's projects; with `project_id`, general plus that project."""
  return {"documents": list_documents(scope.narrowed_to(project_id) if project_id else scope)}


def _split_tags(tags: str) -> list[str]:
  return [tag.strip() for tag in tags.split(",") if tag.strip()]


def _user_id(user: dict[str, Any]) -> str | None:
  return str(user.get("id") or "") or None


def can_delete_document(user: dict[str, Any], document: dict[str, Any]) -> bool:
  """Everyone reads the shared knowledge base; only its author or an admin removes a document.
  Legacy documents without an author can only be removed by an admin."""
  if user.get("role") == "admin":
    return True
  author = document.get("created_by")
  return bool(author) and author == _user_id(user)


# Files above this size are indexed after the response, so a large upload does not hold the
# request open: the document comes back `pending` and the page polls its status.
INLINE_INDEX_MAX_BYTES = 1_000_000


def index_in_background(document_id: str) -> None:
  """Index a registered document; failures are recorded on the document (`failed` + reason)."""
  try:
    index_document(document_id)
  except Exception:
    pass  # index_document already logged it and stored the reason.


def _ingest_or_reason(
  file: UploadFile,
  raw: bytes,
  tags: list[str],
  user: dict[str, Any],
  project_id: str | None = None,
  background: BackgroundTasks | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
  """The ingested (or, when large, registered and queued) document, or the reason it was rejected."""
  try:
    fields = dict(filename=file.filename, raw=raw, tags=tags, created_by=_user_id(user), project_id=project_id)
    if background is not None and len(raw) > INLINE_INDEX_MAX_BYTES:
      entry = register_document(**fields)
      if not entry["duplicate"]:
        background.add_task(index_in_background, entry["id"])
      return entry, None
    return ingest_document(**fields), None
  except ValueError as exc:
    return None, str(exc)


@router.post("/documents")
async def upload_document(
  background: BackgroundTasks,
  file: UploadFile = File(...),
  tags: str = Form(default=""),
  project_id: str = Form(default=""),
  current_user: dict[str, Any] = Depends(get_current_user),
  scope: KnowledgeScope = Depends(knowledge_scope),
) -> dict[str, Any]:
  target = _writable_project(scope, project_id)
  raw = await file.read()
  if not raw:
    raise HTTPException(status_code=400, detail="Empty file")
  entry, error = _ingest_or_reason(file, raw, _split_tags(tags), current_user, target, background)
  if error:
    raise HTTPException(status_code=400, detail=error)
  return {"document": entry}


@router.post("/documents/batch")
async def upload_documents_batch(
  background: BackgroundTasks,
  files: list[UploadFile] = File(...),
  tags: str = Form(default=""),
  project_id: str = Form(default=""),
  current_user: dict[str, Any] = Depends(get_current_user),
  scope: KnowledgeScope = Depends(knowledge_scope),
) -> dict[str, Any]:
  target = _writable_project(scope, project_id)
  if not files:
    raise HTTPException(status_code=400, detail="At least one file is required.")
  tag_list = _split_tags(tags)
  uploaded: list[dict[str, Any]] = []
  errors: list[str] = []
  for file in files:
    raw = await file.read()
    entry, error = _ingest_or_reason(file, raw, tag_list, current_user, target, background) if raw else (None, "empty")
    if error:
      errors.append(f"{file.filename}: {error}")
    else:
      uploaded.append(entry)
  if not uploaded:
    raise HTTPException(status_code=400, detail="; ".join(errors) or "Upload failed")
  return {"documents": uploaded, "errors": errors}


@router.delete("/documents/{document_id}")
async def remove_document(
  document_id: str,
  current_user: dict[str, Any] = Depends(get_current_user),
  scope: KnowledgeScope = Depends(knowledge_scope),
) -> dict[str, Any]:
  document = get_document(document_id)
  # A document of a project the user cannot read does not exist for them.
  if not document or not scope.allows(document.get("project_id")):
    raise HTTPException(status_code=404, detail="Document not found")
  if not can_delete_document(current_user, document):
    raise HTTPException(status_code=403, detail="Solo el autor o un administrador puede eliminar este documento.")
  delete_document(document_id)
  return {"ok": True}


@router.post("/documents/{document_id}/reindex")
async def reindex_document(
  document_id: str,
  background: BackgroundTasks,
  current_user: dict[str, Any] = Depends(get_current_user),
  scope: KnowledgeScope = Depends(knowledge_scope),
) -> dict[str, Any]:
  """Extract and index the stored file again (after a failure, or to pick up a better extractor).
  Same permission as deleting: its author or an admin."""
  document = get_document(document_id)
  if not document or not scope.allows(document.get("project_id")):
    raise HTTPException(status_code=404, detail="Document not found")
  if not can_delete_document(current_user, document):
    raise HTTPException(status_code=403, detail="Solo el autor o un administrador puede reindexar este documento.")
  background.add_task(index_in_background, document_id)
  return {"document": {**document, "index_status": "pending", "index_error": None}}


@router.post("/retrieve")
async def retrieve(body: RetrieveRequest, scope: KnowledgeScope = Depends(knowledge_scope)) -> dict[str, Any]:
  narrowed = scope.narrowed_to(body.project_id) if body.project_id else scope
  bundle = await assemble_context(query=body.query, sources=body.sources, top_k=body.top_k, scope=narrowed)
  return {**bundle.model_dump(), "citations": [c.model_dump() for c in bundle.citations()]}


# ---------------------------------------------------------------------------
# Database Status & Engine Endpoints
# ---------------------------------------------------------------------------


@router.get("/db-status")
async def get_database_status() -> dict[str, Any]:
  """Return detailed status of the active knowledge base engine (PostgreSQL RAG / pgvector)."""
  try:
    return get_db_status()
  except Exception as exc:
    logger.exception("Error al consultar el estado de la base de datos de conocimiento: %s", exc)
    raise HTTPException(
      status_code=500,
      detail="Error interno al obtener el estado de la base de datos de conocimiento.",
    ) from None


@router.get("/path")
async def get_knowledge_path() -> dict[str, Any]:
  """Backward-compatible endpoint returning active storage info and engine details."""
  try:
    status = get_db_status()
  except Exception as exc:
    logger.exception("Error al consultar la configuracion de almacenamiento de conocimiento: %s", exc)
    raise HTTPException(
      status_code=500,
      detail="Error interno al consultar la configuracion de almacenamiento de conocimiento.",
    ) from None
  resolved = str(get_knowledge_base_dir())
  return {
    "configured_path": status.get("host", ""),
    "resolved_path": resolved,
    "is_custom": status.get("is_postgres", False),
    "is_accessible": status.get("connected", True),
    "engine": status.get("engine", "postgresql"),
    "pgvector_enabled": status.get("pgvector_enabled", False),
    "doc_count": status.get("doc_count", 0),
    "chunk_count": status.get("chunk_count", 0),
  }


@router.put("/path")
async def set_knowledge_path(body: KnowledgeBasePathRequest) -> dict[str, Any]:
  """In server mode, database connections are managed via DATABASE_URL environment variable."""
  try:
    status = get_db_status()
  except Exception as exc:
    logger.exception("Error al actualizar la configuracion de almacenamiento de conocimiento: %s", exc)
    raise HTTPException(
      status_code=500,
      detail="Error interno al consultar la configuracion de almacenamiento de conocimiento.",
    ) from None
  return {
    "ok": True,
    "message": "En el servidor la conexión de PostgreSQL se gestiona mediante la variable de entorno DATABASE_URL.",
    "configured_path": status.get("host", ""),
    "resolved_path": str(get_knowledge_base_dir()),
    "is_custom": status.get("is_postgres", False),
    "is_accessible": status.get("connected", True),
    "engine": status.get("engine", "postgresql"),
  }


# ---------------------------------------------------------------------------
# Admin / Recovery Endpoints
# ---------------------------------------------------------------------------


@router.get("/admin/integrity")
async def check_integrity() -> dict[str, Any]:
  """Run PostgreSQL integrity checks. Safe to call at any time."""
  return verify_integrity()


@router.post("/admin/rebuild-index")
async def rebuild_index() -> dict[str, Any]:
  """Rebuild the PostgreSQL full-text search index. Use after detecting search anomalies."""
  count = rebuild_fts_index()
  return {"ok": True, "chunks_reindexed": count}


@router.post("/admin/reindex-all")
async def reindex_all(
  background: BackgroundTasks,
  project_id: str | None = None,
  current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
  """Reindex all documents (or one project) in the background, e.g. after changing embeddings model."""
  if current_user.get("role") != "admin":
    raise HTTPException(status_code=403, detail="Solo un administrador puede reindexar toda la base.")
  background.add_task(reindex_all_documents, project_id=project_id)
  return {"ok": True, "status": "queued", "project_id": project_id}


@router.post("/admin/export-json")
async def export_json_backup() -> dict[str, Any]:
  """Export knowledge.db to manifest.export.json + chunks.export.json for backup."""
  manifest_path, chunks_path = export_to_json()
  return {
    "ok": True,
    "manifest_path": str(manifest_path),
    "chunks_path": str(chunks_path),
  }
