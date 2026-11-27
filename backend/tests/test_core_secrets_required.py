"""Master secret and salt lookup, and the encryption of secret-looking values."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.core import secrets as sec
from app.core import settings as settings_mod


def settings_with(secret_key=None, pbkdf2_salt=None):
  return lambda: SimpleNamespace(secret_key=secret_key, pbkdf2_salt=pbkdf2_salt)


def test_the_environment_wins_over_the_settings(monkeypatch):
  monkeypatch.setenv("SECRET_KEY", " from-env ")
  monkeypatch.setattr(settings_mod, "get_settings", settings_with(secret_key="from-settings"))
  assert sec._required_setting("SECRET_KEY", "secret_key") == "from-env"


def test_the_settings_are_used_when_the_environment_has_nothing(monkeypatch):
  monkeypatch.delenv("SECRET_KEY", raising=False)
  monkeypatch.setattr(settings_mod, "get_settings", settings_with(secret_key=" from-settings "))
  assert sec._required_setting("SECRET_KEY", "secret_key") == "from-settings"


@pytest.mark.parametrize("configured", [None, "", "   "])
def test_a_missing_or_blank_secret_is_refused_naming_the_variable(monkeypatch, configured):
  monkeypatch.delenv("PBKDF2_SALT", raising=False)
  monkeypatch.setattr(settings_mod, "get_settings", settings_with(pbkdf2_salt=configured))
  with pytest.raises(RuntimeError, match="PBKDF2_SALT is required for encryption .* PBKDF2_SALT_FILE"):
    sec._required_setting("PBKDF2_SALT", "pbkdf2_salt")


def test_a_blank_environment_value_falls_back_to_the_settings_and_is_refused_if_blank_too(monkeypatch):
  monkeypatch.setenv("SECRET_KEY", "   ")
  monkeypatch.setattr(settings_mod, "get_settings", settings_with(secret_key=None))
  with pytest.raises(RuntimeError, match="SECRET_KEY is required"):
    sec._get_master_secret()


def test_the_salt_is_returned_as_bytes(monkeypatch):
  monkeypatch.setenv("PBKDF2_SALT", " salty ")
  assert sec._get_pbkdf2_salt() == b"salty"


@pytest.mark.parametrize("value", [None, "", "   "])
def test_nothing_to_encrypt_or_decrypt_gives_an_empty_string(value):
  assert sec.encrypt_secret(value) == ""
  assert sec.decrypt_secret(value) == ""


def test_a_value_encrypts_once_and_decrypts_back_trimmed():
  token = sec.encrypt_secret("  sk-abc  ")
  assert sec.is_encrypted(token) and "sk-abc" not in token
  assert sec.encrypt_secret(token) == token
  assert sec.decrypt_secret(f"  {token}  ") == "sk-abc"


def test_plain_text_is_returned_as_is_when_decrypting_and_a_tampered_token_gives_empty():
  assert sec.decrypt_secret("  plain  ") == "plain"
  token = sec.encrypt_secret("sk-abc")
  assert sec.decrypt_secret(token[:-4] + "AAAA") == ""


@pytest.mark.parametrize("value", [None, ""])
def test_nothing_is_not_encrypted(value):
  assert sec.is_encrypted(value) is False


def test_only_text_api_keys_of_the_ai_settings_are_encrypted_and_decrypted():
  original = {"openai_api_key": "sk-abc", "groq_api_key": "", "claude_api_key": None, "api_key": 123, "model": "m"}
  sealed = sec.encrypt_ai_settings(original)
  assert sec.is_encrypted(sealed["openai_api_key"])
  assert (sealed["groq_api_key"], sealed["claude_api_key"], sealed["api_key"], sealed["model"]) == ("", None, 123, "m")
  opened = sec.decrypt_ai_settings(sealed)
  assert opened == original
  assert original["openai_api_key"] == "sk-abc"
