"""SQLAlchemy ORM History Repositories for PostgreSQL with injected AsyncSession.

Replaces all JSON file writing with pure PostgreSQL persistence.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any, List, Optional

from sqlalchemy import delete, func, select, update

from app.db.models import (
  ChatMessageModel,
  ChatSessionModel,
  PRDReviewModel,
  StandupModel,
  TestPlanModel,
)
from app.db.repositories.queries import AsyncQueries, with_limit, with_owner


def _json_list(items: Optional[List[Any]]) -> Optional[str]:
  """JSON text of a non-empty list, or None when there is nothing to store."""
  return json.dumps(items, ensure_ascii=False) if items else None


def _session_values(data: dict[str, Any]) -> dict[str, Any]:
  """Column values of a chat session from the payload, accepting its camelCase and legacy names."""
  return {
    "title": data.get("title") or data.get("name") or "Nueva conversación",
    "feature_slug": data.get("feature_slug") or data.get("specification") or "general",
    "document_content": data.get("documentContent") or data.get("document_content") or "",
    "artifacts_json": json.dumps(data.get("artifacts") or [], ensure_ascii=False),
    "active_artifact_id": data.get("activeArtifactId") or data.get("active_artifact_id"),
  }


def _apply_session_update(session: ChatSessionModel, data: dict[str, Any], values: dict[str, Any]) -> None:
  """Update a stored session. A caller that does not send artifacts or document (e.g. a chat turn that
  produced no document) must not wipe the ones already stored."""
  session.title = values["title"]
  session.feature_slug = values["feature_slug"]
  if "documentContent" in data or "document_content" in data:
    session.document_content = values["document_content"]
  if "artifacts" in data:
    session.artifacts_json = values["artifacts_json"]
  session.updated_at = datetime.now(timezone.utc)
  if values["active_artifact_id"]:
    session.active_artifact_id = values["active_artifact_id"]
  if data.get("user_id") and not session.user_id:
    session.user_id = data["user_id"]


def _without_repeats(messages: List[ChatMessageModel]) -> List[dict[str, Any]]:
  """Messages as dicts, dropping repeated ids and a message that repeats the one just before it."""
  seen_ids: set[str] = set()
  last_key = None
  kept: List[dict[str, Any]] = []
  for message in messages:
    if message.id in seen_ids:
      continue
    if message.id:
      seen_ids.add(message.id)
    key = (message.role, (message.content or "").strip())
    if key != last_key:
      last_key = key
      kept.append(message.to_dict())
  return kept


class ChatRepository(AsyncQueries):
  """PostgreSQL ORM repository for chat conversations and sessions."""

  async def save_session(self, session_data: dict[str, Any]) -> dict[str, Any]:
    session_id = session_data.get("id") or str(uuid.uuid4())
    values = _session_values(session_data)
    session = await self._find_session(session_id)
    if session:
      _apply_session_update(session, session_data, values)
    else:
      session = ChatSessionModel(id=session_id, user_id=session_data.get("user_id"), **values)
      self.session.add(session)
    return await self._saved_dict(session)

  async def get_user_sessions(
    self,
    user_id: Optional[str] = None,
    feature_slug: Optional[str] = None,
    limit: int = 50,
  ) -> List[dict[str, Any]]:
    stmt = (
      select(ChatSessionModel)
      .order_by(
        func.coalesce(ChatSessionModel.updated_at, ChatSessionModel.created_at).desc(),
        ChatSessionModel.created_at.desc(),
      )
    )
    stmt = with_owner(stmt, ChatSessionModel.user_id, user_id)
    if feature_slug:
      stmt = stmt.where(ChatSessionModel.feature_slug == feature_slug)
    return await self._all_dicts(with_limit(stmt, limit))

  async def get_session(
    self, session_id: str, user_id: Optional[str] = None
  ) -> Optional[dict[str, Any]]:
    session = await self._first(self._owned_session(session_id, user_id))
    if not session:
      return None
    res = session.to_dict()
    res["messages"] = await self.get_session_messages(session_id, user_id=user_id)
    return res

  @staticmethod
  def _owned_session(session_id: str, user_id: Optional[str]) -> Any:
    stmt = select(ChatSessionModel).where(ChatSessionModel.id == session_id)
    return with_owner(stmt, ChatSessionModel.user_id, user_id)

  async def get_session_artifacts(
    self, session_id: str, user_id: Optional[str] = None
  ) -> List[dict[str, Any]]:
    """Artifacts stored on a session (without loading its messages); [] if none or missing."""
    session = await self._first(self._owned_session(session_id, user_id))
    raw = getattr(session, "artifacts_json", None)
    if not raw:
      return []
    try:
      artifacts = json.loads(raw)
    except (TypeError, ValueError):
      return []
    return [a for a in artifacts if isinstance(a, dict)] if isinstance(artifacts, list) else []

  async def delete_session(self, session_id: str, user_id: Optional[str] = None) -> bool:
    stmt = delete(ChatSessionModel).where(ChatSessionModel.id == session_id)
    await self.session.execute(with_owner(stmt, ChatSessionModel.user_id, user_id))
    await self.session.execute(delete(ChatMessageModel).where(ChatMessageModel.session_id == session_id))
    await self.session.flush()
    return True

  async def save_message(
    self,
    session_id: str,
    role: str,
    content: str,
    context_sources: Optional[List[dict[str, Any]]] = None,
    **kwargs: Any,
  ) -> dict[str, Any]:
    msg_id = kwargs.get("id") or str(uuid.uuid4())
    user_id = kwargs.get("user_id")
    attachments = kwargs.get("attachments")

    # Idempotent by id: the agentic endpoint and the client autosave persist the same messages
    # with shared ids, so a second save updates instead of duplicating.
    existing = await self.session.get(ChatMessageModel, msg_id) if kwargs.get("id") else None
    if existing is not None:
      if existing.session_id == session_id and existing.user_id == user_id:
        await self._merge_message(existing, content, context_sources, attachments)
        return existing.to_dict()
      # Id taken by another session/user: never overwrite it, store as a new message.
      msg_id = str(uuid.uuid4())

    attachments_json = _json_list(attachments) or "[]"
    msg = ChatMessageModel(
      id=msg_id,
      session_id=session_id,
      user_id=user_id,
      role=role,
      content=content,
      context_sources_json=_json_list(context_sources),
      attachments_json=attachments_json,
    )
    self.session.add(msg)
    chat_session = await self._find_session(session_id)
    if chat_session:
      chat_session.updated_at = msg.created_at or datetime.now(timezone.utc)
    return await self._saved_dict(msg)

  async def _merge_message(
    self,
    existing: ChatMessageModel,
    content: str,
    context_sources: Optional[List[dict[str, Any]]],
    attachments: Optional[List[Any]],
  ) -> None:
    """Update a stored message with whatever the new save brings and differs."""
    incoming = {
      "content": content,
      "context_sources_json": _json_list(context_sources),
      "attachments_json": _json_list(attachments),
    }
    changes = {field: value for field, value in incoming.items() if value and getattr(existing, field) != value}
    for field, value in changes.items():
      setattr(existing, field, value)
    if changes:
      await self.session.flush()

  async def _find_session(self, session_id: str) -> Optional[ChatSessionModel]:
    return await self._first(select(ChatSessionModel).where(ChatSessionModel.id == session_id))

  async def get_session_messages(
    self, session_id: str, limit: int = 100, user_id: Optional[str] = None
  ) -> List[dict[str, Any]]:
    stmt = select(ChatMessageModel).where(ChatMessageModel.session_id == session_id).order_by(ChatMessageModel.created_at.asc())
    stmt = with_limit(with_owner(stmt, ChatMessageModel.user_id, user_id), limit)
    return _without_repeats(await self._all(stmt))

  async def get_history_summary(
    self, session_id: str, user_id: Optional[str] = None
  ) -> Optional[tuple[str, str]]:
    """Return (summary_key, summary) persisted for the conversation, if any."""
    stmt = select(ChatSessionModel.history_summary_key, ChatSessionModel.history_summary).where(ChatSessionModel.id == session_id)
    row = (await self.session.execute(with_owner(stmt, ChatSessionModel.user_id, user_id))).first()
    if not row or not row[0] or not row[1]:
      return None
    return row[0], row[1]

  async def save_history_summary(
    self, session_id: str, summary_key: str, summary: str, user_id: Optional[str] = None
  ) -> bool:
    """Store the rolling summary on an existing session. Returns False if the session is missing."""
    stmt = update(ChatSessionModel).where(ChatSessionModel.id == session_id)
    # Not a conversation interaction: assign updated_at to itself so its onupdate
    # default does not fire and the session keeps its position in the sidebar.
    changes = {"history_summary": summary, "history_summary_key": summary_key, "updated_at": ChatSessionModel.updated_at}
    changes["history_summary_updated_at"] = datetime.now(timezone.utc)
    stmt = stmt.values(**changes)
    result = await self.session.execute(with_owner(stmt, ChatSessionModel.user_id, user_id))
    await self.session.flush()
    return bool(result.rowcount)

  async def clear_session(self, session_id: str) -> bool:
    stmt = delete(ChatMessageModel).where(ChatMessageModel.session_id == session_id)
    await self.session.execute(stmt)
    await self.session.flush()
    return True


class StandupRepository(AsyncQueries):
  """PostgreSQL ORM repository for generated daily standups."""

  async def create_standup(
    self,
    title: str,
    content: str,
    sources: Optional[List[str]] = None,
    user_id: Optional[str] = None,
  ) -> dict[str, Any]:
    standup_id = str(uuid.uuid4())
    sources_json = json.dumps(sources, ensure_ascii=False) if sources else None

    standup = StandupModel(
      id=standup_id,
      user_id=user_id,
      title=title,
      content=content,
      sources_json=sources_json,
    )

    return await self._add_saved_dict(standup)

  async def get_all_standups(
    self, limit: int = 20, user_id: Optional[str] = None
  ) -> List[dict[str, Any]]:
    return await self._recent_dicts(StandupModel, limit, user_id)


class PRDRepository(AsyncQueries):
  """PostgreSQL ORM repository for PRD reviews."""

  async def create_prd_review(self, prd_title: str, content: str, score: int = 0, risk_level: str = "MEDIUM", user_id: Optional[str] = None) -> dict[str, Any]:
    review_id = str(uuid.uuid4())

    review = PRDReviewModel(
      id=review_id,
      user_id=user_id,
      prd_title=prd_title,
      content=content,
      score=score,
      risk_level=risk_level,
    )

    return await self._add_saved_dict(review)

  async def get_all_prd_reviews(
    self, limit: int = 20, user_id: Optional[str] = None
  ) -> List[dict[str, Any]]:
    return await self._recent_dicts(PRDReviewModel, limit, user_id)


class TestPlanRepository(AsyncQueries):
  """PostgreSQL ORM repository for test plan drafts."""

  async def create_test_plan(
    self,
    feature_name: str,
    content: str,
    test_type: str = "general",
    user_id: Optional[str] = None,
  ) -> dict[str, Any]:
    plan_id = str(uuid.uuid4())

    plan = TestPlanModel(
      id=plan_id,
      user_id=user_id,
      feature_name=feature_name,
      test_type=test_type,
      content=content,
    )

    return await self._add_saved_dict(plan)

  async def get_all_test_plans(
    self, limit: int = 20, user_id: Optional[str] = None
  ) -> List[dict[str, Any]]:
    return await self._recent_dicts(TestPlanModel, limit, user_id)
