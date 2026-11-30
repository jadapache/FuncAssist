from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any, Dict, List, Optional


class IMcpAccessRepository(ABC):
  """Contract for the clients approved to reach the MCP endpoint and the tokens users create for them."""

  @abstractmethod
  async def create_client(
    self, name: str, allowed_scopes: List[str], allowed_origins: List[str], created_by: Optional[str]
  ) -> Dict[str, Any]:
    pass

  @abstractmethod
  async def get_client(self, client_id: str) -> Optional[Dict[str, Any]]:
    pass

  @abstractmethod
  async def list_clients(self) -> List[Dict[str, Any]]:
    pass

  @abstractmethod
  async def update_client(self, client_id: str, updates: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Only status, name, allowed_scopes and allowed_origins can change."""

  @abstractmethod
  async def delete_client(self, client_id: str) -> bool:
    """Deleting a client deletes its tokens."""

  @abstractmethod
  async def create_token(
    self,
    user_id: str,
    client_id: str,
    name: str,
    token_hash: str,
    token_prefix: str,
    scopes: List[str],
    audience: str,
    expires_at: datetime,
  ) -> Dict[str, Any]:
    pass

  @abstractmethod
  async def find_token(self, token_hash: str) -> Optional[Dict[str, Any]]:
    """The token with its client's status and allowed scopes, or None. Includes revoked and expired ones."""

  @abstractmethod
  async def list_tokens(self, user_id: str) -> List[Dict[str, Any]]:
    pass

  @abstractmethod
  async def revoke_token(self, token_id: str, user_id: Optional[str], when: datetime) -> bool:
    """Revoke one token; with a user, only when it is theirs. False when nothing changed."""

  @abstractmethod
  async def revoke_client_tokens(self, client_id: str, when: datetime) -> int:
    pass

  @abstractmethod
  async def touch_token(self, token_id: str, when: datetime) -> None:
    pass
