"""KnowledgeScope: who reads which knowledge documents."""

from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from app.context import service
from app.context.scope import (
  EVERYTHING,
  GENERAL_ONLY,
  KnowledgeScope,
  resolve_knowledge_scope,
  scope_for_user,
)


def test_allows_general_and_listed_projects_only():
  scope = KnowledgeScope(frozenset({"p1"}))
  assert scope.allows(None) and scope.allows("p1") and not scope.allows("p2")
  assert not GENERAL_ONLY.allows("p1") and EVERYTHING.allows("p2")


def test_narrowing_never_widens():
  scope = KnowledgeScope(frozenset({"p1", "p2"}))
  assert scope.narrowed_to("p1") == KnowledgeScope(frozenset({"p1"}))
  assert scope.narrowed_to("p3") == GENERAL_ONLY
  assert EVERYTHING.narrowed_to("p3") == KnowledgeScope(frozenset({"p3"}))


def test_sql_params_are_stable():
  assert KnowledgeScope(frozenset({"b", "a"})).sql_params() == {"scope_all": False, "scope_projects": ["a", "b"]}


def fake_uow(users=None, memberships=None):
  repo_users = SimpleNamespace(get_by_id=lambda uid: _async((users or {}).get(uid)))
  repo_projects = SimpleNamespace(member_project_ids=lambda uid: _async((memberships or {}).get(uid, [])))

  @asynccontextmanager
  async def factory():
    yield SimpleNamespace(users=repo_users, projects=repo_projects)

  return factory


async def _async(value):
  return value


@pytest.mark.asyncio
async def test_members_read_their_projects_and_admins_everything():
  uow = fake_uow(memberships={"u1": ["p1"]})
  assert await scope_for_user({"id": "u1", "role": "qa"}, uow_factory=uow) == KnowledgeScope(frozenset({"p1"}))
  assert await scope_for_user({"id": "u9", "role": "admin"}, uow_factory=uow) == EVERYTHING
  assert await scope_for_user(None, uow_factory=uow) == GENERAL_ONLY


@pytest.mark.asyncio
async def test_resolving_by_id_loads_the_user():
  uow = fake_uow(users={"u1": {"id": "u1", "role": "dev"}}, memberships={"u1": ["p1", "p2"]})
  assert await resolve_knowledge_scope("u1", uow_factory=uow) == KnowledgeScope(frozenset({"p1", "p2"}))
  assert await resolve_knowledge_scope("ghost", uow_factory=uow) == GENERAL_ONLY
  assert await resolve_knowledge_scope(None, uow_factory=uow) == GENERAL_ONLY


@pytest.mark.asyncio
async def test_context_falls_back_to_general_when_memberships_fail(monkeypatch):
  async def broken(user_id):
    raise RuntimeError("db down")

  monkeypatch.setattr(service, "resolve_knowledge_scope", broken)
  assert await service.knowledge_scope_for("u1") == GENERAL_ONLY
  assert await service.knowledge_scope_for("u1", "p1") == GENERAL_ONLY


@pytest.mark.asyncio
async def test_assemble_context_searches_with_the_users_scope(monkeypatch):
  seen = []
  monkeypatch.setattr(service, "resolve_knowledge_scope", lambda uid: _async(KnowledgeScope(frozenset({"p1", "p2"}))))
  monkeypatch.setattr(service, "search_knowledge", lambda q, top_k=8, scope=None: seen.append(scope) or [])
  monkeypatch.setattr("app.context.knowledge.list_documents", lambda scope=None: [])
  await service.assemble_context(query="q", sources=["knowledge"], user_id="u1")
  await service.assemble_context(query="q", sources=["knowledge"], user_id="u1", project_id="p2")
  await service.assemble_context(query="q", sources=["knowledge"], user_id="u1", project_id="p9")
  assert seen == [KnowledgeScope(frozenset({"p1", "p2"})), KnowledgeScope(frozenset({"p2"})), GENERAL_ONLY]
