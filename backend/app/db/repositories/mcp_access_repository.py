from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.interfaces.mcp_access_repository import IMcpAccessRepository
from app.db.models import McpAccessTokenModel, McpClientModel

_CLIENT_FIELDS = ("name", "status")
_CLIENT_LISTS = {"allowed_scopes": "allowed_scopes_json", "allowed_origins": "allowed_origins_json"}


class McpAccessRepository(IMcpAccessRepository):
  """SQLAlchemy implementation. Tokens are looked up by hash and never leave in clear text."""

  def __init__(self, session: AsyncSession) -> None:
    self.session = session

  async def create_client(
    self, name: str, allowed_scopes: List[str], allowed_origins: List[str], created_by: Optional[str]
  ) -> Dict[str, Any]:
    model = McpClientModel(
      name=name.strip(),
      status="approved",
      allowed_scopes_json=json.dumps(sorted(set(allowed_scopes))),
      allowed_origins_json=json.dumps(sorted(set(allowed_origins))),
      created_by=created_by,
    )
    self.session.add(model)
    await self.session.flush()
    await self.session.refresh(model)
    return model.to_dict()

  async def get_client(self, client_id: str) -> Optional[Dict[str, Any]]:
    model = await self.session.get(McpClientModel, client_id)
    return model.to_dict() if model else None

  async def list_clients(self) -> List[Dict[str, Any]]:
    rows = await self.session.execute(select(McpClientModel).order_by(McpClientModel.name))
    return [m.to_dict() for m in rows.scalars().all()]

  async def update_client(self, client_id: str, updates: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    model = await self.session.get(McpClientModel, client_id)
    if not model:
      return None
    for field in _CLIENT_FIELDS:
      if updates.get(field) is not None:
        setattr(model, field, str(updates[field]).strip())
    for field, column in _CLIENT_LISTS.items():
      if updates.get(field) is not None:
        setattr(model, column, json.dumps(sorted(set(updates[field]))))
    await self.session.flush()
    await self.session.refresh(model)
    return model.to_dict()

  async def delete_client(self, client_id: str) -> bool:
    model = await self.session.get(McpClientModel, client_id)
    if not model:
      return False
    await self.revoke_client_tokens(client_id, datetime.now(timezone.utc))
    await self.session.delete(model)
    await self.session.flush()
    return True

  async def create_token(
    self,
    user_id: str,
    client_id: str,
    name: str,
    token_hash: str,
    token_prefix: str,
    scopes: List[str],
    audience: str,
    expires_at: datetime,
  ) -> Dict[str, Any]:
    model = McpAccessTokenModel(
      user_id=user_id,
      client_id=client_id,
      name=name.strip(),
      token_hash=token_hash,
      token_prefix=token_prefix,
      scopes_json=json.dumps(sorted(set(scopes))),
      audience=audience,
      expires_at=expires_at,
    )
    self.session.add(model)
    await self.session.flush()
    await self.session.refresh(model)
    return model.to_dict()

  async def find_token(self, token_hash: str) -> Optional[Dict[str, Any]]:
    stmt = (
      select(McpAccessTokenModel, McpClientModel)
      .join(McpClientModel, McpClientModel.id == McpAccessTokenModel.client_id)
      .where(McpAccessTokenModel.token_hash == token_hash)
    )
    row = (await self.session.execute(stmt)).first()
    if not row:
      return None
    token, client = row
    return {**token.to_dict(), "client_status": client.status, "client_scopes": client.to_dict()["allowed_scopes"]}

  async def list_tokens(self, user_id: str) -> List[Dict[str, Any]]:
    stmt = (
      select(McpAccessTokenModel, McpClientModel.name)
      .join(McpClientModel, McpClientModel.id == McpAccessTokenModel.client_id)
      .where(McpAccessTokenModel.user_id == user_id)
      .order_by(McpAccessTokenModel.created_at.desc())
    )
    rows = (await self.session.execute(stmt)).all()
    return [{**token.to_dict(), "client_name": client_name} for token, client_name in rows]

  async def revoke_token(self, token_id: str, user_id: Optional[str], when: datetime) -> bool:
    stmt = select(McpAccessTokenModel).where(McpAccessTokenModel.id == token_id)
    if user_id:
      stmt = stmt.where(McpAccessTokenModel.user_id == user_id)
    model = (await self.session.execute(stmt)).scalar_one_or_none()
    if not model or model.revoked_at is not None:
      return False
    model.revoked_at = when
    await self.session.flush()
    return True

  async def revoke_client_tokens(self, client_id: str, when: datetime) -> int:
    stmt = (
      update(McpAccessTokenModel)
      .where(McpAccessTokenModel.client_id == client_id, McpAccessTokenModel.revoked_at.is_(None))
      .values(revoked_at=when)
    )
    result = await self.session.execute(stmt)
    return int(result.rowcount or 0)

  async def touch_token(self, token_id: str, when: datetime) -> None:
    await self.session.execute(
      update(McpAccessTokenModel).where(McpAccessTokenModel.id == token_id).values(last_used_at=when)
    )
