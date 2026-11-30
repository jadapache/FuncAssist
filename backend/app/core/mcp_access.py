"""What an approved external client may reach: scopes and classification ceiling.

Rules from docs/SECURITY_MCP_EXTERNAL_AGENTS.md (M3, M4, M5), free of I/O so they are easy to test.
Authentication itself (who the user is) is the identity provider's job; see `mcp_oauth.py`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

KNOWN_SCOPES = ("knowledge:read", "documents:read", "integrations:read")

# Ordered from least to most sensitive. Confidential data never goes to an external cloud agent (see
# `app.ai.dlp`), so it is not a level an administrator can grant.
CLASSIFICATION_LEVELS = ("public", "internal")
DEFAULT_CEILING = "public"


class AccessError(ValueError):
  """A scope or classification level that is not valid."""


@dataclass(frozen=True)
class Principal:
  """Who is calling the MCP endpoint: one user, through one approved client, with these limits."""

  user_id: str
  client_id: str
  oauth_client_id: str
  scopes: frozenset[str]
  ceiling: str
  allowed_origins: tuple[str, ...] = ()


SCOPE_SOURCES = {
  "knowledge:read": ("knowledge",),
  "integrations:read": ("jira", "github", "gitlab"),
}


def normalize_scopes(requested: Iterable[str]) -> list[str]:
  """The scopes sorted and without duplicates; an unknown one is an error."""
  scopes = sorted(set(requested))
  unknown = [s for s in scopes if s not in KNOWN_SCOPES]
  if unknown:
    raise AccessError(f"Alcance desconocido: {unknown[0]}")
  return scopes


def effective_scopes(token_scopes: Iterable[str], client_allowed: Iterable[str]) -> frozenset[str]:
  """What a token may do now: the scopes it carries, limited to what the client is currently allowed."""
  return frozenset(token_scopes) & frozenset(client_allowed) & frozenset(KNOWN_SCOPES)


def sources_for_scopes(scopes: Iterable[str]) -> list[str]:
  """The knowledge sources a client may search: the shared knowledge base, plus the synchronized
  integrations only when it holds `integrations:read`."""
  granted = set(scopes)
  return [source for scope, sources in SCOPE_SOURCES.items() if scope in granted for source in sources]


def normalize_ceiling(level: str) -> str:
  if level not in CLASSIFICATION_LEVELS:
    raise AccessError(f"Nivel de clasificación no válido: {str(level)[:32]}")
  return level


def level_allowed(ceiling: str, level: str) -> bool:
  """Whether data classified `level` may go to a client whose ceiling is `ceiling`. Unknown levels never may."""
  if ceiling not in CLASSIFICATION_LEVELS or level not in CLASSIFICATION_LEVELS:
    return False
  return CLASSIFICATION_LEVELS.index(level) <= CLASSIFICATION_LEVELS.index(ceiling)
