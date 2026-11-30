"""Registration and profile update: what is accepted and what is refused, with an in-memory user repository."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.api import auth
from app.api.deps import get_current_user, get_user_repository
from app.main import create_app

GOOD_PASSWORD = "Str0ng!Password"


class FakeUsers:
  def __init__(self, status="pending"):
    self.users: dict[str, dict] = {}
    self.status = status
    self.updates: list[tuple[str, dict]] = []

  async def get_by_username(self, username):
    return self.users.get(username)

  async def create_user_with_password(self, **fields):
    user = {"id": f"id-{fields['username']}", **fields, "status": self.status}
    self.users[fields["username"]] = user
    return user

  async def update(self, user_id, updates):
    self.updates.append((user_id, updates))
    return {"id": user_id, "username": "ana", "full_name": updates.get("full_name", "Ana"), "password_hash": "secret"}


@pytest.fixture
def users():
  return FakeUsers()


@pytest.fixture
def client(users):
  app = create_app()
  app.dependency_overrides[get_user_repository] = lambda: users
  app.dependency_overrides[get_current_user] = lambda: {"id": "u1", "username": "ana", "full_name": "Ana"}
  return TestClient(app, base_url="https://testserver")


def register(client, **overrides):
  body = {"username": "ana", "password": GOOD_PASSWORD, "email": "ana@example.com", "full_name": "Ana Lopez", **overrides}
  return client.post("/api/auth/register", json=body)


# ----------------------------------------------------------------------------- register


def test_a_valid_registration_is_pending_and_hides_the_password_hash(client, users):
  response = register(client)
  assert response.status_code == 200
  body = response.json()
  assert body["status"] == "pending" and "Solicitud de acceso enviada" in body["message"]
  assert "password_hash" not in body["user"] and "password_salt" not in body["user"]
  assert "funcassist_session" not in response.cookies
  assert users.users["ana"]["status"] == "pending"


def test_an_approved_registration_signs_the_user_in(client, users):
  users.status = "approved"
  response = register(client, role="admin")
  assert response.json()["status"] == "approved" and "aprobada automáticamente" in response.json()["message"]
  assert "funcassist_session" in response.cookies


def test_names_and_email_are_stored_trimmed(client, users):
  register(client, username="  ana  ", full_name="  Ana Lopez  ", email="  ana@example.com  ")
  stored = users.users["ana"]
  assert (stored["username"], stored["full_name"], stored["email"]) == ("ana", "Ana Lopez", "ana@example.com")


def test_a_username_that_is_too_short_once_trimmed_is_refused(client):
  response = register(client, username=" ab ")
  assert response.status_code == 400
  assert response.json()["detail"] == "El nombre de usuario debe tener entre 3 y 20 caracteres."


def test_a_username_with_symbols_is_refused_by_the_request_model(client):
  assert register(client, username="ana_lopez").status_code == 422


def test_a_blank_full_name_is_refused(client):
  response = register(client, full_name="   ")
  assert (response.status_code, response.json()["detail"]) == (400, "El nombre completo es requerido.")


@pytest.mark.parametrize("email", ["not-an-email", "   ", "a@b", "@example.com"])
def test_an_invalid_email_is_refused(client, email):
  response = register(client, email=email)
  assert (response.status_code, response.json()["detail"]) == (400, "El correo electrónico ingresado no es válido.")


@pytest.mark.parametrize("password", ["alllowercase1!", "NoDigitsHere!!", "NoSpecial12345", "Sh0rt!Aa"])
def test_a_weak_password_is_refused(client, password):
  response = register(client, password=password)
  assert response.status_code in (400, 422)
  if response.status_code == 400:
    assert response.json()["detail"] == auth._PASSWORD_RULE


def test_a_taken_username_is_refused_without_creating_another_user(client, users):
  register(client)
  users.users["ana"]["marker"] = True
  response = register(client)
  assert (response.status_code, response.json()["detail"]) == (400, "El usuario 'ana' ya está registrado.")
  assert users.users["ana"]["marker"] is True


# ----------------------------------------------------------------------------- update profile


def update(client, **body):
  return client.put("/api/auth/me", json=body)


def test_an_empty_update_changes_nothing(client, users):
  response = update(client)
  assert response.status_code == 200 and users.updates == []
  assert response.json() == {"message": "Perfil actualizado exitosamente.", "user": {"id": "u1", "username": "ana", "full_name": "Ana"}}


def test_blank_fields_are_ignored(client, users):
  update(client, full_name="   ", email="  ", password="  ")
  assert users.updates == []


def test_the_name_and_email_are_updated_trimmed_and_the_user_is_returned_sanitized(client, users):
  response = update(client, full_name="  New Name  ", email=" new@example.com ")
  assert users.updates == [("u1", {"full_name": "New Name", "email": "new@example.com"})]
  assert response.json()["user"] == {"id": "u1", "username": "ana", "full_name": "New Name"}


def test_a_new_password_is_stored_hashed(client, users):
  update(client, password=f"  {GOOD_PASSWORD}  ")
  updates = users.updates[0][1]
  assert set(updates) == {"password_hash", "password_salt"}
  assert GOOD_PASSWORD not in updates.values()


def test_a_name_longer_than_80_characters_is_refused(client, users):
  response = update(client, full_name="x" * 81)
  assert (response.status_code, response.json()["detail"]) == (400, "El nombre completo no puede superar los 80 caracteres.")
  assert users.updates == []


def test_a_name_of_exactly_80_characters_is_accepted(client, users):
  assert update(client, full_name="x" * 80).status_code == 200


def test_an_invalid_email_update_is_refused(client, users):
  response = update(client, email="nope")
  assert (response.status_code, response.json()["detail"]) == (400, "El correo electrónico ingresado no es válido.")
  assert users.updates == []


def test_a_weak_password_update_is_refused(client, users):
  response = update(client, password="weak")
  assert (response.status_code, response.json()["detail"]) == (400, auth._PASSWORD_RULE)
  assert users.updates == []


def test_the_current_user_is_kept_when_the_repository_returns_nothing(client, users):
  async def nothing(user_id, updates):
    return None

  users.update = nothing
  response = update(client, full_name="New")
  assert response.json()["user"]["full_name"] == "Ana"


# ----------------------------------------------------------------------------- login of legacy users


def login(client, password="Whatever123!"):
  return client.post("/api/auth/login", json={"username": "ana", "password": password})


@pytest.mark.parametrize("missing", ["password_salt", "password_hash"])
def test_a_legacy_user_missing_its_hash_or_salt_gets_one_from_the_first_login(client, users, missing):
  user = {"id": "u1", "username": "ana", "password_hash": "old-hash", "password_salt": "old-salt", "status": "approved", "role": "user"}
  user[missing] = None
  users.users["ana"] = user
  assert login(client).status_code == 200
  assert set(users.updates[0][1]) == {"password_hash", "password_salt"}


def test_a_user_with_hash_and_salt_is_not_rehashed_and_a_wrong_password_is_refused(client, users):
  hash_, salt = auth.hash_password("Right123!Pass")
  users.users["ana"] = {"id": "u1", "username": "ana", "password_hash": hash_, "password_salt": salt, "status": "approved", "role": "user"}
  assert login(client, "Wrong123!Pass").status_code == 401
  assert login(client, "Right123!Pass").status_code == 200
  assert users.updates == []
