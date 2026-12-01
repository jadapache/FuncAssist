"""Scopes and classification ceiling of external MCP clients."""

import pytest

from app.core import mcp_access as a


def test_scopes_are_normalized_and_unknown_ones_refused():
  assert a.normalize_scopes(["documents:read", "knowledge:read", "knowledge:read"]) == ["documents:read", "knowledge:read"]
  with pytest.raises(a.AccessError, match="desconocido"):
    a.normalize_scopes(["admin:all"])


def test_effective_scopes_follow_the_client_as_it_changes():
  assert a.effective_scopes(["knowledge:read", "documents:read"], ["knowledge:read"]) == {"knowledge:read"}
  assert a.effective_scopes(["knowledge:read"], []) == frozenset()
  assert a.effective_scopes(["bogus"], ["bogus"]) == frozenset()


def test_sources_follow_the_scopes():
  assert a.sources_for_scopes(["knowledge:read"]) == ["knowledge"]
  assert a.sources_for_scopes(["integrations:read", "knowledge:read"]) == ["knowledge", "jira", "github", "gitlab"]
  assert a.sources_for_scopes(["integrations:read"]) == ["jira", "github", "gitlab"]
  assert a.sources_for_scopes(["documents:read"]) == []


def test_ceiling_levels():
  assert a.DEFAULT_CEILING == "public"
  assert a.normalize_ceiling("internal") == "internal"
  for bad in ("confidential", "", "INTERNAL"):
    with pytest.raises(a.AccessError):
      a.normalize_ceiling(bad)


@pytest.mark.parametrize("ceiling,level,allowed", [
  ("public", "public", True), ("public", "internal", False),
  ("internal", "public", True), ("internal", "internal", True),
  ("internal", "confidential", False), ("confidential", "public", False), ("public", "x", False),
])
def test_level_allowed(ceiling, level, allowed):
  assert a.level_allowed(ceiling, level) is allowed
