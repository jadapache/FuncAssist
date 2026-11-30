from __future__ import annotations

import uuid
from typing import Any, Dict, List, Optional
from sqlalchemy import select

from app.db.interfaces.organization_repository import IOrganizationRepository
from app.db.models import OrganizationMemberModel, OrganizationModel
from app.db.repositories.queries import AsyncQueries


def _member_of(org_id: str, user_id: str):
  return select(OrganizationMemberModel).where(
    OrganizationMemberModel.organization_id == org_id,
    OrganizationMemberModel.user_id == user_id,
  )


class OrganizationRepository(AsyncQueries, IOrganizationRepository):
  """Implementación PostgreSQL SQLAlchemy para IOrganizationRepository."""

  async def get_by_id(self, org_id: str) -> Optional[Dict[str, Any]]:
    return await self._first_dict(select(OrganizationModel).where(OrganizationModel.id == org_id))

  async def get_by_slug(self, slug: str) -> Optional[Dict[str, Any]]:
    return await self._first_dict(select(OrganizationModel).where(OrganizationModel.slug == slug))

  async def create_organization(self, name: str, slug: str) -> Dict[str, Any]:
    org = OrganizationModel(id=str(uuid.uuid4()), name=name, slug=slug)
    return await self._add_saved_dict(org)

  async def list_members(self, org_id: str) -> List[Dict[str, Any]]:
    stmt = select(OrganizationMemberModel).where(OrganizationMemberModel.organization_id == org_id)
    return await self._all_dicts(stmt)

  async def get_member(self, org_id: str, user_id: str) -> Optional[Dict[str, Any]]:
    return await self._first_dict(_member_of(org_id, user_id))

  async def add_member(self, org_id: str, user_id: str, role: str = "member") -> Dict[str, Any]:
    mem = OrganizationMemberModel(id=str(uuid.uuid4()), organization_id=org_id, user_id=user_id, role=role)
    return await self._add_saved_dict(mem)

  async def update_member_role(self, org_id: str, user_id: str, role: str) -> Optional[Dict[str, Any]]:
    mem = await self._first(_member_of(org_id, user_id))
    if not mem:
      return None
    mem.role = role
    return await self._saved_dict(mem)

  async def remove_member(self, org_id: str, user_id: str) -> bool:
    return await self._remove_first(_member_of(org_id, user_id))
