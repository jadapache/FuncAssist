"""Query helpers shared by the SQLAlchemy repositories that work with an injected AsyncSession."""

from __future__ import annotations

import inspect
from typing import Any, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


def with_owner(stmt: Any, column: Any, owner: Optional[str]) -> Any:
  """Restrict a statement to one owner's rows when an owner is given."""
  return stmt.where(column == owner) if owner else stmt


def with_limit(stmt: Any, limit: int) -> Any:
  """Cap the number of rows when the limit is positive; zero or less means no cap."""
  return stmt.limit(limit) if limit > 0 else stmt


class AsyncQueries:
  """Mixin with the query steps every async repository repeats."""

  def __init__(self, session: AsyncSession) -> None:
    self.session = session

  async def _first(self, stmt: Any) -> Any:
    """The single row the statement selects, or None."""
    return (await self.session.execute(stmt)).scalar_one_or_none()

  async def _all(self, stmt: Any) -> List[Any]:
    return list((await self.session.execute(stmt)).scalars().all())

  async def _first_dict(self, stmt: Any) -> Optional[dict[str, Any]]:
    row = await self._first(stmt)
    return row.to_dict() if row else None

  async def _all_dicts(self, stmt: Any) -> List[dict[str, Any]]:
    return [row.to_dict() for row in await self._all(stmt)]

  async def _recent_dicts(self, model: Any, limit: int, user_id: Optional[str]) -> List[dict[str, Any]]:
    """The newest rows of a model, optionally of one user, as dicts."""
    stmt = select(model).order_by(model.created_at.desc())
    stmt = with_limit(with_owner(stmt, model.user_id, user_id), limit)
    return await self._all_dicts(stmt)

  async def _refresh(self, instance: Any) -> None:
    """Reload an instance when the session can, awaiting the answer when it is awaitable."""
    refresh = getattr(self.session, "refresh", None)
    if refresh is not None:
      result = refresh(instance)
      if inspect.isawaitable(result):
        await result

  async def _saved_dict(self, instance: Any) -> dict[str, Any]:
    """Flush pending changes, reload the instance and return it as a dict."""
    await self.session.flush()
    await self._refresh(instance)
    return instance.to_dict()

  async def _add_saved_dict(self, instance: Any) -> dict[str, Any]:
    self.session.add(instance)
    return await self._saved_dict(instance)

  async def _remove_first(self, stmt: Any) -> bool:
    """Delete the single row the statement selects; False when there is none."""
    row = await self._first(stmt)
    if not row:
      return False
    await self.session.delete(row)
    await self.session.flush()
    return True
