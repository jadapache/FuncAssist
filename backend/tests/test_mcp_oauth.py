"""Validation of identity-provider tokens for the MCP endpoint."""

import time
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app.core import mcp_oauth as o

ISS = "https://idp.example.org/realms/fa"
AUD = "https://funcassist.example.org/mcp"
CONFIG = o.OAuthConfig(issuer=ISS, jwks_url="https://idp.example.org/jwks", audience=AUD)

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def resolve(_token):
  return KEY.public_key()


def make(claims=None, key=KEY, alg="RS256", **drop):
  now = int(time.time())
  body = {"iss": ISS, "aud": AUD, "sub": "s1", "iat": now, "exp": now + 600, "preferred_username": "ana",
          "azp": "claude-app", "scope": "knowledge:read documents:read other:thing", "jti": "j1"}
  body.update(claims or {})
  for name in drop:
    body.pop(name, None)
  return jwt.encode(body, key, algorithm=alg)


def reason(token):
  with pytest.raises(o.TokenRejected) as info:
    o.validate_access_token(token, CONFIG, resolve)
  return info.value.reason


def test_a_valid_token_yields_user_client_and_known_scopes_only():
  claims = o.validate_access_token(make(), CONFIG, resolve)
  assert (claims.user, claims.client, claims.token_id) == ("ana", "claude-app", "j1")
  assert claims.scopes == {"knowledge:read", "documents:read"}


def test_scopes_may_be_a_list_or_missing():
  assert o.validate_access_token(make({"scope": None, "scp": ["knowledge:read", 3]}), CONFIG, resolve).scopes == {"knowledge:read"}
  assert o.validate_access_token(make(scope=1), CONFIG, resolve).scopes == frozenset()
  assert o.validate_access_token(make({"scope": 5}), CONFIG, resolve).scopes == frozenset()


def test_wrong_audience_issuer_signature_or_expiry_are_rejected():
  assert reason(make({"aud": "https://other.example.org/mcp"})) == "audience_mismatch"
  assert reason(make({"iss": "https://evil.example.org"})) == "issuer_mismatch"
  assert reason(make(key=OTHER_KEY)) == "invalid"
  now = int(time.time())
  assert reason(make({"iat": now - 1000, "exp": now - 10})) == "expired"
  assert reason(make(aud=None)) == "invalid"
  assert reason(make(sub=None)) == "invalid"


OWN = o.OAuthConfig(issuer=ISS, jwks_url="https://idp.example.org/jwks", audience=AUD, audience_claim="mcp_resource")


def own_reason(token):
  with pytest.raises(o.TokenRejected) as info:
    o.validate_access_token(token, OWN, resolve)
  return info.value.reason


def test_audience_can_be_checked_in_its_own_claim_when_aud_is_the_client_id():
  ok = make({"aud": "claude-app", "mcp_resource": AUD})
  assert o.validate_access_token(ok, OWN, resolve).user == "ana"
  assert o.validate_access_token(make({"aud": "x", "mcp_resource": ["other", AUD]}), OWN, resolve).client == "claude-app"
  assert o.validate_access_token(make({"mcp_resource": AUD}, aud=None), OWN, resolve).user == "ana"
  for bad in ({"mcp_resource": "https://other.example.org/mcp"}, {"mcp_resource": 7}, {"mcp_resource": [3]}):
    assert own_reason(make({"aud": "claude-app", **bad})) == "audience_mismatch"
  assert own_reason(make({"aud": AUD})) == "audience_mismatch"  # aud alone no longer counts
  assert own_reason(make({"mcp_resource": AUD, "iss": "https://evil.example.org"})) == "issuer_mismatch"


def test_audience_claim_comes_from_settings():
  s = SimpleNamespace(mcp_oauth_issuer=ISS, mcp_oauth_jwks_url="https://idp.example.org/jwks", mcp_oauth_audience=AUD,
                      mcp_oauth_user_claim="preferred_username", mcp_oauth_client_claim="azp",
                      mcp_oauth_audience_claim=" mcp_resource ", backend_url="http://backend:8000")
  assert o.load_config(s).audience_claim == "mcp_resource"


def test_long_lived_tokens_are_rejected():
  now = int(time.time())
  assert reason(make({"iat": now, "exp": now + o.MAX_ACCESS_TOKEN_SECONDS + 1})) == "lifetime_too_long"
  assert o.validate_access_token(make({"iat": now, "exp": now + o.MAX_ACCESS_TOKEN_SECONDS}), CONFIG, resolve)


def test_symmetric_and_unsigned_tokens_are_rejected():
  assert reason(make(key="secret" * 8, alg="HS256")) == "algorithm_not_allowed"
  unsigned = jwt.encode({"iss": ISS, "aud": AUD, "sub": "s", "iat": 1, "exp": 2**31}, None, algorithm="none")
  assert reason(unsigned) == "algorithm_not_allowed"
  assert reason("not-a-jwt") == "malformed"


def test_user_and_client_claims_are_required():
  assert reason(make(preferred_username=None)) == "no_user"
  assert reason(make({"azp": "  "})) == "no_client"
  assert reason(make({"preferred_username": 7})) == "no_user"


def test_a_key_that_cannot_be_resolved_is_rejected():
  def boom(_token):
    raise jwt.PyJWKClientError("unknown kid")
  with pytest.raises(o.TokenRejected) as info:
    o.validate_access_token(make(), CONFIG, boom)
  assert info.value.reason == "invalid"


def _settings(**over):
  base = dict(mcp_oauth_issuer=ISS, mcp_oauth_jwks_url="https://idp.example.org/jwks", mcp_oauth_audience="",
              mcp_oauth_user_claim="email", mcp_oauth_client_claim="client_id", mcp_oauth_audience_claim="", backend_url="https://funcassist.example.org/")
  return SimpleNamespace(**{**base, **over})


def test_config_needs_https_provider_urls_and_defaults_the_audience():
  cfg = o.load_config(_settings())
  assert cfg.audience == AUD and cfg.user_claim == "email" and cfg.client_claim == "client_id"
  assert o.load_config(_settings(mcp_oauth_audience=" https://x/mcp ")).audience == "https://x/mcp"
  for over in ({"mcp_oauth_issuer": ""}, {"mcp_oauth_jwks_url": ""}, {"mcp_oauth_issuer": "http://idp"},
               {"mcp_oauth_jwks_url": "http://idp/jwks"}):
    assert o.load_config(_settings(**over)) is None


def test_metadata_and_challenge():
  meta = o.protected_resource_metadata(CONFIG)
  assert meta["resource"] == AUD and meta["authorization_servers"] == [ISS]
  assert meta["scopes_supported"] == ["knowledge:read", "documents:read", "integrations:read"]
  assert o.challenge(CONFIG) == 'Bearer resource_metadata="https://funcassist.example.org/.well-known/oauth-protected-resource"'
  assert o.challenge(None) == "Bearer"


@pytest.mark.parametrize("header,expected", [
  (None, None), ("", None), ("Basic abc", None), ("Bearer", None), ("Bearer ", None), ("Bearer a b", None),
  ("Bearer " + "x" * (o.MAX_TOKEN_CHARS + 1), None), ("Bearer abc.def", "abc.def"), ("bearer   abc ", "abc"),
])
def test_extract_bearer(header, expected):
  assert o.extract_bearer(header) == expected


def test_the_key_resolver_asks_the_provider_by_token(monkeypatch):
  class FakeClient:
    def __init__(self, url, **kw):
      self.url, self.kw = url, kw

    def get_signing_key_from_jwt(self, token):
      return SimpleNamespace(key=f"key-for-{token}")
  monkeypatch.setattr(o.jwt, "PyJWKClient", FakeClient)
  assert o.jwks_key_resolver(CONFIG)("tok") == "key-for-tok"
