"""SecretStore implementation providing AES-256-GCM authenticated encryption for user secrets.

Complies with OWASP Secrets Management & Cryptographic Storage recommendations:
- Isolated per user and purpose with Authenticated Additional Data (AAD)
- Random 96-bit (12-byte) nonce per encryption
- Authenticity verification on decryption
- Safe error handling without logging or leaking secrets
"""

from __future__ import annotations

import base64
import logging
import secrets
import uuid
from contextlib import contextmanager
from typing import Any, Generator, Optional

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.secrets import decrypt_secret, get_aesgcm, is_encrypted
from app.db.interfaces.secret_repository import IUserSecretRepository
from app.db.repositories.secret_repository import UserSecretRepository

logger = logging.getLogger(__name__)

SECRET_REF_PREFIX = "sec::"
CURRENT_KEY_VERSION = 1


def _get_aesgcm() -> AESGCM:
  """Return an AESGCM cipher initialized with the derived 256-bit master key."""
  return get_aesgcm()


def _make_aad(user_id: str, purpose: str, secret_id: str) -> bytes:
  """Build Authenticated Additional Data binding ciphertext to user, purpose and id."""
  return f"{user_id}:{purpose}:{secret_id}".encode("utf-8")


def _extract_secret_id(secret_id_or_ref: str) -> str:
  """Normalize a secret reference or raw UUID to a secret id."""
  if not secret_id_or_ref:
    return ""
  if secret_id_or_ref.startswith(SECRET_REF_PREFIX):
    return secret_id_or_ref[len(SECRET_REF_PREFIX):]
  return secret_id_or_ref.strip()


def _encrypt(user_id: str, purpose: str, secret_id: str, plain_value: str) -> tuple[str, str]:
  """Encrypt a value under a fresh nonce and return base64 ciphertext and nonce."""
  nonce = secrets.token_bytes(12)
  aad = _make_aad(user_id, purpose, secret_id)
  ciphertext = _get_aesgcm().encrypt(nonce, plain_value.encode("utf-8"), aad)
  return base64.b64encode(ciphertext).decode("utf-8"), base64.b64encode(nonce).decode("utf-8")


def _decrypt_record(record: dict[str, Any], user_id: str) -> str:
  """Decrypt a secret record with AES-256-GCM verification."""
  try:
    nonce = base64.b64decode(record["nonce"])
    ciphertext = base64.b64decode(record["ciphertext"])
    aad = _make_aad(user_id, record["purpose"], record["id"])
    return _get_aesgcm().decrypt(nonce, ciphertext, aad).decode("utf-8")
  except Exception as exc:
    logger.warning("Decryption failed for secret %s: %s", record.get("id"), exc)
    return ""


def _owned_by(record: Optional[dict[str, Any]], user_id: str) -> bool:
  """Tell whether the record exists and belongs to the user."""
  return bool(record) and record.get("user_id") == user_id


def _commit(uow: Optional[Any]) -> None:
  """Commit when the scope owns a unit of work; a caller-provided session commits itself."""
  if uow:
    uow.commit()


def _require_owner(repo: IUserSecretRepository, uow: Optional[Any], record: dict[str, Any], user_id: str, secret_id: str) -> None:
  """Audit and refuse access to a secret that belongs to another user."""
  if record.get("user_id") == user_id:
    return
  repo.record_audit_event(user_id=user_id, action="secret_access_denied", resource_type="secret", resource_id=secret_id)
  _commit(uow)
  raise PermissionError("Unauthorized access to requested secret")


class SecretStore:
  """Manages encrypted secrets lifecycle in the user_secrets database table."""

  def __init__(self, repo_factory: Optional[Any] = None) -> None:
    self.repo_factory = repo_factory

  @contextmanager
  def _uow_scope(
    self, db: Optional[Any] = None
  ) -> Generator[tuple[IUserSecretRepository, Optional[Any]], None, None]:
    """Provide repository and UoW context with guaranteed rollback on exceptions and cleanup."""
    if db is not None:
      yield UserSecretRepository(session=db), None
      return

    if self.repo_factory:
      yield self.repo_factory(), None
      return

    from app.db.unit_of_work import SyncUnitOfWork

    with SyncUnitOfWork() as uow:
      yield uow.secrets, uow

  def create_secret(
    self,
    user_id: str,
    purpose: str,
    plain_value: str,
    db: Optional[Any] = None,
  ) -> str:
    """Encrypt and persist a secret, returning its unique secret id."""
    if not user_id or not purpose or not plain_value:
      raise ValueError("user_id, purpose, and plain_value are required")

    secret_id = str(uuid.uuid4())
    b64_cipher, b64_nonce = _encrypt(user_id, purpose, secret_id, plain_value)
    with self._uow_scope(db) as (repo, uow):
      repo.create(
        secret_id=secret_id,
        user_id=user_id,
        purpose=purpose,
        ciphertext=b64_cipher,
        nonce=b64_nonce,
        key_version=CURRENT_KEY_VERSION,
      )
      _commit(uow)
    return secret_id

  def get_secret(
    self,
    user_id: str,
    secret_id_or_ref: str,
    purpose: Optional[str] = None,
    db: Optional[Any] = None,
  ) -> str:
    """Retrieve and decrypt a secret, verifying ownership and optional purpose."""
    if not user_id or not secret_id_or_ref:
      return ""
    if is_encrypted(secret_id_or_ref):
      return decrypt_secret(secret_id_or_ref)

    secret_id = _extract_secret_id(secret_id_or_ref)
    with self._uow_scope(db) as (repo, uow):
      record = repo.get_by_id(secret_id)
      if not record:
        return ""
      _require_owner(repo, uow, record, user_id, secret_id)
      if purpose and record.get("purpose") != purpose:
        raise ValueError("Secret purpose mismatch")
      return _decrypt_record(record, user_id)

  def rotate_secret(
    self,
    user_id: str,
    secret_id_or_ref: str,
    new_plain_value: str,
    db: Optional[Any] = None,
  ) -> str:
    """Rotate an existing secret with a fresh nonce and ciphertext."""
    if not user_id or not secret_id_or_ref or not new_plain_value:
      raise ValueError("Invalid parameters for rotate_secret")

    secret_id = _extract_secret_id(secret_id_or_ref)
    with self._uow_scope(db) as (repo, uow):
      record = repo.get_by_id(secret_id)
      if not _owned_by(record, user_id):
        raise PermissionError("Secret not found or access denied")
      b64_cipher, b64_nonce = _encrypt(user_id, record["purpose"], secret_id, new_plain_value)
      repo.update_ciphertext(
        secret_id=secret_id,
        user_id=user_id,
        ciphertext=b64_cipher,
        nonce=b64_nonce,
        key_version=CURRENT_KEY_VERSION,
      )
      _commit(uow)
      return secret_id

  def delete_secret(
    self,
    user_id: str,
    secret_id_or_ref: str,
    db: Optional[Any] = None,
  ) -> bool:
    """Delete a secret from persistent storage if owned by user."""
    if not user_id or not secret_id_or_ref:
      return False

    secret_id = _extract_secret_id(secret_id_or_ref)
    with self._uow_scope(db) as (repo, uow):
      record = repo.get_by_id(secret_id)
      if not record:
        return False
      if record.get("user_id") != user_id:
        raise PermissionError("Cannot delete secret owned by another user")
      deleted = repo.delete(secret_id, user_id)
      _commit(uow)
      return deleted

  def validate_secret_access(
    self,
    user_id: str,
    secret_id_or_ref: str,
    expected_purpose: Optional[str] = None,
    db: Optional[Any] = None,
  ) -> bool:
    """Check if the secret exists and belongs to the specified user."""
    secret_id = _extract_secret_id(secret_id_or_ref)
    with self._uow_scope(db) as (repo, _):
      record = repo.get_by_id(secret_id)
      if not _owned_by(record, user_id):
        return False
      return not expected_purpose or record.get("purpose") == expected_purpose


# Singleton accessor
secret_store = SecretStore()
