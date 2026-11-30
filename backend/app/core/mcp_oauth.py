"""Validation of the access tokens an identity provider issues for the MCP endpoint (M2).

FuncAssist is only the resource server: the identity provider runs the OAuth 2.1 flow (PKCE, consent, short
lived access tokens, rotating refresh tokens) and FuncAssist checks what arrives:

- asymmetric signature from the provider's keys (never HS256 or `none`);
- issuer and audience (the MCP endpoint's own URL: a token meant for another service is refused);
- expiry, and a lifetime of at most 15 minutes, so a leaked token is useful only briefly;
- who the user is and which client the token was issued to.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional

import jwt

from app.core.mcp_access import KNOWN_SCOPES

MAX_ACCESS_TOKEN_SECONDS = 15 * 60
ALLOWED_ALGORITHMS = ("RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384")
MAX_TOKEN_CHARS = 8192
MCP_PATH = "/mcp"

KeyResolver = Callable[[str], Any]


class TokenRejected(Exception):
  """The token cannot be used. `reason` is for the audit log; the caller only sees a generic 401."""

  def __init__(self, reason: str) -> None:
    super().__init__(reason)
    self.reason = reason


@dataclass(frozen=True)
class OAuthConfig:
  issuer: str
  jwks_url: str
  audience: str
  user_claim: str = "preferred_username"
  client_claim: str = "azp"
  # Providers such as authentik always set `aud` to the client id. When this names a claim, the endpoint URL is
  # checked in that claim (a string or a list) instead of in `aud`.
  audience_claim: str = ""


@dataclass(frozen=True)
class TokenClaims:
  user: str
  client: str
  scopes: frozenset[str]
  token_id: str


def load_config(settings: Any) -> Optional[OAuthConfig]:
  """The provider configuration, or None when it is incomplete or not HTTPS (the endpoint then stays off)."""
  issuer = (settings.mcp_oauth_issuer or "").strip()
  jwks_url = (settings.mcp_oauth_jwks_url or "").strip()
  if not issuer or not jwks_url or not issuer.startswith("https://") or not jwks_url.startswith("https://"):
    return None
  audience = (settings.mcp_oauth_audience or "").strip() or settings.backend_url.rstrip("/") + MCP_PATH
  return OAuthConfig(
    issuer=issuer,
    jwks_url=jwks_url,
    audience=audience,
    user_claim=settings.mcp_oauth_user_claim,
    client_claim=settings.mcp_oauth_client_claim,
    audience_claim=(settings.mcp_oauth_audience_claim or "").strip(),
  )


def extract_bearer(header: Optional[str]) -> Optional[str]:
  """The token of an `Authorization: Bearer <token>` header, or None when it is anything else."""
  if not header:
    return None
  scheme, _, value = header.strip().partition(" ")
  token = value.strip()
  if scheme.lower() != "bearer" or not token or " " in token or len(token) > MAX_TOKEN_CHARS:
    return None
  return token


def jwks_key_resolver(config: OAuthConfig) -> KeyResolver:
  """Fetches (and caches) the provider's signing keys by the `kid` of each token."""
  client = jwt.PyJWKClient(config.jwks_url, cache_keys=True, lifespan=300, timeout=5)

  def resolve(token: str) -> Any:
    return client.get_signing_key_from_jwt(token).key

  return resolve


def _scopes(claims: dict[str, Any]) -> frozenset[str]:
  raw = claims.get("scope") or claims.get("scp") or ""
  items = raw.split() if isinstance(raw, str) else [s for s in raw if isinstance(s, str)] if isinstance(raw, list) else []
  return frozenset(s for s in items if s in KNOWN_SCOPES)


def _as_list(value: Any) -> list[str]:
  if isinstance(value, str):
    return [value]
  return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _text_claim(claims: dict[str, Any], name: str, reason: str) -> str:
  value = claims.get(name)
  if not isinstance(value, str) or not value.strip():
    raise TokenRejected(reason)
  return value.strip()


def validate_access_token(token: str, config: OAuthConfig, resolve_key: KeyResolver) -> TokenClaims:
  """The claims of a valid token, or `TokenRejected`."""
  try:
    header = jwt.get_unverified_header(token)
  except jwt.PyJWTError as exc:
    raise TokenRejected("malformed") from exc
  if header.get("alg") not in ALLOWED_ALGORITHMS:
    raise TokenRejected("algorithm_not_allowed")
  try:
    key = resolve_key(token)
    own_claim = bool(config.audience_claim)
    claims = jwt.decode(
      token,
      key,
      algorithms=list(ALLOWED_ALGORITHMS),
      audience=None if own_claim else config.audience,
      issuer=config.issuer,
      options={"require": ["exp", "iat", "iss", "sub"] if own_claim else ["exp", "iat", "iss", "aud", "sub"], "verify_aud": not own_claim},
    )
    if own_claim and config.audience not in _as_list(claims.get(config.audience_claim)):
      raise TokenRejected("audience_mismatch")
  except jwt.ExpiredSignatureError as exc:
    raise TokenRejected("expired") from exc
  except jwt.InvalidAudienceError as exc:
    raise TokenRejected("audience_mismatch") from exc
  except jwt.InvalidIssuerError as exc:
    raise TokenRejected("issuer_mismatch") from exc
  except jwt.PyJWTError as exc:
    raise TokenRejected("invalid") from exc
  if claims["exp"] - claims["iat"] > MAX_ACCESS_TOKEN_SECONDS:
    raise TokenRejected("lifetime_too_long")
  return TokenClaims(
    user=_text_claim(claims, config.user_claim, "no_user"),
    client=_text_claim(claims, config.client_claim, "no_client"),
    scopes=_scopes(claims),
    token_id=str(claims.get("jti") or ""),
  )


def protected_resource_metadata(config: OAuthConfig) -> dict[str, Any]:
  """RFC 9728 document that tells MCP clients which authorization server to use for this endpoint."""
  return {
    "resource": config.audience,
    "authorization_servers": [config.issuer],
    "scopes_supported": list(KNOWN_SCOPES),
    "bearer_methods_supported": ["header"],
  }


def challenge(config: Optional[OAuthConfig]) -> str:
  """The `WWW-Authenticate` value of a 401, pointing clients at the resource metadata."""
  if config is None:
    return "Bearer"
  base = config.audience.rsplit(MCP_PATH, 1)[0]
  return f'Bearer resource_metadata="{base}/.well-known/oauth-protected-resource"'
