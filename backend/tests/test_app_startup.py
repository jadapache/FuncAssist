"""Application factory: required secrets and the built frontend served next to the API."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import main


# ----------------------------------------------------------------------------- required settings


def test_a_configured_value_satisfies_the_requirement(monkeypatch):
  monkeypatch.delenv("SECRET_KEY", raising=False)
  main._require_setting("configured", "SECRET_KEY")


def test_the_environment_satisfies_the_requirement_when_nothing_is_configured(monkeypatch):
  monkeypatch.setenv("SECRET_KEY", "from-env")
  main._require_setting(None, "SECRET_KEY")


@pytest.mark.parametrize("configured, env", [(None, None), ("", ""), ("   ", None), (None, "  ")])
def test_a_missing_or_blank_value_stops_the_start(monkeypatch, configured, env):
  monkeypatch.delenv("PBKDF2_SALT", raising=False)
  if env is not None:
    monkeypatch.setenv("PBKDF2_SALT", env)
  with pytest.raises(RuntimeError, match="PBKDF2_SALT environment variable is required to start the application"):
    main._require_setting(configured, "PBKDF2_SALT")


def fake_settings(secret_key="k", pbkdf2_salt="s"):
  return SimpleNamespace(secret_key=secret_key, pbkdf2_salt=pbkdf2_salt, cors_origins=["http://localhost:5173"])


def test_the_app_does_not_start_without_a_secret_key(monkeypatch):
  monkeypatch.delenv("SECRET_KEY", raising=False)
  monkeypatch.setattr(main, "get_settings", lambda: fake_settings(secret_key=None))
  with pytest.raises(RuntimeError, match="SECRET_KEY environment variable is required"):
    main.create_app()


def test_the_app_does_not_start_without_a_salt(monkeypatch):
  monkeypatch.delenv("PBKDF2_SALT", raising=False)
  monkeypatch.setattr(main, "get_settings", lambda: fake_settings(pbkdf2_salt=""))
  with pytest.raises(RuntimeError, match="PBKDF2_SALT environment variable is required"):
    main.create_app()


def test_a_configured_app_serves_the_api_docs():
  client = TestClient(main.create_app())
  assert client.get("/docs").status_code == 200


# ----------------------------------------------------------------------------- frontend


@pytest.fixture
def dist(tmp_path, monkeypatch):
  (tmp_path / "assets").mkdir()
  (tmp_path / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
  (tmp_path / "index.html").write_text("<html>spa</html>", encoding="utf-8")
  (tmp_path / "favicon.ico").write_text("icon", encoding="utf-8")
  monkeypatch.setattr(main, "FRONTEND_DIST", tmp_path)
  return tmp_path


def test_the_root_and_client_side_routes_get_the_index(dist):
  client = TestClient(main.create_app())
  assert client.get("/").text == "<html>spa</html>"
  assert client.get("/reunions/42").text == "<html>spa</html>"


def test_built_files_are_served_as_they_are(dist):
  client = TestClient(main.create_app())
  assert client.get("/favicon.ico").text == "icon"
  assert client.get("/assets/app.js").text == "console.log(1)"


def test_a_directory_path_falls_back_to_the_index(dist):
  assert TestClient(main.create_app()).get("/assets").text == "<html>spa</html>"


@pytest.mark.parametrize("path", ["/api", "/api/unknown", "/api/v1/unknown/deep"])
def test_unknown_api_paths_are_not_found_instead_of_the_index(dist, path):
  assert TestClient(main.create_app()).get(path).status_code == 404


def test_a_path_that_only_starts_with_api_still_gets_the_index(dist):
  assert TestClient(main.create_app()).get("/apiary").text == "<html>spa</html>"


def test_without_assets_the_index_is_still_served(dist):
  (dist / "assets" / "app.js").unlink()
  (dist / "assets").rmdir()
  assert TestClient(main.create_app()).get("/x").text == "<html>spa</html>"


def test_without_a_built_frontend_nothing_is_served_at_the_root(tmp_path, monkeypatch):
  monkeypatch.setattr(main, "FRONTEND_DIST", tmp_path)
  assert TestClient(main.create_app()).get("/anything").status_code == 404


def test_a_dist_folder_without_index_serves_nothing(tmp_path, monkeypatch):
  (tmp_path / "assets").mkdir()
  monkeypatch.setattr(main, "FRONTEND_DIST", tmp_path)
  assert TestClient(main.create_app()).get("/assets/x.js").status_code == 404


# ----------------------------------------------------------------------------- app configuration


def test_swagger_remembers_the_authorization():
  assert main.create_app().swagger_ui_parameters == {"persistAuthorization": True}


def test_the_personal_configuration_routes_and_the_spa_catch_all_stay_out_of_the_api_schema(dist):
  paths = main.create_app().openapi()["paths"]
  assert not [path for path in paths if path.startswith("/v1/me") or "full_path" in path]


def test_cors_allows_credentials_from_a_listed_origin():
  client = TestClient(main.create_app())
  response = client.options(
    "/api/auth/me", headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "GET"}
  )
  assert response.headers["access-control-allow-credentials"] == "true"
  assert response.headers["access-control-allow-origin"] == "http://localhost:5173"
