"""User provider credentials persistence (Entity: user_provider_credentials).

Stores and retrieves encrypted API keys per user and external AI provider
using SecretStore with AES-256-GCM authenticated encryption.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, List, Optional

from app.core.secret_store import secret_store
from app.core.secrets import decrypt_secret
from app.db.repositories.integration_repository import IntegrationRepository

logger = logging.getLogger(__name__)

PROVIDERS = ("openai", "claude", "groq", "gemini", "openrouter", "deepseek")


def _reraise(message: str, *args: Any) -> Callable[[Exception], Any]:
  """Failure handler that logs an error and lets the exception propagate."""

  def handle(exc: Exception) -> Any:
    logger.error(message + ": %s", *args, exc)
    raise exc

  return handle


def _fallback(default: Any, message: str, *args: Any) -> Callable[[Exception], Any]:
  """Failure handler that logs at debug level and answers a default."""

  def handle(exc: Exception) -> Any:
    logger.debug(message + ": %s", *args, exc)
    return default

  return handle


def _in_session(work: Callable[[Any], Any], db: Optional[Any], on_error: Callable[[Exception], Any], commit: bool = False) -> Any:
  """Run work on the caller's session, or on its own unit of work that commits when asked."""
  if db is not None:
    return work(db)
  try:
    from app.db.unit_of_work import SyncUnitOfWork
    with SyncUnitOfWork() as uow:
      result = work(uow.session)
      if commit:
        uow.commit()
      return result
  except Exception as exc:
    return on_error(exc)


def save_user_credential(
  user_id: str,
  provider: str,
  raw_key: str,
  db: Optional[Any] = None,
) -> str:
  """Store an encrypted API key credential for a user and provider."""
  if not user_id or not provider or not raw_key or not raw_key.strip():
    return ""

  def persist(session: Any) -> str:
    secret_id = secret_store.create_secret(
      user_id=user_id,
      purpose=f"byok_{provider}",
      plain_value=raw_key.strip(),
      db=session,
    )
    IntegrationRepository(session=session).save_user_credential(
      user_id=user_id,
      provider=provider,
      secret_id=secret_id,
      secret_ref=f"sec::{secret_id}",
    )
    return secret_id

  failure = _reraise("Failed saving credential for user %s, provider %s", user_id, provider)
  return _in_session(persist, db, failure, commit=True)


def _read_secret(user_id: str, provider: str, ref_or_id: str, session: Any) -> str:
  """Read a stored secret, treating any store failure as no value."""
  try:
    return secret_store.get_secret(
      user_id=user_id,
      secret_id_or_ref=ref_or_id,
      purpose=f"byok_{provider}",
      db=session,
    )
  except Exception as exc:
    logger.debug("SecretStore read error for %s/%s: %s", user_id, provider, exc)
    return ""


def load_user_credential(user_id: str, provider: str, db: Optional[Any] = None) -> str:
  """Retrieve and decrypt an API key credential for a user and provider."""
  if not user_id or not provider:
    return ""

  def read(session: Any) -> str:
    cred = IntegrationRepository(session=session).get_user_credential(user_id, provider)
    ref_or_id = cred and (cred.get("secret_id") or cred.get("secret_ref"))
    if not ref_or_id:
      return ""
    return _read_secret(user_id, provider, ref_or_id, session) or decrypt_secret(cred.get("secret_ref"))

  failure = _fallback("", "Failed reading credential for user %s, provider %s", user_id, provider)
  return _in_session(read, db, failure)


def _drop_secret(user_id: str, secret_ref: Optional[str], session: Any) -> None:
  """Delete the secret entity behind a credential, tolerating failures."""
  if not secret_ref:
    return
  try:
    secret_store.delete_secret(user_id, secret_ref, db=session)
  except Exception as exc:
    logger.debug("Could not delete secret entity: %s", exc)


def delete_user_credential(user_id: str, provider: str, db: Optional[Any] = None) -> bool:
  """Delete a provider credential and its associated secret."""
  if not user_id or not provider:
    return False

  def delete(session: Any) -> bool:
    repo = IntegrationRepository(session=session)
    cred = repo.get_user_credential(user_id, provider)
    if not cred:
      return False
    _drop_secret(user_id, cred.get("secret_id") or cred.get("secret_ref"), session)
    return repo.delete_user_credential(user_id, provider)

  failure = _reraise("Failed deleting credential for %s/%s", user_id, provider)
  return _in_session(delete, db, failure, commit=True)


def list_user_credentials_info(user_id: str, db: Optional[Any] = None) -> List[dict[str, Any]]:
  """List public, non-secret metadata of configured provider credentials."""
  if not user_id:
    return []

  def list_all(session: Any) -> List[dict[str, Any]]:
    return IntegrationRepository(session=session).list_user_credentials(user_id)

  return _in_session(list_all, db, _fallback([], "Failed listing credentials for %s", user_id))


def update_credential_validation(
  user_id: str,
  provider: str,
  status: str,
  error_msg: Optional[str] = None,
  db: Optional[Any] = None,
) -> None:
  """Update last validation timestamp and result without storing secret details."""

  def update(session: Any) -> None:
    IntegrationRepository(session=session).update_credential_validation(user_id, provider, status, error_msg)

  _in_session(update, db, _fallback(None, "Failed updating credential validation"), commit=True)


def load_all_user_credentials(user_id: str, db: Optional[Any] = None) -> dict[str, str]:
  """Retrieve and decrypt all provider API keys for a user."""
  if not user_id:
    return {}
  loaded = {provider: load_user_credential(user_id, provider, db=db) for provider in PROVIDERS}
  return {f"{provider}_api_key": value for provider, value in loaded.items() if value}
