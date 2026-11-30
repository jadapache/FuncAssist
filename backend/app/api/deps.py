"""Dependency injection providers."""

from __future__ import annotations

import inspect
from typing import Any, AsyncGenerator, Generator
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.core.security import decode_access_token
from app.db.database import get_db, get_sync_db
from app.db.interfaces import (
  IAITemplateRepository,
  ICorporateTemplateRepository,
  IIntegrationRepository,
  IMcpAccessRepository,
  IMcpServerRepository,
  IOrganizationRepository,
  ISettingsRepository,
  ITranscriptionRepository,
  IUserRepository,
  IUserSecretRepository,
)
from app.db.repositories import (
  AITemplateRepository,
  ChatRepository,
  CorporateTemplateRepository,
  IntegrationRepository,
  McpAccessRepository,
  McpServerRepository,
  OrganizationRepository,
  PRDRepository,
  SettingsRepository,
  StandupRepository,
  TestPlanRepository,
  TranscriptionRepository,
  UserRepository,
  UserSecretRepository,
)

async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
  """Dependency provider for AsyncSession."""
  async with get_db() as session:
    yield session


# get_db_session commits when its dependency scope ends. By default (FastAPI >= 0.118) that is after
# the response has been sent, so a failed commit is invisible to the client. FastAPI >= 0.121 accepts
# `Depends(..., scope="function")`, which ends the dependency when the endpoint returns: the commit
# then happens before the response and a failure becomes an error response.
# Streaming endpoints must keep the session until the stream ends, so they use the request scope.
_DEPENDS_SUPPORTS_SCOPE = "scope" in inspect.signature(Depends).parameters


def _db_session_dependency(scope: str) -> Any:
  if _DEPENDS_SUPPORTS_SCOPE:
    return Depends(get_db_session, scope=scope)
  return Depends(get_db_session)


FUNCTION_SCOPED_SESSION = _db_session_dependency("function")
REQUEST_SCOPED_SESSION = _db_session_dependency("request")


def get_sync_db_session() -> Generator[Session, None]:
  """Dependency provider for sync Session."""
  with get_sync_db() as session:
    yield session


def get_user_repository(
  session: AsyncSession = FUNCTION_SCOPED_SESSION,
) -> IUserRepository:
  """Dependency provider for User Repository."""
  return UserRepository(session)


def get_mcp_access_repository(
  session: AsyncSession = FUNCTION_SCOPED_SESSION,
) -> IMcpAccessRepository:
  """Dependency provider for the approved MCP clients and the users' connections to them."""
  return McpAccessRepository(session)


def get_mcp_server_repository(
  session: AsyncSession = FUNCTION_SCOPED_SESSION,
) -> IMcpServerRepository:
  """Dependency provider for McpServer Repository."""
  return McpServerRepository(session)


def get_organization_repository(
  session: AsyncSession = FUNCTION_SCOPED_SESSION,
) -> IOrganizationRepository:
  """Dependency provider for Organization Repository."""
  return OrganizationRepository(session)


def get_integration_repository(
  session: Session = Depends(get_sync_db_session),
) -> IIntegrationRepository:
  """Dependency provider for Integration Repository."""
  return IntegrationRepository(session)


def get_secret_repository(
  session: Session = Depends(get_sync_db_session),
) -> IUserSecretRepository:
  """Dependency provider for UserSecret Repository."""
  return UserSecretRepository(session)


def get_settings_repository(
  session: Session = Depends(get_sync_db_session),
) -> ISettingsRepository:
  """Dependency provider for Settings Repository."""
  return SettingsRepository(session)


def get_chat_repository(
  session: AsyncSession = FUNCTION_SCOPED_SESSION,
) -> ChatRepository:
  """Dependency provider for Chat Repository."""
  return ChatRepository(session)


def get_streaming_chat_repository(
  session: AsyncSession = REQUEST_SCOPED_SESSION,
) -> ChatRepository:
  """Chat Repository for streaming endpoints: the session stays open until the stream finishes."""
  return ChatRepository(session)


def get_standup_repository(
  session: AsyncSession = FUNCTION_SCOPED_SESSION,
) -> StandupRepository:
  """Dependency provider for Standup Repository."""
  return StandupRepository(session)


def get_prd_repository(
  session: AsyncSession = FUNCTION_SCOPED_SESSION,
) -> PRDRepository:
  """Dependency provider for PRD Repository."""
  return PRDRepository(session)


def get_test_plan_repository(
  session: AsyncSession = FUNCTION_SCOPED_SESSION,
) -> TestPlanRepository:
  """Dependency provider for Test Plan Repository."""
  return TestPlanRepository(session)


def get_ai_template_repository(
  session: AsyncSession = FUNCTION_SCOPED_SESSION,
) -> IAITemplateRepository:
  """Dependency provider for AITemplate Repository."""
  return AITemplateRepository(session)


def get_transcription_repository(
  session: AsyncSession = FUNCTION_SCOPED_SESSION,
) -> ITranscriptionRepository:
  """Dependency provider for Transcription Repository."""
  return TranscriptionRepository(session)


def get_corporate_template_repository(
  session: AsyncSession = FUNCTION_SCOPED_SESSION,
) -> ICorporateTemplateRepository:
  """Dependency provider for Corporate Template Repository."""
  return CorporateTemplateRepository(session)


def _extract_session_token(request: Request) -> str | None:
    """The session JWT is only accepted from the HttpOnly session cookie."""
    from app.core.settings import get_settings

    token = request.cookies.get(get_settings().session_cookie_name)
    return token.strip() if token else None


async def get_current_user(
    request: Request,
    user_repo: IUserRepository = Depends(get_user_repository),
) -> dict[str, Any]:
    """Dependency to retrieve and authenticate the current user from the session cookie."""
    raw_token = _extract_session_token(request)
    if not raw_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="No hay una sesión activa.",
        )

    payload = decode_access_token(raw_token)
    if not payload or "username" not in payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token de autorización inválido o expirado.",
        )

    try:
        user = await user_repo.get_by_username(payload["username"])
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Error al conectar con la base de datos de usuarios.",
        ) from exc

    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Usuario no encontrado.")
    if user.get("status") != "approved":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Usuario no autorizado o pendiente de aprobación.",
        )

    return {k: v for k, v in user.items() if k not in ("password_hash", "password_salt")}


async def get_current_admin_user(
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Dependency to ensure the current authenticated user has admin role."""
    if current_user.get("role") != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Acceso restringido a administradores.",
        )
    return current_user
