"""Unified context models for live + document sources."""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

from app.ai.injection import prepare_untrusted
from app.schemas.harness import Citation

_SNIPPET_CHARS = 240


class SourceType(str, Enum):
  JIRA = "jira"
  GITHUB = "github"
  GITLAB = "gitlab"
  KNOWLEDGE = "knowledge"


class ContextChunk(BaseModel):
  id: str
  source_type: SourceType
  source_label: str
  title: str
  text: str
  metadata: dict[str, Any] = Field(default_factory=dict)
  score: float | None = None

  def to_citation(self) -> Citation:
    """Where this chunk came from, for the answer's sources panel. Knowledge chunks point at their
    document; live sources (Jira, Git) at their own id and URL."""
    meta = self.metadata
    return Citation(
      document_id=str(meta.get("document_id") or self.id),
      document_version=meta.get("document_version"),
      chunk_id=self.id,
      title=self.source_label,
      source_type=self.source_type.value,
      source_uri=meta.get("url") or meta.get("source_uri"),
      page=meta.get("page"),
      section=meta.get("section"),
      snippet=self.text[:_SNIPPET_CHARS] or None,
      score=self.score,
    )


class ContextBundle(BaseModel):
  query: str
  chunks: list[ContextChunk] = Field(default_factory=list)
  missing_sources: list[str] = Field(default_factory=list)
  used_sources: list[str] = Field(default_factory=list)

  def citations(self) -> list[Citation]:
    return [chunk.to_citation() for chunk in self.chunks]

  @property
  def is_empty(self) -> bool:
    return len(self.chunks) == 0

  def to_prompt_block(self) -> str:
    if not self.chunks:
      return "No context chunks available."
    parts: list[str] = []
    for index, chunk in enumerate(self.chunks, start=1):
      parts.append(f"[{index}] " + prepare_untrusted(chunk.source_type, chunk.source_label, f"{chunk.title}\n{chunk.text}", max_chars=None))
    return "\n\n".join(parts)
