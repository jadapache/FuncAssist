"""Retrieval over knowledge chunks — PostgreSQL vector, full-text and trigram search."""

from __future__ import annotations

from typing import Any

from app.context.embeddings import embed_query
from app.context.knowledge import (
  get_chunks_for_documents,
  load_chunks,
  search_chunks_fts,
  search_chunks_trigram,
  search_chunks_vector,
)
from app.context.models import ContextChunk, SourceType
from app.context.scope import GENERAL_ONLY, KnowledgeScope

_RRF_K = 60


def chunks_from_documents(
  document_ids: list[str], *, max_chunks: int = 48, scope: KnowledgeScope = GENERAL_ONLY
) -> list[ContextChunk]:
  rows = get_chunks_for_documents(document_ids, max_chunks=max_chunks, scope=scope)
  return [_to_chunk(item, score=None) for item in rows]


def _rrf_merge(ranked_lists: list[list[dict[str, Any]]], top_k: int) -> list[dict[str, Any]]:
  """Reciprocal Rank Fusion across multiple ranked chunk lists."""
  scores: dict[str, float] = {}
  by_id: dict[str, dict[str, Any]] = {}
  for results in ranked_lists:
    for rank, item in enumerate(results, start=1):
      cid = str(item.get("id"))
      by_id.setdefault(cid, item)
      scores[cid] = scores.get(cid, 0.0) + 1.0 / (_RRF_K + rank)
  ordered = sorted(scores.items(), key=lambda pair: pair[1], reverse=True)[:top_k]
  return [{**by_id[cid], "score": round(score, 6)} for cid, score in ordered]


def search_knowledge(
  query: str,
  *,
  top_k: int = 8,
  tags: list[str] | None = None,
  query_vector: list[float] | None = None,
  scope: KnowledgeScope = GENERAL_ONLY,
) -> list[ContextChunk]:
  if not query.strip() and not query_vector:
    return [_to_chunk(item, score=None) for item in _filter_by_tags(load_chunks(scope), tags)[:top_k]]

  vector = query_vector if query_vector is not None else embed_query(query)
  ranked_lists: list[list[dict[str, Any]]] = []
  if vector:
    vec_hits = search_chunks_vector(vector, top_k=top_k, tags=tags, scope=scope)
    if vec_hits:
      ranked_lists.append(vec_hits)

  if query.strip():
    fts_hits = search_chunks_fts(query, top_k=top_k, tags=tags, scope=scope)
    if fts_hits:
      ranked_lists.append(fts_hits)
    trigram_hits = search_chunks_trigram(query, top_k=top_k, tags=tags, scope=scope)
    if trigram_hits:
      ranked_lists.append(trigram_hits)

  if not ranked_lists:
    return []
  if len(ranked_lists) == 1:
    return [_to_chunk(item, score=item.get("score")) for item in ranked_lists[0][:top_k]]
  return [_to_chunk(item, score=item.get("score")) for item in _rrf_merge(ranked_lists, top_k)]


def _filter_by_tags(chunks: list[dict[str, Any]], tags: list[str] | None) -> list[dict[str, Any]]:
  if not tags:
    return chunks
  tag_set = {tag.lower() for tag in tags}
  return [
    chunk
    for chunk in chunks
    if tag_set.intersection({str(tag).lower() for tag in chunk.get("tags") or []})
  ]


def _to_chunk(item: dict[str, Any], score: float | None) -> ContextChunk:
  filename = str(item.get("filename") or "document")
  return ContextChunk(
    id=str(item.get("id")),
    source_type=SourceType.KNOWLEDGE,
    source_label=filename,
    title=_location_title(filename, item),
    text=str(item.get("text") or ""),
    metadata={
      "document_id": item.get("document_id"),
      "chunk_index": item.get("index", 0),
      "project_id": item.get("project_id"),
      "page": item.get("page"),
      "section": item.get("section"),
      "tags": item.get("tags") or [],
      "uploaded_at": item.get("uploaded_at"),
    },
    score=score,
  )


def _location_title(filename: str, item: dict[str, Any]) -> str:
  """`spec.pdf · p. 4`, `spec.docx · Alcance`, or `spec.txt#chunk-2` when the location is unknown."""
  if item.get("page"):
    return f"{filename} · p. {item['page']}"
  if item.get("section"):
    return f"{filename} · {item['section']}"
  return f"{filename}#chunk-{item.get('index', 0)}"
