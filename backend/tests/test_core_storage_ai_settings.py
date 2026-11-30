"""AI settings of a user: preferences, own credentials and the shareable part of the global settings."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.core import storage, storage_ai


@pytest.fixture
def world(monkeypatch):
  """Control what the three sources answer."""
  state = {"prefs": {}, "creds": {}, "app": {}}
  monkeypatch.setattr(storage_ai, "get_user_preferences", lambda user_id: state["prefs"])
  monkeypatch.setattr(storage_ai, "load_all_user_credentials", lambda user_id: state["creds"])
  monkeypatch.setattr(storage_ai, "load_app_settings", lambda *args, **kwargs: state["app"])
  return state


def test_without_a_user_the_global_ai_settings_are_returned_whole(world):
  world["app"] = {"ai": {"model": "m", "openai_api_key": "sk"}}
  assert storage_ai.load_user_ai_settings(None) == {"model": "m", "openai_api_key": "sk"}


def test_without_a_user_and_without_global_ai_settings_the_result_is_empty(world):
  assert storage_ai.load_user_ai_settings("") == {}


def test_inference_preferences_are_renamed_to_provider_and_model(world):
  world["prefs"] = {"inference_provider": "claude", "inference_model": "opus"}
  assert storage_ai.load_user_ai_settings("u1") == {"provider": "claude", "model": "opus"}


def test_the_other_preferences_keep_their_names():
  prefs = {
    "transcription_provider": "groq", "transcription_model": "whisper", "voice_command_provider": "vp",
    "voice_command_model": "vm", "ollama_base_url": "http://o", "fallback_models": ["a"], "fast_model": "f",
    "transcription_vocabulary": "v", "transcription_fillers": ["eh"], "transcription_cleanup": "light",
    "transcription_diarization": True, "transcription_browser_diarization": True,
  }
  assert storage_ai._ai_from_preferences(prefs) == prefs


def test_empty_or_unknown_preferences_are_ignored():
  prefs = {"inference_provider": "", "fast_model": None, "transcription_fillers": [], "theme": "dark", "language": "es"}
  assert storage_ai._ai_from_preferences(prefs) == {}


def test_the_users_own_keys_are_added(world):
  world["creds"] = {"openai_api_key": "sk-user"}
  assert storage_ai.load_user_ai_settings("u1") == {"openai_api_key": "sk-user"}


def test_global_defaults_are_inherited_but_never_global_api_keys(world):
  world["app"] = {"ai": {"model": "m", "ollama_base_url": "http://o", "openai_api_key": "sk-global", "api_key": "k", "x_api_key": "y"}}
  assert storage_ai.load_user_ai_settings("u1") == {"model": "m", "ollama_base_url": "http://o"}


def test_the_users_values_win_over_the_inherited_ones(world):
  world["app"] = {"ai": {"model": "global", "provider": "groq"}}
  world["prefs"] = {"inference_model": "mine"}
  assert storage_ai.load_user_ai_settings("u1") == {"model": "mine", "provider": "groq"}


def test_the_users_own_key_wins_and_a_null_value_does_not_override(world):
  world["app"] = {"ai": {"model": "global"}}
  world["creds"] = {"openai_api_key": "sk-user", "model": None}
  assert storage_ai.load_user_ai_settings("u1") == {"model": "global", "openai_api_key": "sk-user"}


@pytest.mark.parametrize("name, private", [("openai_api_key", True), ("api_key", True), ("model", False), ("api_key_hint", False)])
def test_only_api_keys_are_private(name, private):
  assert storage_ai._is_private_key(name) is private


# ----------------------------------------------------------------------------- master secret


def test_the_master_secret_is_taken_trimmed_from_the_settings(monkeypatch):
  monkeypatch.setattr(storage, "get_settings", lambda: SimpleNamespace(secret_key="  from-settings  "))
  assert storage._resolve_secret() == "from-settings"


def test_the_environment_is_used_when_the_settings_have_no_secret(monkeypatch):
  monkeypatch.setattr(storage, "get_settings", lambda: SimpleNamespace(secret_key=None))
  monkeypatch.setenv("SECRET_KEY", " from-env ")
  assert storage._resolve_secret() == "from-env"


@pytest.mark.parametrize("configured", [None, "", "   "])
def test_a_missing_or_blank_master_secret_stops_the_application(monkeypatch, configured):
  monkeypatch.setattr(storage, "get_settings", lambda: SimpleNamespace(secret_key=configured))
  monkeypatch.setenv("SECRET_KEY", "  ")
  with pytest.raises(RuntimeError, match="SECRET_KEY environment variable is required"):
    storage._resolve_secret()


# ----------------------------------------------------------------------------- saving


@pytest.mark.parametrize(
  "given, expected",
  [
    ({"provider": "a"}, {"inference_provider": "a"}),
    ({"inference_provider": "b"}, {"inference_provider": "b"}),
    ({"provider": "a", "inference_provider": "b"}, {"inference_provider": "a"}),
    ({"model": "m"}, {"inference_model": "m"}),
    ({"inference_model": "n"}, {"inference_model": "n"}),
    ({"model": "m", "inference_model": "n"}, {"inference_model": "m"}),
    ({"provider": "", "model": ""}, {}),
  ],
)
def test_the_inference_choice_is_taken_from_either_name_preferring_the_short_one(given, expected):
  assert storage_ai._build_preference_payload(given) == expected


def test_other_preferences_are_copied_when_present_even_if_empty():
  given = {"transcription_provider": "", "transcription_model": "w", "fast_model": "", "language": "es", "openai_api_key": "sk"}
  assert storage_ai._build_preference_payload(given) == {
    "transcription_provider": "", "transcription_model": "w", "fast_model": "", "language": "es",
  }


def test_saving_without_a_user_is_refused():
  with pytest.raises(ValueError, match="user_id is required"):
    storage_ai.save_user_ai_settings("", {"provider": "a"})


def test_saving_stores_preferences_and_only_non_empty_keys(monkeypatch):
  calls = []
  monkeypatch.setattr(storage_ai, "save_user_preferences", lambda uid, payload, db=None: calls.append(("prefs", uid, payload, db)))
  monkeypatch.setattr(storage_ai, "save_user_credential", lambda uid, prov, key, db=None: calls.append(("cred", uid, prov, key, db)))
  session = object()
  storage_ai.save_user_ai_settings("u1", {"provider": "claude", "openai_api_key": "sk", "groq_api_key": ""}, db=session)
  assert calls == [("prefs", "u1", {"inference_provider": "claude"}, session), ("cred", "u1", "openai", "sk", session)]


def test_saving_nothing_new_writes_nothing(monkeypatch):
  calls = []
  monkeypatch.setattr(storage_ai, "save_user_preferences", lambda *a, **k: calls.append("prefs"))
  monkeypatch.setattr(storage_ai, "save_user_credential", lambda *a, **k: calls.append("cred"))
  storage_ai.save_user_ai_settings("u1", {"unknown": 1}, db=object())
  assert calls == []
