"""External MCP clients: the administrator approves them and sets the most sensitive data each may receive.

Users see the clients they are connected through and can revoke or restore each connection
(docs/SECURITY_MCP_EXTERNAL_AGENTS.md, M3 and M8). Authentication itself belongs to the identity provider.
"""

from __future__ import annotations

import asyncio
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.exc import IntegrityError

from app.ai.logging import log_security_event
from app.api.deps import get_current_admin_user, get_current_user, get_mcp_access_repository
from app.api.mcp_auth import ENABLED_SETTING
from app.core import mcp_oauth
from app.core.mcp_access import AccessError, DEFAULT_CEILING, normalize_ceiling, normalize_scopes
from app.core.settings import get_settings
from app.core.storage_settings import get_setting, set_setting
from app.db.interfaces import IMcpAccessRepository

NOT_FOUND = "Cliente MCP no encontrado."
DUPLICATE = "Ya existe un cliente con ese nombre o identificador."
_ORIGIN = re.compile(r"^https://[^/\s?#]+$")

router = APIRouter(prefix="/mcp-clients", tags=["mcp-clients"], dependencies=[Depends(get_current_admin_user)])
connections_router = APIRouter(prefix="/me/mcp-connections", tags=["mcp-connections"])


def _scopes(values: List[str]) -> List[str]:
  try:
    return normalize_scopes(values)
  except AccessError as exc:
    raise ValueError(str(exc)) from exc


def _ceiling(value: str) -> str:
  try:
    return normalize_ceiling(value)
  except AccessError as exc:
    raise ValueError(str(exc)) from exc


def _origins(values: List[str]) -> List[str]:
  cleaned = [v.strip().rstrip("/") for v in values]
  bad = [v for v in cleaned if not _ORIGIN.match(v)]
  if bad:
    raise ValueError("Los orígenes deben ser https://host sin ruta.")
  return cleaned


class ClientCreate(BaseModel):
  name: str = Field(min_length=1, max_length=100)
  oauth_client_id: str = Field(min_length=1, max_length=200, pattern=r"^\S+$")
  allowed_scopes: List[str] = Field(default_factory=list, max_length=10)
  allowed_origins: List[str] = Field(default_factory=list, max_length=20)
  classification_ceiling: str = DEFAULT_CEILING

  _check_scopes = field_validator("allowed_scopes")(_scopes)
  _check_origins = field_validator("allowed_origins")(_origins)
  _check_ceiling = field_validator("classification_ceiling")(_ceiling)


class ClientUpdate(BaseModel):
  name: Optional[str] = Field(default=None, min_length=1, max_length=100)
  status: Optional[str] = Field(default=None, pattern=r"^(approved|disabled)$")
  allowed_scopes: Optional[List[str]] = Field(default=None, max_length=10)
  allowed_origins: Optional[List[str]] = Field(default=None, max_length=20)
  classification_ceiling: Optional[str] = None

  @field_validator("allowed_scopes")
  @classmethod
  def _check_scopes(cls, value: Optional[List[str]]) -> Optional[List[str]]:
    return None if value is None else _scopes(value)

  @field_validator("allowed_origins")
  @classmethod
  def _check_origins(cls, value: Optional[List[str]]) -> Optional[List[str]]:
    return None if value is None else _origins(value)

  @field_validator("classification_ceiling")
  @classmethod
  def _check_ceiling(cls, value: Optional[str]) -> Optional[str]:
    return None if value is None else _ceiling(value)


class SwitchBody(BaseModel):
  enabled: bool


def _audit(admin: Dict[str, Any], action: str, **fields: Any) -> None:
  log_security_event("mcp_client_admin", user=admin.get("id"), action=action, **fields)


def _switch_state() -> Dict[str, Any]:
  config = mcp_oauth.load_config(get_settings())
  return {
    "enabled": bool(get_setting(ENABLED_SETTING, False)),
    "configured": config is not None,
    "issuer": config.issuer if config else None,
    "audience": config.audience if config else None,
  }


@router.get("/status")
async def get_status() -> Dict[str, Any]:
  return await asyncio.to_thread(_switch_state)


@router.put("/status")
async def set_status(body: SwitchBody, admin: Dict[str, Any] = Depends(get_current_admin_user)) -> Dict[str, Any]:
  state = await asyncio.to_thread(_switch_state)
  if body.enabled and not state["configured"]:
    raise HTTPException(
      status_code=status.HTTP_409_CONFLICT,
      detail="Configura primero el proveedor de identidad (MCP_OAUTH_ISSUER y MCP_OAUTH_JWKS_URL, ambos HTTPS).",
    )
  await asyncio.to_thread(set_setting, ENABLED_SETTING, body.enabled)
  _audit(admin, "switch", enabled=body.enabled)
  return {**state, "enabled": body.enabled}


@router.get("")
async def list_clients(repo: IMcpAccessRepository = Depends(get_mcp_access_repository)) -> List[Dict[str, Any]]:
  return await repo.list_clients()


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_client(
  body: ClientCreate,
  admin: Dict[str, Any] = Depends(get_current_admin_user),
  repo: IMcpAccessRepository = Depends(get_mcp_access_repository),
) -> Dict[str, Any]:
  try:
    client = await repo.create_client(
      body.name, body.oauth_client_id, body.allowed_scopes, body.allowed_origins, body.classification_ceiling, admin.get("id")
    )
  except IntegrityError as exc:
    raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=DUPLICATE) from exc
  _audit(admin, "create", client=client["id"], ceiling=client["classification_ceiling"], scopes=client["allowed_scopes"])
  return client


@router.patch("/{client_id}")
async def update_client(
  client_id: str,
  body: ClientUpdate,
  admin: Dict[str, Any] = Depends(get_current_admin_user),
  repo: IMcpAccessRepository = Depends(get_mcp_access_repository),
) -> Dict[str, Any]:
  try:
    client = await repo.update_client(client_id, body.model_dump(exclude_none=True))
  except IntegrityError as exc:
    raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=DUPLICATE) from exc
  if client is None:
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NOT_FOUND)
  _audit(admin, "update", client=client_id, changed=sorted(body.model_dump(exclude_none=True)))
  return client


@router.delete("/{client_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_client(
  client_id: str,
  admin: Dict[str, Any] = Depends(get_current_admin_user),
  repo: IMcpAccessRepository = Depends(get_mcp_access_repository),
) -> None:
  if not await repo.delete_client(client_id):
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NOT_FOUND)
  _audit(admin, "delete", client=client_id)


@connections_router.get("")
async def list_connections(
  user: Dict[str, Any] = Depends(get_current_user),
  repo: IMcpAccessRepository = Depends(get_mcp_access_repository),
) -> List[Dict[str, Any]]:
  return await repo.list_grants(user["id"])


@connections_router.delete("/{client_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_connection(
  client_id: str,
  user: Dict[str, Any] = Depends(get_current_user),
  repo: IMcpAccessRepository = Depends(get_mcp_access_repository),
) -> None:
  if not await repo.revoke_grant(user["id"], client_id, datetime.now(timezone.utc)):
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NOT_FOUND)
  log_security_event("mcp_connection", user=user["id"], client=client_id, action="revoke")


@connections_router.post("/{client_id}/restore", status_code=status.HTTP_204_NO_CONTENT)
async def restore_connection(
  client_id: str,
  user: Dict[str, Any] = Depends(get_current_user),
  repo: IMcpAccessRepository = Depends(get_mcp_access_repository),
) -> None:
  if not await repo.restore_grant(user["id"], client_id):
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NOT_FOUND)
  log_security_event("mcp_connection", user=user["id"], client=client_id, action="restore")
