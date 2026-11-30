"""Composition and persistence of AI settings across preferences and credentials."""

from __future__ import annotations

import logging
from typing import Any, Optional

from app.core.storage_credentials import (
  load_all_user_credentials,
  save_user_credential,
)
from app.core.storage_preferences import (
  get_user_preferences,
  save_user_preferences,
)
from app.core.storage_settings import load_app_settings

logger = logging.getLogger(__name__)

PROVIDER_KEY_MAP = {
  "openai": "openai_api_key",
  "claude": "claude_api_key",
  "groq": "groq_api_key",
  "gemini": "gemini_api_key",
  "openrouter": "openrouter_api_key",
  "deepseek": "deepseek_api_key",
  "transcription_groq": "transcription_groq_api_key",
  "transcription_openai": "transcription_openai_api_key",
}

# Per-user transcription preferences (docs/TRANSCRIPTION_PROCESS.md §6), stored in user_preferences.settings_json.
TRANSCRIPTION_PREFERENCE_KEYS = (
  "transcription_vocabulary", "transcription_fillers", "transcription_cleanup", "transcription_diarization",
  "transcription_browser_diarization",
)


_RENAMED_PREFERENCES = {
  "inference_provider": "provider",
  "inference_model": "model",
}
_COPIED_PREFERENCES = (
  "transcription_provider", "transcription_model",
  "voice_command_provider", "voice_command_model", "ollama_base_url", "fallback_models", "fast_model",
  *TRANSCRIPTION_PREFERENCE_KEYS,
)


def _ai_from_preferences(prefs: dict[str, Any]) -> dict[str, Any]:
  """AI settings carried by the user's non-empty preferences."""
  names = {**_RENAMED_PREFERENCES, **{key: key for key in _COPIED_PREFERENCES}}
  return {ai_key: prefs[pref_key] for pref_key, ai_key in names.items() if prefs.get(pref_key)}


def _is_private_key(name: str) -> bool:
  """Tell whether a global AI setting is an API key, which users never inherit."""
  return name.endswith("_api_key") or name == "api_key"


def load_user_ai_settings(user_id: Optional[str] = None) -> dict[str, Any]:
  """Load user AI configuration from user_preferences and user_provider_credentials."""
  if not user_id:
    return load_app_settings().get("ai") or {}

  # 1. Non-secret preferences from user_preferences
  ai_config = _ai_from_preferences(get_user_preferences(user_id))
  # 2. Encrypted credentials from user_provider_credentials (BYOK strictly per user)
  ai_config.update(load_all_user_credentials(user_id))

  # Only inherit shareable settings (model defaults, ollama url), never private keys
  global_ai = load_app_settings().get("ai") or {}
  merged = {k: v for k, v in global_ai.items() if not _is_private_key(k)}
  merged.update({k: v for k, v in ai_config.items() if v is not None})
  return merged


def _build_preference_payload(ai_data: dict[str, Any]) -> dict[str, Any]:
  """Extract non-secret preference fields from incoming AI configuration."""
  pref_payload: dict[str, Any] = {}
  provider = ai_data.get("provider") or ai_data.get("inference_provider")
  if provider:
    pref_payload["inference_provider"] = provider
  model = ai_data.get("model") or ai_data.get("inference_model")
  if model:
    pref_payload["inference_model"] = model
  if "transcription_provider" in ai_data:
    pref_payload["transcription_provider"] = ai_data["transcription_provider"]
  if "transcription_model" in ai_data:
    pref_payload["transcription_model"] = ai_data["transcription_model"]
  for k in [
    "voice_command_provider", "voice_command_model", "ollama_base_url", "fallback_models", "fast_model", "language",
    *TRANSCRIPTION_PREFERENCE_KEYS,
  ]:
    if k in ai_data:
      pref_payload[k] = ai_data[k]
  return pref_payload


def _execute_save_ai_atomic(
  session: Any,
  user_id: str,
  ai_data: dict[str, Any],
) -> None:
  """Persist preferences and credentials in a single transactional session without committing."""
  # 1. Non-secret preferences
  pref_payload = _build_preference_payload(ai_data)
  if pref_payload:
    save_user_preferences(user_id, pref_payload, db=session)

  # 2. Encrypted provider credentials
  for prov, field in PROVIDER_KEY_MAP.items():
    if field in ai_data and ai_data[field]:
      save_user_credential(user_id, prov, ai_data[field], db=session)


def save_user_ai_settings(
  user_id: str,
  ai_data: dict[str, Any],
  db: Optional[Any] = None,
) -> None:
  """Save user-scoped AI preferences and encrypted provider credentials atomically."""
  if not user_id:
    raise ValueError("user_id is required to save user AI settings.")

  if db is not None:
    _execute_save_ai_atomic(db, user_id, ai_data)
    return

  try:
    from app.db.unit_of_work import SyncUnitOfWork
    with SyncUnitOfWork() as uow:
      _execute_save_ai_atomic(uow.session, user_id, ai_data)
      uow.commit()
  except Exception as exc:
    logger.error("Failed saving user AI settings for %s: %s", user_id, exc)
    raise
