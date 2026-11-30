"""SQLAlchemy ORM-based User Repository for PostgreSQL.
"""

from __future__ import annotations

import uuid
from typing import Any, Dict, List, Optional

from sqlalchemy import func, select

from app.db.interfaces.user_repository import IUserRepository
from app.db.models import UserModel
from app.db.repositories.queries import AsyncQueries


def _user_by_id(user_id: str):
  return select(UserModel).where(UserModel.id == user_id)


def _users_with_status(status: str):
  return select(UserModel).where(UserModel.status == status).order_by(UserModel.created_at.desc())


class UserRepository(AsyncQueries, IUserRepository):
  """SQLAlchemy ORM implementation of IUserRepository targeting PostgreSQL."""

  async def get_by_id(self, user_id: str) -> Optional[Dict[str, Any]]:
    return await self._first_dict(_user_by_id(user_id))

  async def get_by_username(self, username: str) -> Optional[Dict[str, Any]]:
    return await self._first_dict(select(UserModel).where(UserModel.username == username))

  async def count(self) -> int:
    stmt = select(func.count()).select_from(UserModel)
    result = await self.session.execute(stmt)
    return int(result.scalar() or 0)

  async def create_user_with_password(
    self,
    username: str,
    password_hash: str,
    password_salt: str,
    email: str = "",
    full_name: str = "",
    role: str = "user",
    status: str = "pending",
  ) -> Dict[str, Any]:
    # Bootstrap: First registered user automatically becomes admin and approved
    is_first_user = await self.count() == 0
    display_name = full_name or username
    user = UserModel(
      id=str(uuid.uuid4()),
      username=username,
      email=email,
      full_name=display_name,
      role="admin" if is_first_user else role,
      password_hash=password_hash,
      password_salt=password_salt,
      status="approved" if is_first_user else status,
    )
    return await self._add_saved_dict(user)

  async def get_pending_users(self) -> List[Dict[str, Any]]:
    return await self._all_dicts(_users_with_status("pending"))

  async def get_approved_users(self) -> List[Dict[str, Any]]:
    return await self._all_dicts(_users_with_status("approved"))

  async def update_user_status(self, user_id: str, status: str) -> Optional[Dict[str, Any]]:
    return await self.update(user_id, {"status": status})

  async def update(self, user_id: str, updates: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not updates:
      return await self.get_by_id(user_id)

    user = await self._first(_user_by_id(user_id))
    if not user:
      return None
    for key, value in updates.items():
      if hasattr(user, key):
        setattr(user, key, value)
    return await self._saved_dict(user)

  async def delete(self, user_id: str) -> bool:
    return await self._remove_first(_user_by_id(user_id))
