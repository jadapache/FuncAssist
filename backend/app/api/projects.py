"""Projects: admins create them and manage their members; members see their own projects.

A project's knowledge documents are readable only by its members (see app.context.scope).
"""

from __future__ import annotations

import re
from typing import Any, Callable, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from app.api.deps import get_current_admin_user, get_current_user

router = APIRouter(prefix="/projects", tags=["projects"], dependencies=[Depends(get_current_user)])

ProjectRoleName = Literal["owner", "editor", "reviewer", "viewer"]
_KEY = re.compile(r"^[A-Z][A-Z0-9_-]{1,31}$")


def get_uow_factory() -> Callable[[], Any]:
  from app.db.unit_of_work import AsyncUnitOfWork

  return AsyncUnitOfWork


class CreateProjectRequest(BaseModel):
  key: str = Field(min_length=2, max_length=32)
  name: str = Field(min_length=1, max_length=200)
  description: str = Field(default="", max_length=4000)

  @field_validator("key")
  @classmethod
  def _key_format(cls, value: str) -> str:
    value = value.strip().upper()
    if not _KEY.match(value):
      raise ValueError("La clave empieza por una letra y solo admite A-Z, 0-9, '-' y '_'.")
    return value


class UpdateProjectRequest(BaseModel):
  name: str | None = Field(default=None, min_length=1, max_length=200)
  description: str | None = Field(default=None, max_length=4000)
  archived: bool | None = None


class MemberRequest(BaseModel):
  role: ProjectRoleName = "editor"


def _is_admin(user: dict[str, Any]) -> bool:
  return user.get("role") == "admin"


async def _project_or_404(uow: Any, project_id: str) -> dict[str, Any]:
  project = await uow.projects.get(project_id)
  if not project:
    raise HTTPException(status_code=404, detail="Proyecto no encontrado.")
  return project


@router.get("")
async def list_projects(
  current_user: dict[str, Any] = Depends(get_current_user),
  uow_factory: Callable[[], Any] = Depends(get_uow_factory),
) -> dict[str, Any]:
  async with uow_factory() as uow:
    if _is_admin(current_user):
      projects = await uow.projects.list_all()
    else:
      projects = await uow.projects.list_for_user(str(current_user["id"]))
  return {"projects": projects}


@router.get("/assignable-users")
async def list_assignable_users(
  _: dict[str, Any] = Depends(get_current_admin_user),
  uow_factory: Callable[[], Any] = Depends(get_uow_factory),
) -> dict[str, Any]:
  """Approved users an admin can add to a project (only public profile fields)."""
  async with uow_factory() as uow:
    users = await uow.users.get_approved_users()
  return {
    "users": [
      {"id": u["id"], "username": u.get("username"), "full_name": u.get("full_name") or u.get("username")}
      for u in users
    ]
  }


@router.post("", status_code=201)
async def create_project(
  body: CreateProjectRequest,
  admin: dict[str, Any] = Depends(get_current_admin_user),
  uow_factory: Callable[[], Any] = Depends(get_uow_factory),
) -> dict[str, Any]:
  async with uow_factory() as uow:
    if await uow.projects.get_by_key(body.key):
      raise HTTPException(status_code=409, detail=f"Ya existe un proyecto con la clave {body.key}.")
    project = await uow.projects.create(
      key=body.key, name=body.name.strip(), description=body.description, created_by=str(admin["id"])
    )
    await uow.commit()
  return {"project": project}


@router.patch("/{project_id}")
async def update_project(
  project_id: str,
  body: UpdateProjectRequest,
  _: dict[str, Any] = Depends(get_current_admin_user),
  uow_factory: Callable[[], Any] = Depends(get_uow_factory),
) -> dict[str, Any]:
  async with uow_factory() as uow:
    await _project_or_404(uow, project_id)
    project = await uow.projects.update(project_id, **body.model_dump())
    await uow.commit()
  return {"project": project}


@router.get("/{project_id}/members")
async def list_members(
  project_id: str,
  current_user: dict[str, Any] = Depends(get_current_user),
  uow_factory: Callable[[], Any] = Depends(get_uow_factory),
) -> dict[str, Any]:
  async with uow_factory() as uow:
    member = await uow.projects.get_member(project_id, str(current_user["id"]))
    if not member and not _is_admin(current_user):
      # Same answer as a missing project: non-members do not learn that it exists.
      raise HTTPException(status_code=404, detail="Proyecto no encontrado.")
    await _project_or_404(uow, project_id)
    return {"members": await uow.projects.list_members(project_id)}


@router.put("/{project_id}/members/{user_id}")
async def set_member(
  project_id: str,
  user_id: str,
  body: MemberRequest,
  _: dict[str, Any] = Depends(get_current_admin_user),
  uow_factory: Callable[[], Any] = Depends(get_uow_factory),
) -> dict[str, Any]:
  async with uow_factory() as uow:
    await _project_or_404(uow, project_id)
    if not await uow.users.get_by_id(user_id):
      raise HTTPException(status_code=404, detail="Usuario no encontrado.")
    member = await uow.projects.set_member(project_id, user_id, body.role)
    await uow.commit()
  return {"member": member}


@router.delete("/{project_id}/members/{user_id}")
async def remove_member(
  project_id: str,
  user_id: str,
  _: dict[str, Any] = Depends(get_current_admin_user),
  uow_factory: Callable[[], Any] = Depends(get_uow_factory),
) -> dict[str, Any]:
  async with uow_factory() as uow:
    removed = await uow.projects.remove_member(project_id, user_id)
    await uow.commit()
  if not removed:
    raise HTTPException(status_code=404, detail="El usuario no es miembro del proyecto.")
  return {"ok": True}
