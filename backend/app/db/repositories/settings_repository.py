from __future__ import annotations

import logging
import uuid
from typing import Any, Dict, Optional
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.interfaces.settings_repository import ISettingsRepository
from app.db.models import SettingModel, UserPreferencesModel

logger = logging.getLogger(__name__)

CORE_PREFERENCE_FIELDS = {
  "inference_provider",
  "inference_model",
  "transcription_provider",
  "transcription_model",
  "language",
}


_PREFERENCE_ALIASES = {"provider": "inference_provider", "model": "inference_model", "lang": "language"}
_IGNORED_KEYS = ("user_id", "id")


def _flatten(prefs: UserPreferencesModel) -> Dict[str, Any]:
  """Merge the free-form settings of a preferences row under its core columns."""
  res = prefs.to_dict()
  extra = res.pop("settings_json", {}) or {}
  return {**extra, **res}


class SettingsRepository(ISettingsRepository):
  """Implementación PostgreSQL SQLAlchemy para ISettingsRepository."""

  def __init__(self, session: Session) -> None:
    self.session = session

  def get_setting(self, key: str) -> Optional[str]:
    stmt = select(SettingModel).where(SettingModel.key == key)
    item = self.session.scalar(stmt)
    return item.value_json if item else None

  def set_setting(self, key: str, value_json: str) -> None:
    stmt = select(SettingModel).where(SettingModel.key == key)
    item = self.session.scalar(stmt)
    if item:
      item.value_json = value_json
    else:
      item = SettingModel(key=key, value_json=value_json)
      self.session.add(item)
    self.session.flush()

  def get_all_settings(self) -> Dict[str, str]:
    stmt = select(SettingModel)
    rows = self.session.scalars(stmt).all()
    return {r.key: r.value_json for r in rows if r.key}

  def get_user_preferences(self, user_id: str) -> Optional[Dict[str, Any]]:
    if not user_id:
      return None
    prefs = self._preferences_of(user_id)
    return _flatten(prefs) if prefs else None

  def _preferences_of(self, user_id: str) -> Optional[UserPreferencesModel]:
    return self.session.scalar(select(UserPreferencesModel).where(UserPreferencesModel.user_id == user_id))

  def save_user_preferences(self, user_id: str, updates: Dict[str, Any]) -> Dict[str, Any]:
    if not user_id:
      return updates
    item = self._preferences_of(user_id)
    if not item:
      item = UserPreferencesModel(id=str(uuid.uuid4()), user_id=user_id, settings_json={})
      self.session.add(item)

    extra = dict(item.settings_json or {})
    for key, value in updates.items():
      field = _PREFERENCE_ALIASES.get(key, key)
      if field in CORE_PREFERENCE_FIELDS:
        setattr(item, field, value)
      elif key not in _IGNORED_KEYS:
        extra[key] = value
    item.settings_json = extra
    self.session.flush()
    return _flatten(item)
