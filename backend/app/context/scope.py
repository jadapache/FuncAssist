"""Which knowledge documents a user can read.

General documents (no project) are shared with everyone. A project's documents are visible to
its members and to admins only. Every knowledge query takes a scope; the default is
`GENERAL_ONLY`, so a caller that forgets to pass one never sees project documents.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class KnowledgeScope:
  project_ids: frozenset[str] = field(default_factory=frozenset)
  all_projects: bool = False

  def allows(self, project_id: str | None) -> bool:
    return project_id is None or self.all_projects or project_id in self.project_ids

  def narrowed_to(self, project_id: str | None) -> "KnowledgeScope":
    """General documents plus one project, if this scope can read it; general only otherwise."""
    if project_id and self.allows(project_id):
      return KnowledgeScope(project_ids=frozenset({project_id}))
    return GENERAL_ONLY

  def sql_params(self) -> dict[str, Any]:
    return {"scope_all": self.all_projects, "scope_projects": sorted(self.project_ids)}


GENERAL_ONLY = KnowledgeScope()
EVERYTHING = KnowledgeScope(all_projects=True)

# Appended to the WHERE clause of every chunk/document query (named-parameter style).
SCOPE_SQL = "(%(scope_all)s OR project_id IS NULL OR project_id = ANY(%(scope_projects)s))"


def _default_uow():
  from app.db.unit_of_work import AsyncUnitOfWork

  return AsyncUnitOfWork()


async def scope_for_user(user: dict[str, Any] | None, *, uow_factory=_default_uow) -> KnowledgeScope:
  """General documents plus the projects the user belongs to; admins read every project."""
  if not user or not user.get("id"):
    return GENERAL_ONLY
  if user.get("role") == "admin":
    return EVERYTHING
  async with uow_factory() as uow:
    return KnowledgeScope(project_ids=frozenset(await uow.projects.member_project_ids(str(user["id"]))))


async def resolve_knowledge_scope(user_id: str | None, *, uow_factory=_default_uow) -> KnowledgeScope:
  """`scope_for_user` for callers that only have the user id."""
  if not user_id:
    return GENERAL_ONLY
  async with uow_factory() as uow:
    user = await uow.users.get_by_id(user_id)
  return await scope_for_user(user, uow_factory=uow_factory)
