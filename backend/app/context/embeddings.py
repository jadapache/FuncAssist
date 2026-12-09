"""Configurable embeddings client for RAG (TEI / OpenAI-compatible HTTP + cloud DLP)."""

from __future__ import annotations

import logging
import os
import time
from typing import Any

import httpx

from app.ai.dlp import enforce_cloud_policy

logger = logging.getLogger(__name__)

DEFAULT_EMBEDDINGS_MODEL = "BAAI/bge-m3"
DEFAULT_EMBEDDINGS_DIMENSION = 1024
DEFAULT_BATCH_SIZE = 32
DEFAULT_TIMEOUT_S = 30.0
MAX_RETRIES = 2
_RETRY_BACKOFF_S = 0.5
_RETRYABLE_STATUSES = frozenset({408, 429, 500, 502, 503, 504})


def get_embeddings_config() -> dict[str, Any]:
  """Read embeddings configuration from environment variables."""
  base_url = (os.getenv("EMBEDDINGS_BASE_URL") or "").strip().rstrip("/")
  provider = (os.getenv("EMBEDDINGS_PROVIDER") or ("tei" if base_url else "")).strip().lower()
  model = (os.getenv("EMBEDDINGS_MODEL") or DEFAULT_EMBEDDINGS_MODEL).strip()
  raw_dim = (os.getenv("EMBEDDINGS_DIMENSION") or "").strip()
  dimension = int(raw_dim) if raw_dim.isdigit() and int(raw_dim) > 0 else DEFAULT_EMBEDDINGS_DIMENSION
  api_key = (os.getenv("EMBEDDINGS_API_KEY") or "").strip()
  raw_batch = (os.getenv("EMBEDDINGS_BATCH_SIZE") or "").strip()
  batch_size = int(raw_batch) if raw_batch.isdigit() and int(raw_batch) > 0 else DEFAULT_BATCH_SIZE
  return {
    "provider": provider,
    "base_url": base_url,
    "model": model,
    "dimension": dimension,
    "api_key": api_key,
    "batch_size": batch_size,
    "is_external": provider not in ("", "tei", "internal"),
  }


def is_embeddings_configured() -> bool:
  cfg = get_embeddings_config()
  return bool(cfg["base_url"] or cfg["provider"] in ("openai", "gemini"))


def get_embedding_dimension() -> int:
  return get_embeddings_config()["dimension"]


def _is_e5_model(model: str) -> bool:
  return "e5" in model.lower()


def _prepare_texts(texts: list[str], *, kind: str, cfg: dict[str, Any]) -> list[str]:
  """Apply E5 instruction prefixes and DLP sanitization when sending to external providers."""
  cleaned = [t or "" for t in texts]
  if cfg["is_external"]:
    messages = [{"role": "user", "content": t} for t in cleaned]
    sanitized = enforce_cloud_policy(messages, cfg["provider"] or "embeddings")
    cleaned = [str(m["content"]) for m in sanitized]
  if _is_e5_model(cfg["model"]):
    prefix = "query: " if kind == "query" else "passage: "
    return [f"{prefix}{t}" for t in cleaned]
  return cleaned


def _endpoint_and_headers(cfg: dict[str, Any]) -> tuple[str, dict[str, str]]:
  headers: dict[str, str] = {"Content-Type": "application/json"}
  if cfg["api_key"]:
    headers["Authorization"] = f"Bearer {cfg['api_key']}"
  base = cfg["base_url"]
  if base.endswith("/embeddings"):
    return base, headers
  return f"{base}/v1/embeddings", headers


def _post_with_retries(url: str, payload: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
  attempt = 0
  while True:
    try:
      with httpx.Client(timeout=DEFAULT_TIMEOUT_S) as client:
        resp = client.post(url, json=payload, headers=headers)
      if resp.status_code in _RETRYABLE_STATUSES and attempt < MAX_RETRIES:
        raise httpx.HTTPStatusError("retryable status", request=resp.request, response=resp)
      resp.raise_for_status()
      return resp.json()
    except (httpx.TimeoutException, httpx.TransportError, httpx.HTTPStatusError) as exc:
      status = getattr(getattr(exc, "response", None), "status_code", None)
      retryable = status is None or status in _RETRYABLE_STATUSES
      if attempt >= MAX_RETRIES or not retryable:
        raise RuntimeError(f"Embeddings request failed: {exc}") from exc
      delay = _RETRY_BACKOFF_S * (2 ** attempt)
      attempt += 1
      logger.warning("Embeddings transient error (attempt %d/%d), retrying in %.1fs: %s", attempt, MAX_RETRIES, delay, exc)
      time.sleep(delay)


def _extract_vectors(data: dict[str, Any]) -> list[list[float]]:
  items = sorted(data.get("data") or [], key=lambda item: item.get("index", 0))
  return [list(item["embedding"]) for item in items]


def embed_texts(texts: list[str], *, kind: str = "passage") -> list[list[float]]:
  """Compute embeddings for `texts` in batches. Raises RuntimeError on provider failure."""
  if not texts:
    return []
  cfg = get_embeddings_config()
  if not cfg["base_url"]:
    raise RuntimeError("EMBEDDINGS_BASE_URL is not configured.")
  prepared = _prepare_texts(texts, kind=kind, cfg=cfg)
  url, headers = _endpoint_and_headers(cfg)
  vectors: list[list[float]] = []
  batch_size = cfg["batch_size"]
  for start in range(0, len(prepared), batch_size):
    batch = prepared[start : start + batch_size]
    data = _post_with_retries(url, {"model": cfg["model"], "input": batch}, headers)
    vectors.extend(_extract_vectors(data))
  return vectors


def embed_query(query: str) -> list[float] | None:
  """Compute a single query embedding, returning None if unconfigured or on transient failure."""
  if not query.strip() or not is_embeddings_configured():
    return None
  try:
    vectors = embed_texts([query], kind="query")
    return vectors[0] if vectors else None
  except Exception as exc:
    logger.warning("embed_query_failed error=%s", exc)
    return None
