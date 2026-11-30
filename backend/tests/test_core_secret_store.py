"""Encrypted per-user secrets: create, read, rotate, delete and validate, with ownership and purpose checks."""

from __future__ import annotations

import logging

import pytest

from app.core import secret_store as store_mod
from app.core.secret_store import SecretStore
from app.core.secrets import encrypt_secret


class MemoryRepo:
  def __init__(self):
    self.rows: dict[str, dict] = {}
    self.audit: list[dict] = []

  def create(self, secret_id, user_id, purpose, ciphertext, nonce, key_version):
    self.rows[secret_id] = {
      "id": secret_id, "user_id": user_id, "purpose": purpose,
      "ciphertext": ciphertext, "nonce": nonce, "key_version": key_version,
    }

  def get_by_id(self, secret_id):
    return self.rows.get(secret_id)

  def update_ciphertext(self, secret_id, user_id, ciphertext, nonce, key_version):
    self.rows[secret_id].update(ciphertext=ciphertext, nonce=nonce, key_version=key_version)

  def delete(self, secret_id, user_id):
    return self.rows.pop(secret_id, None) is not None

  def record_audit_event(self, **event):
    self.audit.append(event)


@pytest.fixture
def repo():
  return MemoryRepo()


@pytest.fixture
def store(repo):
  return SecretStore(repo_factory=lambda: repo)


def test_a_created_secret_is_read_back_by_its_owner(store):
  secret_id = store.create_secret("u1", "jira_token", "s3cret")
  assert store.get_secret("u1", secret_id) == "s3cret"


def test_a_secret_is_stored_encrypted_and_found_by_its_reference(store, repo):
  secret_id = store.create_secret("u1", "jira_token", "s3cret")
  assert "s3cret" not in repo.rows[secret_id]["ciphertext"]
  assert repo.rows[secret_id]["key_version"] == store_mod.CURRENT_KEY_VERSION
  assert store.get_secret("u1", f"sec::{secret_id}") == "s3cret"


@pytest.mark.parametrize("args", [("", "p", "v"), ("u", "", "v"), ("u", "p", "")])
def test_creating_a_secret_requires_user_purpose_and_value(store, args):
  with pytest.raises(ValueError, match="user_id, purpose, and plain_value are required"):
    store.create_secret(*args)


@pytest.mark.parametrize("user_id, ref", [("", "x"), ("u1", "")])
def test_reading_without_user_or_reference_returns_empty(store, user_id, ref):
  assert store.get_secret(user_id, ref) == ""


def test_reading_an_existing_secret_without_a_user_returns_empty_instead_of_failing(store):
  secret_id = store.create_secret("u1", "jira_token", "s3cret")
  assert store.get_secret("", secret_id) == ""


def test_a_legacy_encrypted_value_is_decrypted_without_touching_the_database(store):
  assert store.get_secret("u1", encrypt_secret("legacy")) == "legacy"


def test_an_unknown_secret_reads_as_empty(store):
  assert store.get_secret("u1", "missing") == ""


def test_another_user_cannot_read_a_secret_and_the_attempt_is_audited(store, repo):
  secret_id = store.create_secret("u1", "jira_token", "s3cret")
  with pytest.raises(PermissionError, match="Unauthorized access to requested secret"):
    store.get_secret("u2", secret_id)
  assert repo.audit == [
    {"user_id": "u2", "action": "secret_access_denied", "resource_type": "secret", "resource_id": secret_id}
  ]


def test_reading_with_another_purpose_is_refused(store):
  secret_id = store.create_secret("u1", "jira_token", "s3cret")
  with pytest.raises(ValueError, match="Secret purpose mismatch"):
    store.get_secret("u1", secret_id, purpose="other")
  assert store.get_secret("u1", secret_id, purpose="jira_token") == "s3cret"


def test_a_tampered_record_reads_as_empty_and_the_failure_is_logged(store, repo, caplog):
  secret_id = store.create_secret("u1", "jira_token", "s3cret")
  repo.rows[secret_id]["ciphertext"] = "AAAA"
  with caplog.at_level(logging.WARNING, logger=store_mod.logger.name):
    assert store.get_secret("u1", secret_id) == ""
  assert f"Decryption failed for secret {secret_id}" in caplog.text


def test_a_secret_bound_to_another_user_id_cannot_be_decrypted(store, repo):
  secret_id = store.create_secret("u1", "jira_token", "s3cret")
  repo.rows[secret_id]["user_id"] = "u2"
  assert store.get_secret("u2", secret_id) == ""


def test_rotating_replaces_the_value_and_keeps_the_id(store, repo):
  secret_id = store.create_secret("u1", "jira_token", "old")
  before = dict(repo.rows[secret_id])
  assert store.rotate_secret("u1", f"sec::{secret_id}", "new") == secret_id
  assert store.get_secret("u1", secret_id) == "new"
  assert repo.rows[secret_id]["ciphertext"] != before["ciphertext"]
  assert repo.rows[secret_id]["nonce"] != before["nonce"]


@pytest.mark.parametrize("args", [("", "x", "v"), ("u", "", "v"), ("u", "x", "")])
def test_rotating_requires_user_reference_and_value(store, args):
  with pytest.raises(ValueError, match="Invalid parameters for rotate_secret"):
    store.rotate_secret(*args)


def test_rotating_a_missing_or_foreign_secret_is_refused(store):
  secret_id = store.create_secret("u1", "jira_token", "old")
  with pytest.raises(PermissionError, match="Secret not found or access denied"):
    store.rotate_secret("u1", "missing", "new")
  with pytest.raises(PermissionError, match="Secret not found or access denied"):
    store.rotate_secret("u2", secret_id, "new")


def test_an_owner_deletes_a_secret(store, repo):
  secret_id = store.create_secret("u1", "jira_token", "s3cret")
  assert store.delete_secret("u1", secret_id) is True
  assert repo.rows == {}


@pytest.mark.parametrize("user_id, ref", [("", "x"), ("u1", ""), ("u1", "missing")])
def test_deleting_nothing_returns_false(store, user_id, ref):
  assert store.delete_secret(user_id, ref) is False


def test_deleting_an_existing_secret_without_a_user_returns_false_and_keeps_it(store, repo):
  secret_id = store.create_secret("u1", "jira_token", "s3cret")
  assert store.delete_secret("", secret_id) is False
  assert secret_id in repo.rows


def test_deleting_a_foreign_secret_is_refused_and_keeps_it(store, repo):
  secret_id = store.create_secret("u1", "jira_token", "s3cret")
  with pytest.raises(PermissionError, match="Cannot delete secret owned by another user"):
    store.delete_secret("u2", secret_id)
  assert secret_id in repo.rows


def test_validating_access_checks_owner_and_expected_purpose(store):
  secret_id = store.create_secret("u1", "jira_token", "s3cret")
  assert store.validate_secret_access("u1", secret_id) is True
  assert store.validate_secret_access("u1", secret_id, "jira_token") is True
  assert store.validate_secret_access("u1", secret_id, "other") is False
  assert store.validate_secret_access("u2", secret_id) is False
  assert store.validate_secret_access("u1", "missing") is False
  assert store.validate_secret_access("", secret_id) is False
  assert store.validate_secret_access("u1", "") is False


class FakeUow:
  def __init__(self, repo):
    self.secrets = repo
    self.commits = 0

  def __enter__(self):
    return self

  def __exit__(self, *exc):
    return False

  def commit(self):
    self.commits += 1


def test_without_a_factory_or_session_each_write_commits_its_own_unit_of_work(monkeypatch, repo):
  from app.db import unit_of_work as uow_mod

  units = []

  def make_uow():
    units.append(FakeUow(repo))
    return units[-1]

  monkeypatch.setattr(uow_mod, "SyncUnitOfWork", make_uow)
  store = SecretStore()
  secret_id = store.create_secret("u1", "jira_token", "s3cret")
  store.rotate_secret("u1", secret_id, "new")
  store.delete_secret("u1", secret_id)
  assert [unit.commits for unit in units] == [1, 1, 1]


def test_a_denied_read_commits_the_audit_event_of_its_unit_of_work(monkeypatch, repo):
  from app.db import unit_of_work as uow_mod

  units = []
  monkeypatch.setattr(uow_mod, "SyncUnitOfWork", lambda: units.append(FakeUow(repo)) or units[-1])
  store = SecretStore()
  secret_id = store.create_secret("u1", "jira_token", "s3cret")
  with pytest.raises(PermissionError):
    store.get_secret("u2", secret_id)
  assert units[-1].commits == 1
  assert len(repo.audit) == 1


def test_a_caller_session_is_wrapped_in_the_secret_repository(monkeypatch):
  session = object()
  seen = {}

  class Wrapped(MemoryRepo):
    def __init__(self, session):
      super().__init__()
      seen["session"] = session

  monkeypatch.setattr(store_mod, "UserSecretRepository", Wrapped)
  SecretStore().create_secret("u1", "jira_token", "s3cret", db=session)
  assert seen["session"] is session
