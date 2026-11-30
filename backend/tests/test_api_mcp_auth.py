"""Bearer authentication of external agents: every refusal path and the cookie not being accepted."""

import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.api import mcp_auth as auth
from app.api.deps import get_mcp_access_repository, get_user_repository
from app.core import mcp_oauth as o
from app.core.mcp_access import Principal

ISS = "https://idp.example.org/realms/fa"
AUD = "https://funcassist.example.org/mcp"
CONFIG = o.OAuthConfig(issuer=ISS, jwks_url="https://idp.example.org/jwks", audience=AUD)
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _bearer(**over):
  now = int(time.time())
  body = {"iss": ISS, "aud": AUD, "sub": "s", "iat": now, "exp": now + 600, "preferred_username": "ana",
          "azp": "claude-app", "scope": "knowledge:read documents:read"}
  body.update(over)
  return "Bearer " + jwt.encode(body, KEY, algorithm="RS256")


class FakeAccess:
  def __init__(self, status="approved", scopes=("knowledge:read",), ceiling="internal", allow=True):
    self.client = {"id": "c1", "oauth_client_id": "claude-app", "status": status,
                   "allowed_scopes": list(scopes), "classification_ceiling": ceiling,
                   "allowed_origins": ["https://claude.ai"]}
    self.allow = allow
    self.used = []

  async def find_client_by_oauth_id(self, oauth_id):
    return self.client if oauth_id == "claude-app" else None

  async def record_use(self, user_id, client_id, when):
    self.used.append((user_id, client_id))
    return self.allow


class FakeUsers:
  def __init__(self, user=None):
    self.user = {"id": "u1", "username": "ana", "status": "approved"} if user is None else user

  async def get_by_username(self, name):
    return self.user if self.user and name == "ana" else None


async def call(header, *, access=None, users=None, enabled=True, config=CONFIG):
  return await auth.authenticate(
    header, config=config, enabled=enabled, resolve_key=lambda _t: KEY.public_key(),
    access=access or FakeAccess(), users=users or FakeUsers(),
  )


async def refused(header, expected, **kw):
  with pytest.raises(auth.HTTPException) as info:
    await call(header, **kw)
  assert info.value.status_code == expected
  return info.value


@pytest.mark.asyncio
async def test_a_valid_token_gives_the_principal_with_the_clients_limits():
  access = FakeAccess(scopes=("knowledge:read",), ceiling="public")
  p = await call(_bearer(), access=access)
  assert p == Principal("u1", "c1", "claude-app", frozenset({"knowledge:read"}), "public", ("https://claude.ai",))
  assert access.used == [("u1", "c1")]


@pytest.mark.asyncio
async def test_the_endpoint_is_hidden_when_off_or_unconfigured():
  await refused(_bearer(), 404, enabled=False)
  await refused(_bearer(), 404, config=None)


@pytest.mark.asyncio
async def test_missing_or_bad_credentials_get_a_generic_401_with_a_challenge():
  for header in (None, "Basic abc", "Bearer nope", "Bearer fa_mcp_abc"):
    err = await refused(header, 401)
    assert err.detail == "Credenciales no válidas." and "resource_metadata" in err.headers["WWW-Authenticate"]
  await refused(_bearer(aud="https://other/mcp"), 401)
  await refused(_bearer(exp=int(time.time()) - 5), 401)


@pytest.mark.asyncio
async def test_unapproved_clients_users_and_empty_scopes_are_forbidden():
  await refused(_bearer(azp="unknown-app"), 403)
  await refused(_bearer(), 403, access=FakeAccess(status="disabled"))
  await refused(_bearer(), 403, users=FakeUsers(user={"id": "u1", "status": "pending"}))
  err = await refused(_bearer(preferred_username="ghost"), 403)
  assert err.detail == "Acceso no permitido."
  await refused(_bearer(scope="documents:read"), 403, access=FakeAccess(scopes=("knowledge:read",)))
  await refused(_bearer(), 403, access=FakeAccess(scopes=()))


@pytest.mark.asyncio
async def test_a_revoked_connection_is_forbidden():
  await refused(_bearer(), 403, access=FakeAccess(allow=False))


@pytest.mark.asyncio
async def test_refusals_are_audited_without_the_token(monkeypatch):
  events = []
  monkeypatch.setattr(auth, "log_security_event", lambda kind, **f: events.append((kind, f)))
  await refused(_bearer(azp="unknown-app"), 403)
  assert events == [("mcp_auth", {"decision": "denied", "reason": "client_not_approved", "client": "unknown-app"})]


def _app(monkeypatch, *, enabled=True, config=CONFIG):
  monkeypatch.setattr(auth.mcp_oauth, "load_config", lambda settings: config)
  monkeypatch.setattr(auth, "get_setting", lambda key, default=None: enabled)
  monkeypatch.setattr(auth, "_key_resolver", lambda cfg: (lambda _t: KEY.public_key()))
  app = FastAPI()

  @app.get("/probe")
  async def probe(principal: Principal = Depends(auth.get_mcp_principal)):
    return {"user": principal.user_id, "scopes": sorted(principal.scopes)}

  app.dependency_overrides[get_mcp_access_repository] = lambda: FakeAccess()
  app.dependency_overrides[get_user_repository] = lambda: FakeUsers()
  return TestClient(app)


def test_the_dependency_accepts_the_bearer_header(monkeypatch):
  res = _app(monkeypatch).get("/probe", headers={"Authorization": _bearer()})
  assert res.status_code == 200 and res.json() == {"user": "u1", "scopes": ["knowledge:read"]}


def test_the_session_cookie_never_authenticates(monkeypatch):
  client = _app(monkeypatch)
  client.cookies.set("funcassist_session", "any-session-token")
  assert client.get("/probe").status_code == 401
  # even when the cookie holds a perfectly good token, only the header counts
  client.cookies.set("funcassist_session", _bearer().split(" ", 1)[1])
  assert client.get("/probe").status_code == 401


def test_repeated_auth_failures_from_one_address_raise_one_alert(monkeypatch):
  from app.core import mcp_limits
  events = []
  monkeypatch.setattr(auth, "log_security_event", lambda kind, **f: events.append((kind, f)))
  monkeypatch.setattr(mcp_limits, "denials", mcp_limits.DenialAlerts(3, 100))
  client = _app(monkeypatch)
  for _ in range(4):
    assert client.get("/probe", headers={"Authorization": "Bearer junk"}).status_code == 401
  alerts = [f for kind, f in events if kind == "mcp_alert"]
  assert len(alerts) == 1 and alerts[0]["reason"] == "repeated_auth_failures"


def test_the_dependency_is_off_without_the_switch(monkeypatch):
  assert _app(monkeypatch, enabled=False).get("/probe", headers={"Authorization": _bearer()}).status_code == 404
  assert _app(monkeypatch, config=None).get("/probe", headers={"Authorization": _bearer()}).status_code == 404


def test_key_resolvers_are_built_once_per_config(monkeypatch):
  built = []
  monkeypatch.setattr(auth.mcp_oauth, "jwks_key_resolver", lambda cfg: built.append(cfg) or (lambda t: None))
  auth._resolver_cache.clear()
  assert auth._key_resolver(CONFIG) is auth._key_resolver(CONFIG) and built == [CONFIG]
  auth._resolver_cache.clear()
