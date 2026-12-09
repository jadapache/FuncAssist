"""SQLAlchemy Declarative ORM Models for PostgreSQL.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
  def __init__(self, **kwargs: Any) -> None:
    if "id" not in kwargs:
      kwargs["id"] = str(uuid.uuid4())
    for k, v in kwargs.items():
      setattr(self, k, v)


def _iso(value: Optional[datetime]) -> Optional[str]:
  """ISO text of a timestamp, or None when it is not set."""
  return value.isoformat() if value else None


def _json_or(raw: Optional[str], default: Any) -> Any:
  """Parse stored JSON text, answering the default when it is empty or not valid."""
  if not raw:
    return default
  try:
    return json.loads(raw)
  except Exception:
    return default


_VIDEO_EXTENSIONS = (".mp4", ".mkv", ".avi", ".mov", ".webm")


def _transcription_slug(title: Optional[str], record_id: str) -> str:
  """URL slug made of the title words and the first characters of the id."""
  cleaned = re.sub(r"[^\w\s-]", "", (title or "transcripcion").lower())
  slug_part = re.sub(r"[\s_-]+", "-", cleaned).strip("-")[:50]
  short_id = record_id[:8]
  return f"{slug_part}-{short_id}" if slug_part else short_id


_CATALOG_CAMEL_ALIASES = {
  "vram_required_mb": "vramRequiredMB",
  "context_window": "contextWindow",
  "download_size": "downloadSize",
}


def _format_vram(megabytes: int) -> str:
  """Human readable VRAM need: megabytes below 1000, gigabytes above."""
  if megabytes < 1000:
    return f"~{megabytes} MB VRAM"
  return f"~{round(megabytes / 1024, 1)} GB VRAM"


class UserModel(Base):
  __tablename__ = "users"

  id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
  username: Mapped[str] = mapped_column(String, unique=True, nullable=False, index=True)
  email: Mapped[Optional[str]] = mapped_column(String, nullable=True, default="")
  full_name: Mapped[Optional[str]] = mapped_column(String, nullable=True, default="")
  role: Mapped[str] = mapped_column(String, default="user")
  password_hash: Mapped[Optional[str]] = mapped_column(String, nullable=True)
  password_salt: Mapped[Optional[str]] = mapped_column(String, nullable=True)
  status: Mapped[str] = mapped_column(String, default="pending")
  created_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now()
  )

  def to_dict(self) -> Dict[str, Any]:
    return {
      "id": self.id,
      "username": self.username,
      "email": self.email or "",
      "full_name": self.full_name or self.username,
      "role": self.role,
      "password_hash": self.password_hash,
      "password_salt": self.password_salt,
      "status": self.status,
      "created_at": _iso(self.created_at),
    }


class SettingModel(Base):
  __tablename__ = "settings"

  id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
  key: Mapped[str] = mapped_column(String, unique=True, nullable=False, index=True)
  value_json: Mapped[str] = mapped_column(Text, nullable=False)
  updated_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now(), onupdate=func.now()
  )

  def to_dict(self) -> Dict[str, Any]:
    try:
      parsed = json.loads(self.value_json)
    except Exception:
      parsed = self.value_json
    return {
      "id": self.id,
      "key": self.key,
      "value": parsed,
      "updated_at": _iso(self.updated_at),
    }


class OrganizationModel(Base):
  __tablename__ = "organizations"

  id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
  name: Mapped[str] = mapped_column(String(120), nullable=False)
  slug: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
  created_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now()
  )
  updated_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now(), onupdate=func.now()
  )

  def to_dict(self) -> Dict[str, Any]:
    return {
      "id": self.id,
      "name": self.name,
      "slug": self.slug,
      "created_at": _iso(self.created_at),
      "updated_at": _iso(self.updated_at),
    }


class OrganizationMemberModel(Base):
  __tablename__ = "organization_members"
  __table_args__ = (
    UniqueConstraint("organization_id", "user_id", name="uq_organization_members_org_user"),
  )

  id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
  organization_id: Mapped[str] = mapped_column(
    String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
  )
  user_id: Mapped[str] = mapped_column(
    String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
  )
  role: Mapped[str] = mapped_column(String(50), default="member")
  created_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now()
  )

  organization = relationship("OrganizationModel", foreign_keys=[organization_id])
  user = relationship("UserModel", foreign_keys=[user_id])

  def to_dict(self) -> Dict[str, Any]:
    return {
      "id": self.id,
      "organization_id": self.organization_id,
      "user_id": self.user_id,
      "role": self.role,
      "created_at": _iso(self.created_at),
    }


class ProjectModel(Base):
  """A work project. Its knowledge documents are visible only to its members (and admins)."""

  __tablename__ = "projects"

  id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
  key: Mapped[str] = mapped_column(String(32), unique=True, nullable=False, index=True)
  name: Mapped[str] = mapped_column(String(200), nullable=False)
  description: Mapped[str] = mapped_column(Text, default="")
  archived: Mapped[bool] = mapped_column(Boolean, default=False)
  created_by: Mapped[Optional[str]] = mapped_column(String(36), nullable=True)
  created_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now()
  )

  def to_dict(self) -> Dict[str, Any]:
    return {
      "id": self.id,
      "key": self.key,
      "name": self.name,
      "description": self.description or "",
      "archived": bool(self.archived),
      "created_by": self.created_by,
      "created_at": _iso(self.created_at),
    }


class ProjectMemberModel(Base):
  __tablename__ = "project_members"
  __table_args__ = (UniqueConstraint("project_id", "user_id", name="uq_project_members_project_user"),)

  id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
  project_id: Mapped[str] = mapped_column(
    String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
  )
  user_id: Mapped[str] = mapped_column(
    String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
  )
  role: Mapped[str] = mapped_column(String(20), default="editor")
  created_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now()
  )

  def to_dict(self) -> Dict[str, Any]:
    return {
      "id": self.id,
      "project_id": self.project_id,
      "user_id": self.user_id,
      "role": self.role,
      "created_at": _iso(self.created_at),
    }


class UserSecretModel(Base):
  __tablename__ = "user_secrets"

  id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
  user_id: Mapped[str] = mapped_column(
    String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
  )
  purpose: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
  ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
  nonce: Mapped[str] = mapped_column(Text, nullable=False)
  key_version: Mapped[int] = mapped_column(Integer, default=1)
  created_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now()
  )
  updated_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now(), onupdate=func.now()
  )

  user = relationship("UserModel", foreign_keys=[user_id])

  def to_dict(self) -> Dict[str, Any]:
    return {
      "id": self.id,
      "user_id": self.user_id,
      "purpose": self.purpose,
      "key_version": self.key_version,
      "created_at": _iso(self.created_at),
      "updated_at": _iso(self.updated_at),
    }


class UserPreferencesModel(Base):
  __tablename__ = "user_preferences"

  id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
  user_id: Mapped[str] = mapped_column(
    String(36), ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False, index=True
  )
  inference_provider: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
  inference_model: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
  transcription_provider: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
  transcription_model: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
  language: Mapped[Optional[str]] = mapped_column(String(10), default="es")
  settings_json: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, default=dict)
  updated_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now(), onupdate=func.now()
  )

  user = relationship("UserModel", foreign_keys=[user_id])

  def to_dict(self) -> Dict[str, Any]:
    return {
      "id": self.id,
      "user_id": self.user_id,
      "inference_provider": self.inference_provider,
      "inference_model": self.inference_model,
      "transcription_provider": self.transcription_provider,
      "transcription_model": self.transcription_model,
      "language": self.language or "es",
      "settings_json": self.settings_json or {},
      "updated_at": _iso(self.updated_at),
    }


class UserProviderCredentialModel(Base):
  __tablename__ = "user_provider_credentials"
  __table_args__ = (
    UniqueConstraint("user_id", "provider", name="uq_user_provider_credentials_user_provider"),
  )

  id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
  user_id: Mapped[str] = mapped_column(
    String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
  )
  provider: Mapped[str] = mapped_column(Text, nullable=False)
  secret_id: Mapped[Optional[str]] = mapped_column(
    String(36), ForeignKey("user_secrets.id", ondelete="SET NULL"), nullable=True, index=True
  )
  secret_ref: Mapped[str] = mapped_column(Text, nullable=False)
  status: Mapped[str] = mapped_column(Text, nullable=False, default="active")
  last_validated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
  validation_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
  created_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now()
  )
  updated_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now(), onupdate=func.now()
  )

  user = relationship("UserModel", foreign_keys=[user_id])
  secret = relationship("UserSecretModel", foreign_keys=[secret_id])

  def to_dict(self) -> Dict[str, Any]:
    return {
      "id": self.id,
      "user_id": self.user_id,
      "provider": self.provider,
      "secret_id": self.secret_id,
      "secret_ref": self.secret_ref,
      "status": self.status,
      "last_validated_at": _iso(self.last_validated_at),
      "validation_error": self.validation_error,
      "created_at": _iso(self.created_at),
      "updated_at": _iso(self.updated_at),
    }


class UserJiraConnectionModel(Base):
  __tablename__ = "user_jira_connections"
  __table_args__ = (
    UniqueConstraint("user_id", name="uq_user_jira_connections_user"),
  )

  id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
  user_id: Mapped[str] = mapped_column(
    String(36), ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False, index=True
  )
  jira_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
  cloud_id: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
  account_email: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
  account_id: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
  access_token_secret_id: Mapped[Optional[str]] = mapped_column(
    String(36), ForeignKey("user_secrets.id", ondelete="SET NULL"), nullable=True
  )
  refresh_token_secret_id: Mapped[Optional[str]] = mapped_column(
    String(36), ForeignKey("user_secrets.id", ondelete="SET NULL"), nullable=True
  )
  access_token_ref: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
  refresh_token_ref: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
  expires_at: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
  scopes_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True, default="[]")
  status: Mapped[str] = mapped_column(Text, nullable=False, default="connected")
  created_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now()
  )
  updated_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now(), onupdate=func.now()
  )

  user = relationship("UserModel", foreign_keys=[user_id])

  def to_dict(self) -> Dict[str, Any]:
    scopes = _json_or(self.scopes_json, [])
    return {
      "id": self.id,
      "user_id": self.user_id,
      "jira_url": self.jira_url,
      "cloud_id": self.cloud_id,
      "account_email": self.account_email,
      "account_id": self.account_id,
      "expires_at": self.expires_at,
      "scopes": scopes,
      "status": self.status,
      "created_at": _iso(self.created_at),
      "updated_at": _iso(self.updated_at),
    }


class AuditEventModel(Base):
  __tablename__ = "audit_events"

  id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
  user_id: Mapped[Optional[str]] = mapped_column(
    String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
  )
  action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
  resource_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
  resource_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
  details_json: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
  ip_address: Mapped[Optional[str]] = mapped_column(String(45), nullable=True)
  created_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now()
  )

  user = relationship("UserModel", foreign_keys=[user_id])

  def to_dict(self) -> Dict[str, Any]:
    return {
      "id": self.id,
      "user_id": self.user_id,
      "action": self.action,
      "resource_type": self.resource_type,
      "resource_id": self.resource_id,
      "details": self.details_json or {},
      "ip_address": self.ip_address,
      "created_at": _iso(self.created_at),
    }


class OrganizationIntegrationModel(Base):
  __tablename__ = "organization_integrations"

  id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
  organization_id: Mapped[str] = mapped_column(
    String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, default="default", index=True
  )
  provider: Mapped[str] = mapped_column(Text, nullable=False)
  client_id: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
  client_secret_ref: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
  status: Mapped[str] = mapped_column(Text, nullable=False, default="active")
  created_by: Mapped[Optional[str]] = mapped_column(
    String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
  )
  updated_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now(), onupdate=func.now()
  )

  organization = relationship("OrganizationModel", foreign_keys=[organization_id])
  creator = relationship("UserModel", foreign_keys=[created_by])

  def to_dict(self) -> Dict[str, Any]:
    return {
      "id": self.id,
      "organization_id": self.organization_id,
      "provider": self.provider,
      "client_id": self.client_id,
      "client_secret_ref": self.client_secret_ref,
      "status": self.status,
      "created_by": self.created_by,
      "updated_at": _iso(self.updated_at),
    }


class UserIntegrationModel(Base):
  __tablename__ = "user_integrations"
  __table_args__ = (
    UniqueConstraint("user_id", "provider", name="uq_user_integrations_user_provider"),
  )

  id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
  user_id: Mapped[str] = mapped_column(
    String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
  )
  provider: Mapped[str] = mapped_column(Text, nullable=False, index=True)
  external_account_id: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
  external_account_name: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
  access_token_ref: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
  refresh_token_ref: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
  expires_at: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
  scopes_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True, default="[]")
  connection_metadata_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True, default="{}")
  status: Mapped[str] = mapped_column(Text, nullable=False, default="connected")
  created_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now()
  )
  updated_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now(), onupdate=func.now()
  )

  user = relationship("UserModel", foreign_keys=[user_id])

  def to_dict(self) -> Dict[str, Any]:
    scopes = _json_or(self.scopes_json, [])
    metadata = _json_or(self.connection_metadata_json, {})
    return {
      "id": self.id,
      "user_id": self.user_id,
      "provider": self.provider,
      "external_account_id": self.external_account_id,
      "external_account_name": self.external_account_name,
      "expires_at": self.expires_at,
      "scopes": scopes,
      "metadata": metadata,
      "status": self.status,
      "created_at": _iso(self.created_at),
      "updated_at": _iso(self.updated_at),
    }


class McpServerModel(Base):
  __tablename__ = "mcp_servers"

  id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
  organization_id: Mapped[str] = mapped_column(String, nullable=False, default="default", index=True)
  user_id: Mapped[Optional[str]] = mapped_column(
    String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
  )
  name: Mapped[str] = mapped_column(String, nullable=False)
  description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
  endpoint_url: Mapped[str] = mapped_column(Text, nullable=False)
  transport_type: Mapped[str] = mapped_column(String, nullable=False, default="sse")
  auth_type: Mapped[str] = mapped_column(String, nullable=False, default="none")
  auth_secret_ref: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
  status: Mapped[str] = mapped_column(Text, nullable=False, default="configured")
  allowed_tools_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True, default="[]")
  metadata_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True, default="{}")
  created_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now()
  )
  updated_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now(), onupdate=func.now()
  )

  user = relationship("UserModel", foreign_keys=[user_id])

  def to_dict(self) -> Dict[str, Any]:
    from app.integrations.mcp_policy import approved_names, normalize_tools

    try:
      tools = normalize_tools(_json_or(self.allowed_tools_json, []))
    except Exception:
      tools = []
    allowed_tools = approved_names(tools)
    meta = _json_or(self.metadata_json, {})
    return {
      "id": self.id,
      "organization_id": self.organization_id,
      "user_id": self.user_id,
      "name": self.name,
      "description": self.description or "",
      "endpoint_url": self.endpoint_url,
      "transport_type": self.transport_type,
      "auth_type": self.auth_type,
      "status": self.status,
      "tools": tools,
      "allowed_tools": allowed_tools,
      "metadata": meta,
      "created_at": _iso(self.created_at),
      "updated_at": _iso(self.updated_at),
    }


class ChatSessionModel(Base):
  __tablename__ = "chat_sessions"

  id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
  user_id: Mapped[Optional[str]] = mapped_column(
    String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
  )
  title: Mapped[str] = mapped_column(String, nullable=False, default="Nueva conversación")
  feature_slug: Mapped[str] = mapped_column(String, nullable=False, default="general", index=True)
  document_content: Mapped[Optional[str]] = mapped_column(Text, nullable=True, default="")
  artifacts_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True, default="[]")
  active_artifact_id: Mapped[Optional[str]] = mapped_column(String, nullable=True)
  # Rolling summary of older conversation turns (see app/ai/history.py).
  # history_summary_key = "<covered_message_count>:<sha256 of covered prefix>".
  history_summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
  history_summary_key: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
  history_summary_updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
  created_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now()
  )
  updated_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now(), onupdate=func.now()
  )

  user = relationship("UserModel", foreign_keys=[user_id])

  def to_dict(self) -> Dict[str, Any]:
    artifacts = _json_or(self.artifacts_json, [])
    return {
      "id": self.id,
      "user_id": self.user_id,
      "name": self.title,
      "title": self.title,
      "feature_slug": self.feature_slug,
      "documentContent": self.document_content or "",
      "artifacts": artifacts,
      "activeArtifactId": self.active_artifact_id,
      "lastInteraction": self.updated_at.isoformat() if self.updated_at else datetime.now(timezone.utc).isoformat(),
      "created_at": self.created_at.isoformat() if self.created_at else datetime.now(timezone.utc).isoformat(),
    }


class ChatMessageModel(Base):
  __tablename__ = "chat_messages"

  id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
  session_id: Mapped[str] = mapped_column(
    String(36), ForeignKey("chat_sessions.id", ondelete="CASCADE"), nullable=False, index=True
  )
  user_id: Mapped[Optional[str]] = mapped_column(
    String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
  )
  role: Mapped[str] = mapped_column(String, nullable=False)
  content: Mapped[str] = mapped_column(Text, nullable=False)
  context_sources_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
  attachments_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True, default="[]")
  created_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now()
  )

  session = relationship("ChatSessionModel", foreign_keys=[session_id])
  user = relationship("UserModel", foreign_keys=[user_id])

  def to_dict(self) -> Dict[str, Any]:
    sources = []
    if self.context_sources_json:
      sources = _json_or(self.context_sources_json, [])
    attachments = []
    if self.attachments_json:
      attachments = _json_or(self.attachments_json, [])
    return {
      "id": self.id,
      "session_id": self.session_id,
      "user_id": self.user_id,
      "role": self.role,
      "content": self.content,
      "context_sources": sources,
      "attachments": attachments,
      "timestamp": self.created_at.strftime("%H:%M") if self.created_at else "",
      "created_at": self.created_at.isoformat() if self.created_at else datetime.now(timezone.utc).isoformat(),
    }


class StandupModel(Base):
  __tablename__ = "standups"

  id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
  user_id: Mapped[Optional[str]] = mapped_column(
    String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=True
  )
  title: Mapped[str] = mapped_column(String, nullable=False)
  content: Mapped[str] = mapped_column(Text, nullable=False)
  sources_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
  created_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now()
  )

  user = relationship("UserModel", foreign_keys=[user_id])

  def to_dict(self) -> Dict[str, Any]:
    sources = []
    if self.sources_json:
      sources = _json_or(self.sources_json, [])
    return {
      "id": self.id,
      "user_id": self.user_id,
      "title": self.title,
      "content": self.content,
      "sources": sources,
      "created_at": self.created_at.isoformat() if self.created_at else datetime.now(timezone.utc).isoformat(),
    }


class PRDReviewModel(Base):
  __tablename__ = "prd_reviews"

  id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
  user_id: Mapped[Optional[str]] = mapped_column(
    String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=True
  )
  prd_title: Mapped[str] = mapped_column(String, nullable=False)
  content: Mapped[str] = mapped_column(Text, nullable=False)
  score: Mapped[int] = mapped_column(Integer, default=0)
  risk_level: Mapped[str] = mapped_column(String, default="MEDIUM")
  created_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now()
  )

  user = relationship("UserModel", foreign_keys=[user_id])

  def to_dict(self) -> Dict[str, Any]:
    return {
      "id": self.id,
      "user_id": self.user_id,
      "prd_title": self.prd_title,
      "content": self.content,
      "score": self.score,
      "risk_level": self.risk_level,
      "created_at": self.created_at.isoformat() if self.created_at else datetime.now(timezone.utc).isoformat(),
    }


class TestPlanModel(Base):
  __test__ = False
  __tablename__ = "test_plans"

  id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
  user_id: Mapped[Optional[str]] = mapped_column(
    String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=True
  )
  feature_name: Mapped[str] = mapped_column(String, nullable=False)
  test_type: Mapped[str] = mapped_column(String, default="regression")
  content: Mapped[str] = mapped_column(Text, nullable=False)
  created_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now()
  )

  user = relationship("UserModel", foreign_keys=[user_id])

  def to_dict(self) -> Dict[str, Any]:
    return {
      "id": self.id,
      "user_id": self.user_id,
      "feature_name": self.feature_name,
      "test_type": self.test_type,
      "content": self.content,
      "created_at": self.created_at.isoformat() if self.created_at else datetime.now(timezone.utc).isoformat(),
    }


class AITemplateModel(Base):
  """Current active version of an AI prompt or rubric template."""
  __tablename__ = "ai_templates"

  id: Mapped[str] = mapped_column(String(256), primary_key=True, default=lambda: str(uuid.uuid4()))  
  template_type: Mapped[str] = mapped_column(String, nullable=False, index=True) 
  feature: Mapped[str] = mapped_column(String, nullable=False, index=True)
  tag: Mapped[Optional[str]] = mapped_column(String(256), nullable=True, index=True)
  version: Mapped[int] = mapped_column(Integer, default=1)
  payload_json: Mapped[str] = mapped_column(Text, nullable=False)
  updated_by: Mapped[Optional[str]] = mapped_column(String, nullable=True)
  created_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now()
  )
  updated_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now(), onupdate=func.now()
  )

  def to_dict(self) -> Dict[str, Any]:
    parsed = _json_or(self.payload_json, {})
    return {
      "id": self.id,
      "template_type": self.template_type,
      "feature": self.feature,
      "tag": self.tag or parsed.get("tag"),
      "version": self.version,
      "updated_by": self.updated_by,
      "created_at": _iso(self.created_at),
      "updated_at": _iso(self.updated_at),
      **parsed,
    }


class AITemplateVersionModel(Base):
  """Audit history log of all prompt/rubric template changes."""
  __tablename__ = "ai_template_versions"

  id: Mapped[str] = mapped_column(String(256), primary_key=True, default=lambda: str(uuid.uuid4()))
  template_id: Mapped[str] = mapped_column(
    String(128), ForeignKey("ai_templates.id", ondelete="CASCADE"), nullable=False, index=True
  )
  template_type: Mapped[str] = mapped_column(String, nullable=False, index=True)
  feature: Mapped[str] = mapped_column(String, nullable=False, index=True)
  tag: Mapped[Optional[str]] = mapped_column(String(256), nullable=True, index=True)
  version: Mapped[int] = mapped_column(Integer, nullable=False)
  payload_json: Mapped[str] = mapped_column(Text, nullable=False)
  change_summary: Mapped[Optional[str]] = mapped_column(String, nullable=True)
  created_by: Mapped[Optional[str]] = mapped_column(String, nullable=True)
  created_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now()
  )

  template = relationship("AITemplateModel", foreign_keys=[template_id])

  def to_dict(self) -> Dict[str, Any]:
    parsed = _json_or(self.payload_json, {})
    return {
      "id": self.id,
      "template_id": self.template_id,
      "template_type": self.template_type,
      "feature": self.feature,
      "tag": self.tag or parsed.get("tag"),
      "version": self.version,
      "change_summary": self.change_summary,
      "created_by": self.created_by,
      "created_at": _iso(self.created_at),
      **parsed,
    }


# Record fields kept inside `metadata_json` and exposed at the top level of the record dict.
TRANSCRIPTION_RECORD_META_KEYS = (
  "speakers", "diarization", "cleanup", "silence_trimmed_s", "summary_status", "source",
  "turn_gap_s", "error", "retryable", "provider", "model", "job_options", "summary_error", "consent",
)


class TranscriptionModel(Base):
  """Transcription, segments, summary, and audio metadata stored in PostgreSQL."""
  __tablename__ = "transcriptions"

  id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
  title: Mapped[str] = mapped_column(String, nullable=False, default="Reunión")
  description: Mapped[Optional[str]] = mapped_column(Text, nullable=True, default="")
  original_filename: Mapped[Optional[str]] = mapped_column(String, nullable=True, default="")
  stored_filename: Mapped[Optional[str]] = mapped_column(String, nullable=True, default="")
  audio_path: Mapped[Optional[str]] = mapped_column(String, nullable=True, default="")
  duration_seconds: Mapped[float] = mapped_column(Float, default=0.0)
  language: Mapped[str] = mapped_column(String, default="es")
  status: Mapped[str] = mapped_column(String, default="completed", index=True)
  model_info: Mapped[Optional[str]] = mapped_column(String, nullable=True, default="Whisper")
  text: Mapped[Optional[str]] = mapped_column(Text, nullable=True, default="")
  segments_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True, default="[]")
  summary_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True, default=None)
  metadata_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True, default="{}")
  # Owner (NULL for records created before per-user isolation: visible to nobody until assigned).
  user_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
  # Latest progress snapshot of the job (docs/TRANSCRIPTION_PROCESS.md §3).
  progress_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True, default=None)
  error_code: Mapped[Optional[str]] = mapped_column(String(40), nullable=True, default=None)
  started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
  finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
  created_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now()
  )
  updated_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now(), onupdate=func.now()
  )

  def to_dict(self) -> Dict[str, Any]:
    meta = _json_or(self.metadata_json, {})
    created_iso = _iso(self.created_at) or datetime.now(timezone.utc).isoformat()
    record_fields = {k: meta.pop(k) for k in TRANSCRIPTION_RECORD_META_KEYS if k in meta}

    return {
      **record_fields,
      "id": self.id,
      "slug": _transcription_slug(self.title, self.id),
      "user_id": self.user_id,
      "progress": _json_or(self.progress_json, None),
      "error_code": self.error_code,
      "started_at": _iso(self.started_at),
      "finished_at": _iso(self.finished_at),
      "media_id": self.id,
      "title": self.title,
      "description": self.description or "",
      **self._file_names(),
      "created_at": created_iso,
      "status": self.status,
      "language": self.language,
      "duration_seconds": self.duration_seconds,
      "model_info": self.model_info or "Whisper",
      "segments": _json_or(self.segments_json, []),
      "text": self.text or "",
      "summary": _json_or(self.summary_json, None),
      "saved_to_knowledge": bool(meta.get("saved_to_knowledge", False)),
      "document_id": meta.get("document_id"),
      "metadata": {
        "title": self.title,
        "description": self.description or "",
        **meta,
      },
      "media": self._media_block(meta.get("media", {}), created_iso),
    }

  def _file_names(self) -> Dict[str, str]:
    original = self.original_filename or ""
    return {
      "original_filename": original,
      "filename": original,
      "stored_filename": self.stored_filename or "",
      "path": self.audio_path or "",
    }

  def _media_block(self, stored_media: Dict[str, Any], created_iso: str) -> Dict[str, Any]:
    """Describe the media file, letting the stored media metadata fill what the row lacks."""
    return {
      "id": self.id,
      "transcription_id": self.id,
      "original_filename": self.original_filename or "",
      "filename": self.original_filename or "",
      "title": self.title,
      "description": self.description or "",
      "created_at": created_iso,
      **stored_media,
      "stored_filename": self.stored_filename or stored_media.get("stored_filename", ""),
      "path": self.audio_path or stored_media.get("path", ""),
      "is_video": (self.stored_filename or "").endswith(_VIDEO_EXTENSIONS),
    }


class CorporateTemplateModel(Base):
  """Corporate document templates metadata and content stored in PostgreSQL."""
  __tablename__ = "corporate_templates"

  id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
  title: Mapped[str] = mapped_column(String, nullable=False)
  filename: Mapped[str] = mapped_column(String, nullable=False)
  stored_filename: Mapped[str] = mapped_column(String, nullable=False)
  file_type: Mapped[str] = mapped_column(String, default="docx")
  file_size: Mapped[int] = mapped_column(Integer, default=0)
  module: Mapped[str] = mapped_column(String, default="general")
  tags_json: Mapped[str] = mapped_column(Text, default="[]")
  custom_content: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
  created_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now()
  )
  updated_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now(), onupdate=func.now()
  )

  def to_dict(self) -> Dict[str, Any]:
    tags = _json_or(self.tags_json, [])
    res: Dict[str, Any] = {
      "id": self.id,
      "title": self.title,
      "filename": self.filename,
      "stored_filename": self.stored_filename,
      "file_type": self.file_type,
      "file_size": self.file_size,
      "module": self.module,
      "tags": tags,
      "created_at": self.created_at.strftime("%Y-%m-%d %H:%M:%S") if self.created_at else "",
    }
    if self.custom_content is not None:
      res["custom_content"] = self.custom_content
    return res


class AIModelCatalogModel(Base):
  """Frontier and built-in AI models catalog synchronized into PostgreSQL."""
  __tablename__ = "ai_models_catalog"

  id: Mapped[str] = mapped_column(String(128), primary_key=True, default=lambda: str(uuid.uuid4()))
  provider: Mapped[str] = mapped_column(String, nullable=False, index=True)
  task_type: Mapped[str] = mapped_column(String, nullable=False, default="chat_writing", index=True)
  name: Mapped[str] = mapped_column(String, nullable=False)
  is_free: Mapped[bool] = mapped_column(Boolean, default=False)
  tier_type: Mapped[str] = mapped_column(String, default="paid")
  payload_json: Mapped[str] = mapped_column(Text, nullable=False)
  vram_required_mb: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
  context_window: Mapped[Optional[str]] = mapped_column(String, nullable=True)
  download_size: Mapped[Optional[str]] = mapped_column(String, nullable=True)
  tier: Mapped[Optional[str]] = mapped_column(String, nullable=True)
  required_features: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
  updated_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now(), onupdate=func.now()
  )

  def to_dict(self) -> Dict[str, Any]:
    res = {
      "id": self.id,
      "provider": self.provider,
      "task_type": self.task_type,
      "name": self.name,
      "is_free": self.is_free,
      "tier_type": self.tier_type,
      **_json_or(self.payload_json, {}),
    }
    for field, camel in _CATALOG_CAMEL_ALIASES.items():
      value = getattr(self, field)
      if value is not None:
        res[field] = value
        res[camel] = value
    if self.vram_required_mb is not None:
      res["vram_formatted"] = _format_vram(self.vram_required_mb)
    if self.tier is not None:
      res["tier"] = self.tier
    if self.required_features is not None:
      features = _json_or(self.required_features, [])
      res["required_features"] = features
      res["requiredFeatures"] = features
    return res


class McpClientModel(Base):
  """An external agent application an administrator approved to connect to the MCP endpoint.

  `oauth_client_id` is the client id the identity provider puts in its access tokens. The classification
  ceiling is the most sensitive data the client may receive; a new client starts at the lowest level."""

  __tablename__ = "mcp_clients"

  id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
  name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
  oauth_client_id: Mapped[str] = mapped_column(String(200), unique=True, nullable=False, index=True)
  status: Mapped[str] = mapped_column(String(16), nullable=False, default="approved")
  classification_ceiling: Mapped[str] = mapped_column(String(16), nullable=False, default="public")
  allowed_scopes_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
  allowed_origins_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
  created_by: Mapped[Optional[str]] = mapped_column(
    String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
  )
  created_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now()
  )
  updated_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now(), onupdate=func.now()
  )

  def to_dict(self) -> Dict[str, Any]:
    return {
      "id": self.id,
      "name": self.name,
      "oauth_client_id": self.oauth_client_id,
      "status": self.status,
      "classification_ceiling": self.classification_ceiling,
      "allowed_scopes": _json_or(self.allowed_scopes_json, []),
      "allowed_origins": _json_or(self.allowed_origins_json, []),
      "created_by": self.created_by,
      "created_at": _iso(self.created_at),
      "updated_at": _iso(self.updated_at),
    }


class McpClientGrantModel(Base):
  """A user's connection to an approved client. Revoking it cuts that client's access for that user at once."""

  __tablename__ = "mcp_client_grants"
  __table_args__ = (UniqueConstraint("user_id", "client_id", name="uq_mcp_client_grant"),)

  id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
  user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
  client_id: Mapped[str] = mapped_column(
    String(36), ForeignKey("mcp_clients.id", ondelete="CASCADE"), nullable=False, index=True
  )
  revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
  last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
  created_at: Mapped[Optional[datetime]] = mapped_column(
    DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now()
  )

  def to_dict(self) -> Dict[str, Any]:
    return {
      "id": self.id,
      "user_id": self.user_id,
      "client_id": self.client_id,
      "revoked_at": _iso(self.revoked_at),
      "last_used_at": _iso(self.last_used_at),
      "created_at": _iso(self.created_at),
    }
