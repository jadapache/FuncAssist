from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any, Dict, List, Optional


class IMcpAccessRepository(ABC):
  """Contract for the clients approved to reach the MCP endpoint and the users' connections to them."""

  @abstractmethod
  async def create_client(
    self,
    name: str,
    oauth_client_id: str,
    allowed_scopes: List[str],
    allowed_origins: List[str],
    classification_ceiling: str,
    created_by: Optional[str],
  ) -> Dict[str, Any]:
    pass

  @abstractmethod
  async def get_client(self, client_id: str) -> Optional[Dict[str, Any]]:
    pass

  @abstractmethod
  async def find_client_by_oauth_id(self, oauth_client_id: str) -> Optional[Dict[str, Any]]:
    pass

  @abstractmethod
  async def list_clients(self) -> List[Dict[str, Any]]:
    pass

  @abstractmethod
  async def update_client(self, client_id: str, updates: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Only name, status, classification_ceiling, allowed_scopes and allowed_origins can change."""

  @abstractmethod
  async def delete_client(self, client_id: str) -> bool:
    """Deleting a client deletes the users' connections to it."""

  @abstractmethod
  async def get_grant(self, user_id: str, client_id: str) -> Optional[Dict[str, Any]]:
    pass

  @abstractmethod
  async def record_use(self, user_id: str, client_id: str, when: datetime) -> bool:
    """Note that the user's connection to the client was used, creating it the first time.

    False when the user revoked that connection: the call must be refused."""

  @abstractmethod
  async def list_grants(self, user_id: str) -> List[Dict[str, Any]]:
    """The user's connections with the client name, for the "connected applications" screen."""

  @abstractmethod
  async def revoke_grant(self, user_id: str, client_id: str, when: datetime) -> bool:
    """Cut the user's access through that client. False when there was no active connection."""

  @abstractmethod
  async def restore_grant(self, user_id: str, client_id: str) -> bool:
    """Allow a revoked connection again, only on the user's explicit request."""
