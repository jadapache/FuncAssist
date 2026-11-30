from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.interfaces.mcp_access_repository import IMcpAccessRepository
from app.db.models import McpClientGrantModel, McpClientModel

_CLIENT_FIELDS = ("name", "status", "classification_ceiling")
_CLIENT_LISTS = {"allowed_scopes": "allowed_scopes_json", "allowed_origins": "allowed_origins_json"}


class McpAccessRepository(IMcpAccessRepository):
  """SQLAlchemy implementation."""

  def __init__(self, session: AsyncSession) -> None:
    self.session = session

  async def create_client(
    self,
    name: str,
    oauth_client_id: str,
    allowed_scopes: List[str],
    allowed_origins: List[str],
    classification_ceiling: str,
    created_by: Optional[str],
  ) -> Dict[str, Any]:
    model = McpClientModel(
      name=name.strip(),
      oauth_client_id=oauth_client_id.strip(),
      status="approved",
      classification_ceiling=classification_ceiling,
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

  async def find_client_by_oauth_id(self, oauth_client_id: str) -> Optional[Dict[str, Any]]:
    stmt = select(McpClientModel).where(McpClientModel.oauth_client_id == oauth_client_id)
    model = (await self.session.execute(stmt)).scalar_one_or_none()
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
    await self.session.delete(model)
    await self.session.flush()
    return True

  async def _grant(self, user_id: str, client_id: str) -> Optional[McpClientGrantModel]:
    stmt = select(McpClientGrantModel).where(
      McpClientGrantModel.user_id == user_id, McpClientGrantModel.client_id == client_id
    )
    return (await self.session.execute(stmt)).scalar_one_or_none()

  async def get_grant(self, user_id: str, client_id: str) -> Optional[Dict[str, Any]]:
    grant = await self._grant(user_id, client_id)
    return grant.to_dict() if grant else None

  async def record_use(self, user_id: str, client_id: str, when: datetime) -> bool:
    grant = await self._grant(user_id, client_id)
    if grant is None:
      grant = McpClientGrantModel(user_id=user_id, client_id=client_id)
      self.session.add(grant)
    if grant.revoked_at is not None:
      return False
    grant.last_used_at = when
    await self.session.flush()
    return True

  async def list_grants(self, user_id: str) -> List[Dict[str, Any]]:
    stmt = (
      select(McpClientGrantModel, McpClientModel)
      .join(McpClientModel, McpClientModel.id == McpClientGrantModel.client_id)
      .where(McpClientGrantModel.user_id == user_id)
      .order_by(McpClientModel.name)
    )
    rows = (await self.session.execute(stmt)).all()
    return [
      {**grant.to_dict(), "client_name": client.name, "client_status": client.status,
       "scopes": client.to_dict()["allowed_scopes"], "classification_ceiling": client.classification_ceiling}
      for grant, client in rows
    ]

  async def revoke_grant(self, user_id: str, client_id: str, when: datetime) -> bool:
    grant = await self._grant(user_id, client_id)
    if grant is None or grant.revoked_at is not None:
      return False
    grant.revoked_at = when
    await self.session.flush()
    return True

  async def restore_grant(self, user_id: str, client_id: str) -> bool:
    grant = await self._grant(user_id, client_id)
    if grant is None or grant.revoked_at is None:
      return False
    grant.revoked_at = None
    await self.session.flush()
    return True
