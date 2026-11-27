"""SettingsRepository against a real PostgreSQL (skipped when TEST_DATABASE_URL is not set)."""

from __future__ import annotations

import pytest

from app.db.models import SettingModel, UserModel, UserPreferencesModel
from app.db.repositories.settings_repository import SettingsRepository


@pytest.fixture
def repo(pg_session):
  pg_session.add(UserModel(id="u1", username="ana"))
  pg_session.flush()
  return SettingsRepository(pg_session)


# ----------------------------------------------------------------------------- global settings


def test_a_setting_is_stored_replaced_and_read_back(repo):
  assert repo.get_setting("theme") is None
  repo.set_setting("theme", '"dark"')
  repo.set_setting("theme", '"light"')
  assert repo.get_setting("theme") == '"light"'
  assert repo.session.query(SettingModel).count() == 1


def test_all_settings_are_listed_by_key(repo):
  repo.set_setting("a", "1")
  repo.set_setting("b", "2")
  assert repo.get_all_settings() == {"a": "1", "b": "2"}


def test_a_setting_with_an_empty_key_is_left_out_of_the_listing(repo):
  repo.set_setting("a", "1")
  repo.set_setting("", "2")
  assert repo.get_all_settings() == {"a": "1"}


# ----------------------------------------------------------------------------- user preferences


def test_preferences_of_nobody_or_of_a_user_without_row_are_none(repo):
  assert repo.get_user_preferences("") is None
  assert repo.get_user_preferences("u1") is None


def test_saving_without_a_user_returns_the_updates_untouched(repo):
  assert repo.save_user_preferences("", {"theme": "dark"}) == {"theme": "dark"}
  assert repo.session.query(UserPreferencesModel).count() == 0


def test_core_fields_go_to_columns_and_the_rest_to_the_free_form_settings(repo):
  saved = repo.save_user_preferences(
    "u1",
    {"inference_provider": "claude", "transcription_model": "whisper", "transcription_provider": "groq", "theme": "dark"},
  )
  row = repo.session.query(UserPreferencesModel).one()
  assert (row.inference_provider, row.transcription_model, row.transcription_provider) == ("claude", "whisper", "groq")
  assert row.settings_json == {"theme": "dark"}
  assert saved["theme"] == "dark" and saved["inference_provider"] == "claude" and saved["user_id"] == "u1"
  assert "settings_json" not in saved


def test_short_names_are_aliases_of_the_core_fields(repo):
  repo.save_user_preferences("u1", {"provider": "openai", "model": "gpt", "lang": "en"})
  row = repo.session.query(UserPreferencesModel).one()
  assert (row.inference_provider, row.inference_model, row.language) == ("openai", "gpt", "en")
  assert row.settings_json == {}


def test_identity_keys_are_never_stored_as_settings(repo):
  repo.save_user_preferences("u1", {"user_id": "other", "id": "x", "theme": "dark"})
  row = repo.session.query(UserPreferencesModel).one()
  assert row.user_id == "u1" and row.id != "x"
  assert row.settings_json == {"theme": "dark"}


def test_saving_again_updates_the_same_row_and_keeps_earlier_settings(repo):
  repo.save_user_preferences("u1", {"theme": "dark", "language": "en"})
  repo.save_user_preferences("u1", {"font": "big"})
  assert repo.session.query(UserPreferencesModel).count() == 1
  prefs = repo.get_user_preferences("u1")
  assert (prefs["theme"], prefs["font"], prefs["language"]) == ("dark", "big", "en")


def test_reading_preferences_returns_free_form_settings_next_to_the_columns(repo):
  repo.save_user_preferences("u1", {"theme": "dark", "inference_model": "m"})
  prefs = repo.get_user_preferences("u1")
  assert prefs["theme"] == "dark" and prefs["inference_model"] == "m" and "settings_json" not in prefs


def test_columns_win_over_a_free_form_setting_of_the_same_name(repo):
  repo.save_user_preferences("u1", {"language": "en"})
  row = repo.session.query(UserPreferencesModel).one()
  row.settings_json = {"language": "fr"}
  repo.session.flush()
  assert repo.get_user_preferences("u1")["language"] == "en"
