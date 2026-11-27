"""Idempotent schema migration: job and ownership columns on `transcriptions`.

Adds:
  - transcriptions.user_id        VARCHAR(64)  NULL  (+ index)
  - transcriptions.progress_json  TEXT         NULL
  - transcriptions.error_code     VARCHAR(40)  NULL
  - transcriptions.started_at     TIMESTAMPTZ  NULL
  - transcriptions.finished_at    TIMESTAMPTZ  NULL

Existing rows keep `user_id` NULL and are visible to nobody until assigned with
`python -m scripts.assign_transcriptions_owner --user <id>`. Runs on startup (app/main.py).
Safe to run repeatedly and concurrently (PostgreSQL advisory lock + IF NOT EXISTS).
"""

from __future__ import annotations

import logging

from sqlalchemy import inspect, text

from app.core.schema_migration import add_missing_columns, run_locked
from app.db.database import get_sync_db

logger = logging.getLogger(__name__)

TRANSCRIPTION_MIGRATION_LOCK_ID = 928374102938471306
TABLE = "transcriptions"

COLUMNS: dict[str, tuple[str, str]] = {
  "user_id": ("VARCHAR(64)", "VARCHAR(64)"),
  "progress_json": ("TEXT", "TEXT"),
  "error_code": ("VARCHAR(40)", "VARCHAR(40)"),
  "started_at": ("TIMESTAMP WITH TIME ZONE", "TIMESTAMP"),
  "finished_at": ("TIMESTAMP WITH TIME ZONE", "TIMESTAMP"),
}
INDEX_NAME = "ix_transcriptions_user_id"


def _add_missing(session, bind, dialect: str) -> list[str]:
  added = add_missing_columns(session, inspect(bind), dialect, TABLE, COLUMNS)
  if added is None:
    return []
  if dialect == "postgresql":
    session.execute(text(f"CREATE INDEX IF NOT EXISTS {INDEX_NAME} ON {TABLE} (user_id);"))
  session.commit()
  if added:
    logger.info("Added columns to %s: %s", TABLE, ", ".join(added))
  return added


def migrate_transcriptions_if_needed() -> list[str]:
  """Add the job/ownership columns when missing. Returns the columns that were added."""
  return run_locked(
    lambda: get_sync_db(), TRANSCRIPTION_MIGRATION_LOCK_ID, "Transcription schema migration", _add_missing
  )
