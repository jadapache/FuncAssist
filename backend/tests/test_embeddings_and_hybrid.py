"""Tests for embeddings client (TEI/cloud DLP/retries) and hybrid RRF retrieval."""

from __future__ import annotations

import httpx
import pytest

from app.ai.errors import AIError
from app.context import embeddings, retrieval


def test_tei_bge_m3_batches_without_e5_prefixes(monkeypatch):
  monkeypatch.setenv("EMBEDDINGS_BASE_URL", "http://embeddings:80")
  monkeypatch.setenv("EMBEDDINGS_MODEL", "BAAI/bge-m3")
  monkeypatch.setenv("EMBEDDINGS_BATCH_SIZE", "2")
  monkeypatch.delenv("EMBEDDINGS_PROVIDER", raising=False)

  calls: list[dict] = []

  class FakeClient:
    def __init__(self, *args, **kwargs):
      pass

    def __enter__(self):
      return self

    def __exit__(self, *args):
      return False

    def post(self, url, json, headers):
      calls.append({"url": url, "json": json, "headers": headers})
      return httpx.Response(
        200,
        json={"data": [{"index": i, "embedding": [float(i), 1.0]} for i in range(len(json["input"]))]},
        request=httpx.Request("POST", url),
      )

  monkeypatch.setattr(embeddings.httpx, "Client", FakeClient)
  vectors = embeddings.embed_texts(["uno", "dos", "tres"], kind="passage")
  assert len(vectors) == 3
  assert len(calls) == 2
  assert calls[0]["url"] == "http://embeddings:80/v1/embeddings"
  assert calls[0]["json"]["input"] == ["uno", "dos"]
  assert calls[1]["json"]["input"] == ["tres"]


def test_e5_model_adds_query_and_passage_prefixes(monkeypatch):
  monkeypatch.setenv("EMBEDDINGS_BASE_URL", "http://embeddings:80")
  monkeypatch.setenv("EMBEDDINGS_MODEL", "intfloat/multilingual-e5-small")

  seen: list[list[str]] = []

  def fake_post(url, payload, headers):
    seen.append(payload["input"])
    return {"data": [{"index": 0, "embedding": [0.1, 0.2]}]}

  monkeypatch.setattr(embeddings, "_post_with_retries", fake_post)
  embeddings.embed_texts(["hola"], kind="passage")
  embeddings.embed_query("buscar")
  assert seen == [["passage: hola"], ["query: buscar"]]


def test_external_provider_applies_dlp_blocking_and_redaction(monkeypatch):
  monkeypatch.setenv("EMBEDDINGS_BASE_URL", "https://api.openai.com")
  monkeypatch.setenv("EMBEDDINGS_PROVIDER", "openai")
  monkeypatch.setenv("EMBEDDINGS_MODEL", "text-embedding-3-small")

  with pytest.raises(AIError) as exc:
    embeddings.embed_texts(["Documento confidencial de pacientes"], kind="passage")
  assert exc.value.code == "confidential_data_blocked"

  sent: list[str] = []

  def fake_post(url, payload, headers):
    sent.extend(payload["input"])
    return {"data": [{"index": 0, "embedding": [0.5]}]}

  monkeypatch.setattr(embeddings, "_post_with_retries", fake_post)
  embeddings.embed_texts(["Contactar a ana@empresa.com"], kind="passage")
  assert sent == ["Contactar a [EMAIL]"]


def test_retries_transient_errors_and_embed_query_falls_back_to_none(monkeypatch):
  monkeypatch.setenv("EMBEDDINGS_BASE_URL", "http://embeddings:80")
  monkeypatch.setattr(embeddings.time, "sleep", lambda _: None)

  attempts = {"count": 0}

  class FlakyClient:
    def __init__(self, *args, **kwargs):
      pass

    def __enter__(self):
      return self

    def __exit__(self, *args):
      return False

    def post(self, url, json, headers):
      attempts["count"] += 1
      if attempts["count"] < 2:
        return httpx.Response(503, request=httpx.Request("POST", url))
      return httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.9]}]}, request=httpx.Request("POST", url))

  monkeypatch.setattr(embeddings.httpx, "Client", FlakyClient)
  assert embeddings.embed_query("hola") == [0.9]
  assert attempts["count"] == 2

  def always_fail(*args, **kwargs):
    raise RuntimeError("down")

  monkeypatch.setattr(embeddings, "embed_texts", always_fail)
  assert embeddings.embed_query("hola") is None


def test_hybrid_search_combines_vector_fts_and_trigram_with_rrf(monkeypatch):
  monkeypatch.setattr(retrieval, "embed_query", lambda q: [1.0, 0.0])
  monkeypatch.setattr(
    retrieval,
    "search_chunks_vector",
    lambda v, **kw: [
      {"id": "c1", "document_id": "d1", "filename": "a.txt", "text": "uno", "score": 0.9},
      {"id": "c2", "document_id": "d2", "filename": "b.txt", "text": "dos", "score": 0.7},
    ],
  )
  monkeypatch.setattr(
    retrieval,
    "search_chunks_fts",
    lambda q, **kw: [
      {"id": "c2", "document_id": "d2", "filename": "b.txt", "text": "dos", "score": 0.8},
      {"id": "c3", "document_id": "d3", "filename": "c.txt", "text": "tres", "score": 0.5},
    ],
  )
  monkeypatch.setattr(
    retrieval,
    "search_chunks_trigram",
    lambda q, **kw: [
      {"id": "c2", "document_id": "d2", "filename": "b.txt", "text": "dos", "score": 0.6},
    ],
  )

  hits = retrieval.search_knowledge("consulta", top_k=2)
  assert [h.id for h in hits] == ["c2", "c1"]
