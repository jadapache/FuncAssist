from __future__ import annotations

import uuid
from typing import Any, Dict, List, Optional

from sqlalchemy import select

from app.db.models import ProjectMemberModel, ProjectModel
from app.db.repositories.queries import AsyncQueries


def _member_of(project_id: str, user_id: str):
  return select(ProjectMemberModel).where(
    ProjectMemberModel.project_id == project_id,
    ProjectMemberModel.user_id == user_id,
  )


class ProjectRepository(AsyncQueries):
  """Projects and their members (PostgreSQL, SQLAlchemy)."""

  async def list_all(self) -> List[Dict[str, Any]]:
    return await self._all_dicts(select(ProjectModel).order_by(ProjectModel.name))

  async def list_for_user(self, user_id: str) -> List[Dict[str, Any]]:
    stmt = (
      select(ProjectModel)
      .join(ProjectMemberModel, ProjectMemberModel.project_id == ProjectModel.id)
      .where(ProjectMemberModel.user_id == user_id)
      .order_by(ProjectModel.name)
    )
    return await self._all_dicts(stmt)

  async def member_project_ids(self, user_id: str) -> List[str]:
    stmt = select(ProjectMemberModel.project_id).where(ProjectMemberModel.user_id == user_id)
    return [row for row in (await self.session.execute(stmt)).scalars().all()]

  async def get(self, project_id: str) -> Optional[Dict[str, Any]]:
    return await self._first_dict(select(ProjectModel).where(ProjectModel.id == project_id))

  async def get_by_key(self, key: str) -> Optional[Dict[str, Any]]:
    return await self._first_dict(select(ProjectModel).where(ProjectModel.key == key))

  async def create(self, *, key: str, name: str, description: str = "", created_by: str | None = None) -> Dict[str, Any]:
    project = ProjectModel(id=str(uuid.uuid4()), key=key, name=name, description=description, created_by=created_by)
    return await self._add_saved_dict(project)

  async def update(self, project_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
    project = await self._first(select(ProjectModel).where(ProjectModel.id == project_id))
    if not project:
      return None
    for name in ("name", "description", "archived"):
      if name in fields and fields[name] is not None:
        setattr(project, name, fields[name])
    return await self._saved_dict(project)

  async def list_members(self, project_id: str) -> List[Dict[str, Any]]:
    stmt = select(ProjectMemberModel).where(ProjectMemberModel.project_id == project_id)
    return await self._all_dicts(stmt)

  async def get_member(self, project_id: str, user_id: str) -> Optional[Dict[str, Any]]:
    return await self._first_dict(_member_of(project_id, user_id))

  async def set_member(self, project_id: str, user_id: str, role: str = "editor") -> Dict[str, Any]:
    """Add the user to the project, or change their role when already a member."""
    member = await self._first(_member_of(project_id, user_id))
    if member:
      member.role = role
      return await self._saved_dict(member)
    member = ProjectMemberModel(id=str(uuid.uuid4()), project_id=project_id, user_id=user_id, role=role)
    return await self._add_saved_dict(member)

  async def remove_member(self, project_id: str, user_id: str) -> bool:
    return await self._remove_first(_member_of(project_id, user_id))
