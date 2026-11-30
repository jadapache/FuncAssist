"""Application settings: values, secrets encryption, cache fallback and defaults, against a real PostgreSQL."""

from __future__ import annotations

import json
import logging

import pytest

from app.core import storage_settings as settings
from app.core.secrets import decrypt_secret, is_encrypted
from app.core.storage_cache import _CACHE_APP_SETTINGS, clear_storage_caches
from app.db import unit_of_work as uow_mod
from app.db.models import SettingModel, UserModel
from app.db.repositories.settings_repository import SettingsRepository


@pytest.fixture(autouse=True)
def clean_cache():
  clear_storage_caches()
  yield
  clear_storage_caches()


@pytest.fixture
def session(pg_session):
  pg_session.add(UserModel(id="u1", username="ana"))
  pg_session.flush()
  return pg_session


class OwnUnit:
  """Stand-in for SyncUnitOfWork that runs on the test session and counts commits."""

  instances: list["OwnUnit"] = []

  def __init__(self, session):
    self.settings = SettingsRepository(session)
    self.commits = 0
    OwnUnit.instances.append(self)

  def __enter__(self):
    return self

  def __exit__(self, *exc):
    return False

  def commit(self):
    self.commits += 1


@pytest.fixture
def own_unit(session, monkeypatch):
  OwnUnit.instances = []
  monkeypatch.setattr(uow_mod, "SyncUnitOfWork", lambda: OwnUnit(session))
  return OwnUnit


@pytest.fixture
def broken_unit(monkeypatch):
  class Broken:
    def __enter__(self):
      raise RuntimeError("database down")

    def __exit__(self, *exc):
      return False

  monkeypatch.setattr(uow_mod, "SyncUnitOfWork", Broken)


# ----------------------------------------------------------------------------- serialization


def test_plain_values_round_trip_as_json():
  assert json.loads(settings.serialize_setting_val("theme", "dark")) == "dark"
  assert settings.deserialize_setting_val("theme", '{"a": [1, 2]}') == {"a": [1, 2]}


def test_non_ascii_text_is_kept_readable_in_the_stored_json():
  assert settings.serialize_setting_val("display_name", "Ñandú") == '"Ñandú"'


def test_text_that_is_not_json_is_returned_as_is():
  assert settings.deserialize_setting_val("theme", "not json{") == "not json{"


def test_an_api_key_is_encrypted_when_serialized_and_decrypted_when_read():
  stored = settings.serialize_setting_val("openai_api_key", "sk-abc")
  assert "sk-abc" not in stored and is_encrypted(json.loads(stored))
  assert settings.deserialize_setting_val("openai_api_key", stored) == "sk-abc"


def test_a_non_text_value_under_an_api_key_name_is_not_encrypted():
  assert settings.serialize_setting_val("openai_api_key", None) == "null"
  assert settings.deserialize_setting_val("openai_api_key", "null") is None


def test_the_ai_block_has_its_keys_encrypted_when_serialized_and_decrypted_when_read():
  stored = settings.serialize_setting_val("ai", {"openai_api_key": "sk-abc", "model": "m"})
  assert "sk-abc" not in stored
  assert settings.deserialize_setting_val("ai", stored) == {"openai_api_key": "sk-abc", "model": "m"}


def test_a_non_dict_ai_value_is_left_alone():
  assert settings.serialize_setting_val("ai", "text") == '"text"'
  assert settings.deserialize_setting_val("ai", '"text"') == "text"


# ----------------------------------------------------------------------------- get and set


def test_a_saved_setting_is_read_back(session):
  settings.set_setting("theme", "dark", db=session)
  assert settings.get_setting("theme", db=session) == "dark"


def test_a_missing_setting_gives_the_default(session):
  assert settings.get_setting("theme", "fallback", db=session) == "fallback"
  assert settings.get_setting("theme", db=session) is None


def test_a_stored_falsy_value_wins_over_the_default(session):
  settings.set_setting("flag", 0, db=session)
  assert settings.get_setting("flag", 5, db=session) == 0


def test_the_cache_answers_when_the_database_has_no_value(session):
  _CACHE_APP_SETTINGS["theme"] = "cached"
  assert settings.get_setting("theme", "fallback", db=session) == "cached"


def test_the_database_wins_over_the_cache(session):
  _CACHE_APP_SETTINGS["theme"] = "cached"
  settings.set_setting("theme", "stored", db=session)
  assert settings.get_setting("theme", db=session) == "stored"


def test_a_cached_encrypted_key_is_decrypted_on_read():
  _CACHE_APP_SETTINGS["openai_api_key"] = settings.encrypt_secret("sk-abc")
  assert settings.get_setting("openai_api_key", db=None) == "sk-abc"


def test_reading_through_its_own_unit_of_work(own_unit, session):
  settings.set_setting("theme", "dark", db=session)
  assert settings.get_setting("theme") == "dark"


def test_a_failed_read_is_logged_and_falls_back_to_cache_or_default(broken_unit, caplog):
  _CACHE_APP_SETTINGS["theme"] = "cached"
  with caplog.at_level(logging.DEBUG, logger=settings.logger.name):
    assert settings.get_setting("theme", "fallback") == "cached"
    assert settings.get_setting("other", "fallback") == "fallback"
  assert "Failed reading setting theme from DB: database down" in caplog.text


def test_writing_through_its_own_unit_of_work_commits_once(own_unit, session):
  settings.set_setting("theme", "dark")
  assert [unit.commits for unit in own_unit.instances] == [1]
  assert json.loads(session.query(SettingModel).one().value_json) == "dark"


def test_a_failed_write_is_logged_and_raised(broken_unit, caplog):
  with caplog.at_level(logging.ERROR, logger=settings.logger.name):
    with pytest.raises(RuntimeError, match="database down"):
      settings.set_setting("theme", "dark")
  assert "Failed writing setting theme to DB: database down" in caplog.text


def test_a_stored_api_key_is_encrypted_in_the_table(session):
  settings.set_setting("openai_api_key", "sk-abc", db=session)
  assert "sk-abc" not in session.query(SettingModel).one().value_json


# ----------------------------------------------------------------------------- load


def test_without_a_database_the_defaults_are_served(broken_unit, caplog):
  with caplog.at_level(logging.DEBUG, logger=settings.logger.name):
    loaded = settings.load_app_settings()
  assert loaded["theme"] == "command-center" and loaded["user_role"] == "admin" and loaded["display_name"] == "Usuario"
  assert "Could not load app settings from DB: database down" in caplog.text


def test_stored_settings_override_the_defaults(own_unit, session):
  settings.set_setting("theme", "dark", db=session)
  assert settings.load_app_settings()["theme"] == "dark"


def test_connection_and_per_user_ai_entries_are_not_app_settings(own_unit, session):
  settings.set_setting("conn:org:github", {"token": "t"}, db=session)
  settings.set_setting("user_ai:u1", {"x": 1}, db=session)
  settings.set_setting("theme", "dark", db=session)
  loaded = settings.load_app_settings()
  assert not [key for key in loaded if key.startswith(("conn:", "user_ai:"))]


def test_user_preferences_override_the_global_settings(own_unit, session):
  settings.set_setting("theme", "dark", db=session)
  SettingsRepository(session).save_user_preferences("u1", {"theme": "light", "language": "en"})
  loaded = settings.load_app_settings(user_id="u1")
  assert (loaded["theme"], loaded["language"]) == ("light", "en")
  assert settings.load_app_settings()["theme"] == "dark"


def test_a_user_without_preferences_gets_the_global_settings(own_unit, session):
  settings.set_setting("theme", "dark", db=session)
  assert settings.load_app_settings(user_id="u1")["theme"] == "dark"


def test_cached_values_fill_in_only_what_is_missing_or_null(broken_unit):
  _CACHE_APP_SETTINGS.update({"extra": "x", "theme": "cached", "display_name": None})
  loaded = settings.load_app_settings()
  assert loaded["extra"] == "x"
  assert loaded["theme"] == "command-center"
  assert loaded["display_name"] == "Usuario"


def test_a_null_default_is_filled_from_the_cache(broken_unit, monkeypatch):
  monkeypatch.setitem(settings.DEFAULT_APP_SETTINGS, "nullable", None)
  _CACHE_APP_SETTINGS["nullable"] = "cached"
  assert settings.load_app_settings()["nullable"] == "cached"


def test_an_empty_role_or_name_is_replaced_by_its_default(own_unit, session):
  settings.set_setting("user_role", "", db=session)
  settings.set_setting("display_name", "", db=session)
  loaded = settings.load_app_settings()
  assert (loaded["user_role"], loaded["display_name"]) == ("admin", "Usuario")


def test_a_given_role_and_name_are_kept(own_unit, session):
  settings.set_setting("user_role", "viewer", db=session)
  settings.set_setting("display_name", "Ana", db=session)
  loaded = settings.load_app_settings()
  assert (loaded["user_role"], loaded["display_name"]) == ("viewer", "Ana")


def test_the_ai_block_is_served_decrypted(own_unit, session):
  settings.set_setting("ai", {"openai_api_key": "sk-abc", "model": "m"}, db=session)
  assert settings.load_app_settings()["ai"] == {"openai_api_key": "sk-abc", "model": "m"}


def test_an_encrypted_ai_block_from_the_cache_is_served_decrypted(broken_unit):
  _CACHE_APP_SETTINGS["ai"] = settings.encrypt_ai_settings({"openai_api_key": "sk-abc"})
  assert settings.load_app_settings()["ai"] == {"openai_api_key": "sk-abc"}


# ----------------------------------------------------------------------------- save


def test_saving_stores_every_setting_caches_it_encrypted_and_returns_the_loaded_result(own_unit, session):
  result = settings.save_app_settings({"theme": "dark", "openai_api_key": "sk-abc"})
  assert result["theme"] == "dark" and result["openai_api_key"] == "sk-abc"
  assert is_encrypted(_CACHE_APP_SETTINGS["openai_api_key"])
  assert decrypt_secret(_CACHE_APP_SETTINGS["openai_api_key"]) == "sk-abc"
  assert _CACHE_APP_SETTINGS["theme"] == "dark"
  assert {row.key for row in session.query(SettingModel)} == {"theme", "openai_api_key"}


def test_the_ai_block_is_cached_encrypted(own_unit):
  settings.save_app_settings({"ai": {"openai_api_key": "sk-abc"}})
  assert "sk-abc" not in json.dumps(_CACHE_APP_SETTINGS["ai"])


def test_saving_for_a_user_also_stores_that_users_preferences(own_unit, session):
  result = settings.save_app_settings({"theme": "light", "language": "en"}, user_id="u1")
  assert SettingsRepository(session).get_user_preferences("u1")["language"] == "en"
  assert (result["theme"], result["language"]) == ("light", "en")


def test_saving_without_a_user_stores_no_preferences(own_unit, session):
  settings.save_app_settings({"theme": "light"})
  assert SettingsRepository(session).get_user_preferences("u1") is None
