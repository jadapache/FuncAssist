"""Authentication of external agents on the MCP endpoint.

Only `Authorization: Bearer` is read, never the session cookie, so a browser that is logged in to
FuncAssist cannot be used to reach the endpoint. Each request is checked from scratch against the
database, so disabling a client or revoking a connection takes effect on the next call.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import Depends, HTTPException, Request, status

from app.ai.logging import log_security_event
from app.api.deps import get_mcp_access_repository, get_user_repository
from app.core import mcp_limits, mcp_oauth
from app.core.mcp_access import Principal, effective_scopes
from app.core.settings import get_settings
from app.core.storage_settings import get_setting
from app.db.interfaces import IMcpAccessRepository, IUserRepository

logger = logging.getLogger(__name__)

ENABLED_SETTING = "mcp_external_enabled"

_resolver_cache: dict[mcp_oauth.OAuthConfig, mcp_oauth.KeyResolver] = {}


def _key_resolver(config: mcp_oauth.OAuthConfig) -> mcp_oauth.KeyResolver:
  if config not in _resolver_cache:
    _resolver_cache[config] = mcp_oauth.jwks_key_resolver(config)
  return _resolver_cache[config]


def _deny(code: int, config: Optional[mcp_oauth.OAuthConfig], reason: str, **audit: Any) -> HTTPException:
  log_security_event("mcp_auth", decision="denied", reason=reason, **audit)
  headers = {"WWW-Authenticate": mcp_oauth.challenge(config)} if code == status.HTTP_401_UNAUTHORIZED else None
  message = "Credenciales no válidas." if code == status.HTTP_401_UNAUTHORIZED else "Acceso no permitido."
  return HTTPException(status_code=code, detail=message, headers=headers)


async def authenticate(
  authorization: Optional[str],
  *,
  config: Optional[mcp_oauth.OAuthConfig],
  enabled: bool,
  resolve_key: mcp_oauth.KeyResolver,
  access: IMcpAccessRepository,
  users: IUserRepository,
  now: Optional[datetime] = None,
) -> Principal:
  """The caller's principal, or an HTTP error. The reason of a refusal goes to the audit log, not to the caller."""
  if not enabled or config is None:
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No encontrado.")
  token = mcp_oauth.extract_bearer(authorization)
  if token is None:
    raise _deny(status.HTTP_401_UNAUTHORIZED, config, "missing_bearer")
  try:
    claims = await asyncio.to_thread(mcp_oauth.validate_access_token, token, config, resolve_key)
  except mcp_oauth.TokenRejected as exc:
    raise _deny(status.HTTP_401_UNAUTHORIZED, config, exc.reason) from exc

  client = await access.find_client_by_oauth_id(claims.client)
  if client is None or client["status"] != "approved":
    raise _deny(status.HTTP_403_FORBIDDEN, config, "client_not_approved", client=claims.client)
  user = await users.get_by_username(claims.user)
  if not user or user.get("status") != "approved":
    raise _deny(status.HTTP_403_FORBIDDEN, config, "user_not_approved", client=client["id"])
  scopes = effective_scopes(claims.scopes, client["allowed_scopes"])
  if not scopes:
    raise _deny(status.HTTP_403_FORBIDDEN, config, "no_scope", client=client["id"], user=user["id"])
  if not await access.record_use(user["id"], client["id"], now or datetime.now(timezone.utc)):
    raise _deny(status.HTTP_403_FORBIDDEN, config, "connection_revoked", client=client["id"], user=user["id"])
  return Principal(
    user_id=user["id"],
    client_id=client["id"],
    oauth_client_id=client["oauth_client_id"],
    scopes=scopes,
    ceiling=client["classification_ceiling"],
    allowed_origins=tuple(client.get("allowed_origins") or ()),
  )


async def get_mcp_principal(
  request: Request,
  access: IMcpAccessRepository = Depends(get_mcp_access_repository),
  users: IUserRepository = Depends(get_user_repository),
) -> Principal:
  """FastAPI dependency for the MCP endpoint."""
  settings = get_settings()
  config = mcp_oauth.load_config(settings)
  enabled = bool(await asyncio.to_thread(get_setting, ENABLED_SETTING, False))
  try:
    return await authenticate(
      request.headers.get("authorization"),
      config=config,
      enabled=enabled,
      resolve_key=_key_resolver(config) if config else (lambda _t: None),
      access=access,
      users=users,
    )
  except HTTPException as exc:
    if exc.status_code in (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN):
      source = request.client.host if request.client else "unknown"
      if mcp_limits.denials.record(f"auth:{source}"):
        log_security_event("mcp_alert", reason="repeated_auth_failures", key=f"auth:{source}", threshold=mcp_limits.ALERT_DENIALS)
    raise
