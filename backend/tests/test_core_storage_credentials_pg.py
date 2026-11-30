"""Provider API keys stored encrypted per user, against a real PostgreSQL (skipped without TEST_DATABASE_URL)."""

from __future__ import annotations

import logging

import pytest

from app.core import storage_credentials as creds
from app.core.secret_store import secret_store
from app.core.secrets import encrypt_secret
from app.db import unit_of_work as uow_mod
from app.db.models import UserModel, UserProviderCredentialModel, UserSecretModel
from app.db.repositories.integration_repository import IntegrationRepository


@pytest.fixture
def session(pg_session):
  pg_session.add(UserModel(id="u1", username="ana"))
  pg_session.add(UserModel(id="u2", username="bob"))
  pg_session.flush()
  return pg_session


class OwnUnit:
  """Stand-in for SyncUnitOfWork that runs on the test session and counts commits."""

  instances: list["OwnUnit"] = []

  def __init__(self, session):
    self.session = session
    self.commits = 0
    OwnUnit.instances.append(self)

  def __enter__(self):
    return self

  def __exit__(self, *exc):
    return False

  def commit(self):
    self.commits += 1
    self.session.flush()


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


# ----------------------------------------------------------------------------- save and load


def test_a_saved_key_is_loaded_back_and_never_stored_in_clear(session):
  secret_id = creds.save_user_credential("u1", "openai", "  sk-abc  ", db=session)
  assert creds.load_user_credential("u1", "openai", db=session) == "sk-abc"
  assert "sk-abc" not in session.get(UserSecretModel, secret_id).ciphertext
  row = session.query(UserProviderCredentialModel).one()
  assert (row.secret_id, row.secret_ref) == (secret_id, f"sec::{secret_id}")


@pytest.mark.parametrize("args", [("", "openai", "k"), ("u1", "", "k"), ("u1", "openai", ""), ("u1", "openai", "   ")])
def test_saving_needs_user_provider_and_a_non_blank_key(session, args):
  assert creds.save_user_credential(*args, db=session) == ""
  assert session.query(UserProviderCredentialModel).count() == 0


def test_saving_through_its_own_unit_of_work_commits_once(own_unit):
  secret_id = creds.save_user_credential("u1", "openai", "sk-abc")
  assert secret_id
  assert [unit.commits for unit in own_unit.instances] == [1]


def test_a_failed_save_is_logged_and_raised(broken_unit, caplog):
  with caplog.at_level(logging.ERROR, logger=creds.logger.name):
    with pytest.raises(RuntimeError, match="database down"):
      creds.save_user_credential("u1", "openai", "sk-abc")
  assert "Failed saving credential for user u1, provider openai: database down" in caplog.text


@pytest.mark.parametrize("user_id, provider", [("", "openai"), ("u1", "")])
def test_loading_without_user_or_provider_is_empty(session, user_id, provider):
  assert creds.load_user_credential(user_id, provider, db=session) == ""


@pytest.mark.parametrize("user_id, provider", [("", "openai"), ("u1", "")])
def test_loading_or_deleting_without_user_or_provider_never_touches_the_session(user_id, provider):
  untouched = object()
  assert creds.load_user_credential(user_id, provider, db=untouched) == ""
  assert creds.delete_user_credential(user_id, provider, db=untouched) is False


def test_a_credential_whose_reference_is_blank_still_deletes_its_secret_by_id(session):
  secret_id = creds.save_user_credential("u1", "openai", "sk-abc", db=session)
  session.query(UserProviderCredentialModel).one().secret_ref = ""
  session.flush()
  assert creds.delete_user_credential("u1", "openai", db=session) is True
  assert session.get(UserSecretModel, secret_id) is None


def test_loading_an_unconfigured_provider_is_empty(session):
  assert creds.load_user_credential("u1", "openai", db=session) == ""


def test_a_credential_without_any_secret_reference_loads_as_empty(session):
  session.add(UserProviderCredentialModel(user_id="u1", provider="openai", secret_ref=""))
  session.flush()
  assert creds.load_user_credential("u1", "openai", db=session) == ""


def test_a_legacy_encrypted_reference_is_decrypted_when_the_store_has_no_secret(session):
  session.add(UserProviderCredentialModel(user_id="u1", provider="openai", secret_ref=encrypt_secret("legacy-key")))
  session.flush()
  assert creds.load_user_credential("u1", "openai", db=session) == "legacy-key"


def test_a_failing_secret_store_falls_back_to_the_legacy_reference_and_is_logged(session, monkeypatch, caplog):
  session.add(UserProviderCredentialModel(user_id="u1", provider="openai", secret_ref=encrypt_secret("legacy-key")))
  session.flush()

  def broken(**kwargs):
    raise RuntimeError("store down")

  monkeypatch.setattr(secret_store, "get_secret", broken)
  with caplog.at_level(logging.DEBUG, logger=creds.logger.name):
    assert creds.load_user_credential("u1", "openai", db=session) == "legacy-key"
  assert "SecretStore read error for u1/openai: store down" in caplog.text


def test_loading_through_its_own_unit_of_work_does_not_commit(own_unit, session):
  creds.save_user_credential("u1", "openai", "sk-abc", db=session)
  assert creds.load_user_credential("u1", "openai") == "sk-abc"
  assert [unit.commits for unit in own_unit.instances] == [0]


def test_a_failed_load_is_logged_and_empty(broken_unit, caplog):
  with caplog.at_level(logging.DEBUG, logger=creds.logger.name):
    assert creds.load_user_credential("u1", "openai") == ""
  assert "Failed reading credential for user u1, provider openai: database down" in caplog.text


# ----------------------------------------------------------------------------- delete


def test_deleting_removes_the_credential_and_its_secret(session):
  secret_id = creds.save_user_credential("u1", "openai", "sk-abc", db=session)
  assert creds.delete_user_credential("u1", "openai", db=session) is True
  assert session.query(UserProviderCredentialModel).count() == 0
  assert session.get(UserSecretModel, secret_id) is None


def test_deleting_an_unknown_credential_returns_false(session):
  assert creds.delete_user_credential("u1", "openai", db=session) is False


@pytest.mark.parametrize("user_id, provider", [("", "openai"), ("u1", "")])
def test_deleting_without_user_or_provider_returns_false(session, user_id, provider):
  assert creds.delete_user_credential(user_id, provider, db=session) is False


def test_a_credential_that_has_no_secret_reference_is_still_deleted(session):
  session.add(UserProviderCredentialModel(user_id="u1", provider="openai", secret_ref=""))
  session.flush()
  assert creds.delete_user_credential("u1", "openai", db=session) is True


def test_a_failing_secret_deletion_is_logged_and_the_credential_is_still_deleted(session, monkeypatch, caplog):
  creds.save_user_credential("u1", "openai", "sk-abc", db=session)

  def broken(*args, **kwargs):
    raise RuntimeError("cannot delete")

  monkeypatch.setattr(secret_store, "delete_secret", broken)
  with caplog.at_level(logging.DEBUG, logger=creds.logger.name):
    assert creds.delete_user_credential("u1", "openai", db=session) is True
  assert "Could not delete secret entity: cannot delete" in caplog.text


def test_deleting_through_its_own_unit_of_work_commits_once(own_unit, session):
  creds.save_user_credential("u1", "openai", "sk-abc", db=session)
  assert creds.delete_user_credential("u1", "openai") is True
  assert [unit.commits for unit in own_unit.instances] == [1]


def test_a_failed_delete_is_logged_and_raised(broken_unit, caplog):
  with caplog.at_level(logging.ERROR, logger=creds.logger.name):
    with pytest.raises(RuntimeError, match="database down"):
      creds.delete_user_credential("u1", "openai")
  assert "Failed deleting credential for u1/openai: database down" in caplog.text


# ----------------------------------------------------------------------------- list and validation


def test_listing_shows_the_configured_providers_without_secrets(session):
  creds.save_user_credential("u1", "openai", "sk-abc", db=session)
  creds.save_user_credential("u2", "groq", "gk-xyz", db=session)
  assert [item["provider"] for item in creds.list_user_credentials_info("u1", db=session)] == ["openai"]
  assert "sk-abc" not in str(creds.list_user_credentials_info("u1", db=session))


def test_listing_without_a_user_is_empty(session):
  assert creds.list_user_credentials_info("", db=session) == []


def test_listing_through_its_own_unit_of_work(own_unit, session):
  creds.save_user_credential("u1", "openai", "sk-abc", db=session)
  assert [item["provider"] for item in creds.list_user_credentials_info("u1")] == ["openai"]


def test_a_failed_listing_is_logged_and_empty(broken_unit, caplog):
  with caplog.at_level(logging.DEBUG, logger=creds.logger.name):
    assert creds.list_user_credentials_info("u1") == []
  assert "Failed listing credentials for u1: database down" in caplog.text


def test_validation_results_are_recorded_on_the_credential(session):
  creds.save_user_credential("u1", "openai", "sk-abc", db=session)
  creds.update_credential_validation("u1", "openai", "invalid", "bad key", db=session)
  cred = IntegrationRepository(session=session).get_user_credential("u1", "openai")
  assert (cred["status"], cred["validation_error"]) == ("invalid", "bad key")
  assert cred["last_validated_at"] is not None


def test_validation_through_its_own_unit_of_work_commits_once(own_unit, session):
  creds.save_user_credential("u1", "openai", "sk-abc", db=session)
  creds.update_credential_validation("u1", "openai", "active")
  assert [unit.commits for unit in own_unit.instances] == [1]


def test_a_failed_validation_update_is_logged_and_swallowed(broken_unit, caplog):
  with caplog.at_level(logging.DEBUG, logger=creds.logger.name):
    assert creds.update_credential_validation("u1", "openai", "active") is None
  assert "Failed updating credential validation: database down" in caplog.text


# ----------------------------------------------------------------------------- all keys


def test_all_user_keys_are_loaded_under_their_provider_names(session):
  creds.save_user_credential("u1", "openai", "sk-abc", db=session)
  creds.save_user_credential("u1", "deepseek", "ds-1", db=session)
  assert creds.load_all_user_credentials("u1", db=session) == {"openai_api_key": "sk-abc", "deepseek_api_key": "ds-1"}


def test_loading_all_keys_without_a_user_is_empty(session):
  assert creds.load_all_user_credentials("", db=session) == {}
