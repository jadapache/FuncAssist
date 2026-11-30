"""Granular application settings, fallbacks, and serialization helpers (Entity: settings)."""

from __future__ import annotations

import json
import logging
from typing import Any, Optional

from app.core.secrets import (
  API_KEY_FIELDS,
  decrypt_ai_settings,
  decrypt_secret,
  encrypt_ai_settings,
  encrypt_secret,
)
from app.core.storage_cache import _CACHE_APP_SETTINGS, DEFAULT_APP_SETTINGS
from app.core.storage_preferences import save_user_preferences
from app.db.repositories.settings_repository import SettingsRepository

logger = logging.getLogger(__name__)

_SCOPED_PREFIXES = ("conn:", "user_ai:")


def _protect(key: str, value: Any) -> Any:
  """Encrypt the secret parts of a setting value before it is stored or cached."""
  if key == "ai" and isinstance(value, dict):
    return encrypt_ai_settings(value)
  if key in API_KEY_FIELDS and isinstance(value, str):
    return encrypt_secret(value)
  return value


def _reveal(key: str, value: Any) -> Any:
  """Decrypt the secret parts of a stored setting value."""
  if key == "ai" and isinstance(value, dict):
    return decrypt_ai_settings(value)
  if key in API_KEY_FIELDS and isinstance(value, str):
    return decrypt_secret(value)
  return value


def serialize_setting_val(key: str, value: Any) -> str:
  """Serialize a setting value, encrypting secret keys if appropriate."""
  return json.dumps(_protect(key, value), ensure_ascii=False)


def deserialize_setting_val(key: str, value_json: str) -> Any:
  """Deserialize a setting value, decrypting secret keys if appropriate."""
  try:
    parsed = json.loads(value_json)
  except Exception:
    parsed = value_json
  return _reveal(key, parsed)


def _stored_json(key: str, db: Optional[Any]) -> Optional[str]:
  """Read the stored JSON of a setting from the caller's session or a fresh unit of work."""
  if db is not None:
    return SettingsRepository(session=db).get_setting(key)
  try:
    from app.db.unit_of_work import SyncUnitOfWork
    with SyncUnitOfWork() as uow:
      return uow.settings.get_setting(key)
  except Exception as exc:
    logger.debug("Failed reading setting %s from DB: %s", key, exc)
    return None


def get_setting(
  key: str,
  default: Any = None,
  user_id: Optional[str] = None,
  db: Optional[Any] = None,
) -> Any:
  """Retrieve a specific setting entry for a user, falling back to global scope."""
  val_json = _stored_json(key, db)
  if val_json is not None:
    return deserialize_setting_val(key, val_json)
  if key in _CACHE_APP_SETTINGS:
    return deserialize_setting_val(key, json.dumps(_CACHE_APP_SETTINGS[key]))
  return default


def set_setting(
  key: str,
  value: Any,
  user_id: Optional[str] = None,
  db: Optional[Any] = None,
) -> None:
  """Save a single setting record per key in settings entity."""
  serialized = serialize_setting_val(key, value)
  if db is not None:
    SettingsRepository(session=db).set_setting(key, serialized)
    return

  try:
    from app.db.unit_of_work import SyncUnitOfWork
    with SyncUnitOfWork() as uow:
      uow.settings.set_setting(key, serialized)
      uow.commit()
  except Exception as exc:
    logger.error("Failed writing setting %s to DB: %s", key, exc)
    raise


def _stored_settings(user_id: Optional[str]) -> dict[str, Any]:
  """Collect the global settings and the user's preferences stored in the database."""
  stored: dict[str, Any] = {}
  try:
    from app.db.unit_of_work import SyncUnitOfWork
    with SyncUnitOfWork() as uow:
      for key, val_json in uow.settings.get_all_settings().items():
        if not key.startswith(_SCOPED_PREFIXES):
          stored[key] = deserialize_setting_val(key, val_json)
      if user_id:
        stored.update(uow.settings.get_user_preferences(user_id) or {})
  except Exception as exc:
    logger.debug("Could not load app settings from DB: %s", exc)
  return stored


def load_app_settings(user_id: Optional[str] = None) -> dict[str, Any]:
  """Load application settings from user preferences and global settings."""
  res = {**DEFAULT_APP_SETTINGS, **_stored_settings(user_id)}
  for key, value in _CACHE_APP_SETTINGS.items():
    if res.get(key) is None:
      res[key] = value
  res["user_role"] = res.get("user_role") or "admin"
  res["display_name"] = res.get("display_name") or "Usuario"
  if isinstance(res.get("ai"), dict):
    res["ai"] = decrypt_ai_settings(res["ai"])
  return res


def save_app_settings(payload: dict[str, Any], user_id: Optional[str] = None) -> dict[str, Any]:
  """Save application settings and update user preferences if user_id is provided."""
  target_user = user_id or ""
  for key, value in payload.items():
    set_setting(key, value, user_id=target_user)
  if target_user:
    save_user_preferences(target_user, payload)
  for key, value in payload.items():
    _CACHE_APP_SETTINGS[key] = _protect(key, value)
  return load_app_settings(user_id=user_id)
