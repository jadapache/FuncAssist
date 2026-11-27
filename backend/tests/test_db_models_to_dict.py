"""Dictionaries the ORM models hand to the rest of the application: parsing of stored JSON, defaults and aliases."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from app.db import models
from app.db.models import (
  AIModelCatalogModel,
  McpServerModel,
  TranscriptionModel,
  UserIntegrationModel,
  UserJiraConnectionModel,
)

MOMENT = datetime(2026, 3, 4, 5, 6, 7, tzinfo=timezone.utc)
ISO = "2026-03-04T05:06:07+00:00"


# ----------------------------------------------------------------------------- helpers


def test_a_timestamp_becomes_iso_text_and_nothing_stays_nothing():
  assert models._iso(MOMENT) == ISO
  assert models._iso(None) is None


@pytest.mark.parametrize("raw", [None, "", "not json{"])
def test_missing_or_broken_json_gives_the_default(raw):
  assert models._json_or(raw, ["fallback"]) == ["fallback"]


def test_valid_json_is_parsed():
  assert models._json_or('{"a": [1]}', {}) == {"a": [1]}


def test_each_call_gets_its_own_default():
  assert models._json_or(None, []) is not models._json_or(None, [])


# ----------------------------------------------------------------------------- transcription


def transcription(**fields):
  base = {"id": "12345678-aaaa", "title": "Weekly Sync", "created_at": MOMENT}
  return TranscriptionModel(**{**base, **fields})


def test_a_transcription_exposes_its_stored_parts():
  record = transcription(
    segments_json='[{"text": "hi"}]',
    summary_json='{"summary_text": "s"}',
    progress_json='{"pct": 40}',
    text="hello",
    description="notes",
    original_filename="a.mp3",
    stored_filename="s.mp3",
    audio_path="/x/s.mp3",
    status="running",
    started_at=MOMENT,
    finished_at=MOMENT,
    user_id="u1",
    error_code="E1",
    duration_seconds=12.5,
    model_info="Groq",
    language="en",
  ).to_dict()
  assert record["segments"] == [{"text": "hi"}]
  assert record["summary"] == {"summary_text": "s"}
  assert record["progress"] == {"pct": 40}
  assert (record["started_at"], record["finished_at"], record["created_at"]) == (ISO, ISO, ISO)
  assert record["slug"] == "weekly-sync-12345678"
  assert (record["media_id"], record["filename"], record["original_filename"]) == ("12345678-aaaa", "a.mp3", "a.mp3")
  assert (record["stored_filename"], record["path"], record["text"], record["description"]) == ("s.mp3", "/x/s.mp3", "hello", "notes")
  assert (record["user_id"], record["error_code"], record["model_info"], record["language"]) == ("u1", "E1", "Groq", "en")
  assert record["metadata"]["title"] == "Weekly Sync" and record["metadata"]["description"] == "notes"


def test_a_bare_transcription_gets_empty_defaults():
  record = transcription(created_at=None).to_dict()
  assert (record["segments"], record["summary"], record["progress"]) == ([], None, None)
  assert (record["started_at"], record["finished_at"]) == (None, None)
  assert (record["description"], record["original_filename"], record["stored_filename"], record["path"], record["text"]) == ("", "", "", "", "")
  assert record["model_info"] == "Whisper"
  assert record["created_at"]
  assert record["saved_to_knowledge"] is False and record["document_id"] is None


def test_stored_metadata_is_split_between_record_fields_and_metadata():
  record = transcription(
    metadata_json=json.dumps({"speakers": ["A"], "provider": "groq", "saved_to_knowledge": True, "document_id": "d1", "extra": 1})
  ).to_dict()
  assert record["speakers"] == ["A"] and record["provider"] == "groq"
  assert record["saved_to_knowledge"] is True and record["document_id"] == "d1"
  assert record["metadata"]["extra"] == 1
  assert "speakers" not in record["metadata"]


@pytest.mark.parametrize("field", ["segments_json", "progress_json", "summary_json", "metadata_json"])
def test_broken_stored_json_in_a_transcription_falls_back_to_empty(field):
  record = transcription(**{field: "not json{"}).to_dict()
  assert record["segments"] == [] and record["progress"] is None and record["summary"] is None


@pytest.mark.parametrize(
  "title, expected",
  [
    ("Weekly Sync", "weekly-sync-12345678"),
    ("¡¡¡", "12345678"),
    (None, "transcripcion-12345678"),
    ("a_b  c--d", "a-b-c-d-12345678"),
    ("x" * 80, "x" * 50 + "-12345678"),
  ],
)
def test_the_slug_is_made_of_the_title_and_the_short_id(title, expected):
  assert models._transcription_slug(title, "12345678-aaaa") == expected


def test_a_short_id_is_used_whole_in_the_slug():
  assert models._transcription_slug("Hi", "abc") == "hi-abc"


def test_the_media_block_prefers_the_row_over_stored_media_for_names_and_paths():
  record = transcription(
    stored_filename="s.mp4",
    audio_path="/x/s.mp4",
    metadata_json=json.dumps({"media": {"stored_filename": "old.mp3", "path": "/old", "duration": 3}}),
  ).to_dict()
  media = record["media"]
  assert (media["stored_filename"], media["path"], media["duration"]) == ("s.mp4", "/x/s.mp4", 3)
  assert media["is_video"] is True
  assert (media["id"], media["transcription_id"], media["title"], media["created_at"]) == ("12345678-aaaa", "12345678-aaaa", "Weekly Sync", ISO)


def test_the_media_block_falls_back_to_stored_media_when_the_row_has_no_file():
  media = transcription(metadata_json=json.dumps({"media": {"stored_filename": "old.mp3", "path": "/old"}})).to_dict()["media"]
  assert (media["stored_filename"], media["path"], media["is_video"]) == ("old.mp3", "/old", False)


@pytest.mark.parametrize("name, video", [("a.mp4", True), ("a.mkv", True), ("a.avi", True), ("a.mov", True), ("a.webm", True), ("a.mp3", False), ("", False)])
def test_video_files_are_recognised_by_extension(name, video):
  assert transcription(stored_filename=name).to_dict()["media"]["is_video"] is video


# ----------------------------------------------------------------------------- mcp server


def mcp(**fields):
  base = {"id": "m1", "name": "docs", "endpoint_url": "https://x", "created_at": MOMENT, "updated_at": MOMENT}
  return McpServerModel(**{**base, **fields})


def test_an_mcp_server_lists_its_tools_and_the_approved_names():
  tools = [{"name": "read", "approved": True, "fingerprint": "f1"}, {"name": "write", "approved": False}]
  record = mcp(allowed_tools_json=json.dumps(tools), metadata_json='{"k": 1}', description=None).to_dict()
  assert [tool["name"] for tool in record["tools"]] == ["read", "write"]
  assert record["allowed_tools"] == ["read"]
  assert record["metadata"] == {"k": 1}
  assert record["description"] == ""
  assert (record["created_at"], record["updated_at"]) == (ISO, ISO)


def test_a_bare_mcp_server_has_no_tools_or_metadata():
  record = mcp().to_dict()
  assert (record["tools"], record["allowed_tools"], record["metadata"]) == ([], [], {})


@pytest.mark.parametrize("raw", ["not json{", "5"])
def test_unusable_tools_are_dropped_instead_of_failing(raw):
  assert mcp(allowed_tools_json=raw).to_dict()["tools"] == []


def test_broken_mcp_metadata_falls_back_to_empty():
  assert mcp(metadata_json="not json{").to_dict()["metadata"] == {}


# ----------------------------------------------------------------------------- integrations


def test_a_user_integration_parses_scopes_and_metadata():
  record = UserIntegrationModel(
    id="i1", user_id="u1", provider="jira", scopes_json='["read"]', connection_metadata_json='{"site": "x"}',
    status="connected", created_at=MOMENT, updated_at=None,
  ).to_dict()
  assert (record["scopes"], record["metadata"]) == (["read"], {"site": "x"})
  assert (record["created_at"], record["updated_at"]) == (ISO, None)


def test_a_user_integration_without_or_with_broken_json_has_empty_scopes_and_metadata():
  empty = UserIntegrationModel(id="i1", user_id="u1", provider="jira").to_dict()
  broken = UserIntegrationModel(id="i1", user_id="u1", provider="jira", scopes_json="x{", connection_metadata_json="y{").to_dict()
  assert (empty["scopes"], empty["metadata"]) == ([], {})
  assert (broken["scopes"], broken["metadata"]) == ([], {})


def test_a_jira_connection_parses_scopes_and_hides_tokens():
  record = UserJiraConnectionModel(
    id="j1", user_id="u1", jira_url="https://j", scopes_json='["a", "b"]', access_token_ref="secret", status="connected",
    created_at=MOMENT, updated_at=MOMENT,
  ).to_dict()
  assert record["scopes"] == ["a", "b"] and (record["created_at"], record["updated_at"]) == (ISO, ISO)
  assert "secret" not in json.dumps(record)


@pytest.mark.parametrize("raw", [None, "", "x{"])
def test_a_jira_connection_without_usable_scopes_has_none(raw):
  assert UserJiraConnectionModel(id="j1", user_id="u1", scopes_json=raw).to_dict()["scopes"] == []


# ----------------------------------------------------------------------------- ai model catalog


def catalog(**fields):
  base = {"id": "m", "provider": "groq", "task_type": "chat", "name": "Llama", "is_free": True, "tier_type": "free", "payload_json": '{"extra": 1}'}
  return AIModelCatalogModel(**{**base, **fields})


def test_a_catalog_model_merges_its_payload_with_its_columns():
  record = catalog().to_dict()
  assert record == {"id": "m", "provider": "groq", "task_type": "chat", "name": "Llama", "is_free": True, "tier_type": "free", "extra": 1}


def test_optional_columns_appear_only_when_set_with_their_camel_case_aliases():
  record = catalog(context_window="128k", download_size="4 GB", tier="pro").to_dict()
  assert (record["context_window"], record["contextWindow"]) == ("128k", "128k")
  assert (record["download_size"], record["downloadSize"]) == ("4 GB", "4 GB")
  assert record["tier"] == "pro"
  assert "vram_required_mb" not in record and "required_features" not in record


@pytest.mark.parametrize("megabytes, text", [(512, "~512 MB VRAM"), (999, "~999 MB VRAM"), (1000, "~1.0 GB VRAM"), (2048, "~2.0 GB VRAM"), (0, "~0 MB VRAM")])
def test_vram_is_shown_in_megabytes_or_gigabytes(megabytes, text):
  record = catalog(vram_required_mb=megabytes).to_dict()
  assert (record["vram_required_mb"], record["vramRequiredMB"], record["vram_formatted"]) == (megabytes, megabytes, text)


def test_required_features_are_parsed_and_aliased():
  record = catalog(required_features='["vision"]').to_dict()
  assert (record["required_features"], record["requiredFeatures"]) == (["vision"], ["vision"])


@pytest.mark.parametrize("raw", ["", "x{"])
def test_unusable_required_features_become_an_empty_list(raw):
  assert catalog(required_features=raw).to_dict()["required_features"] == []


def test_a_broken_payload_is_ignored():
  assert "extra" not in catalog(payload_json="x{").to_dict()


# ----------------------------------------------------------------------------- remaining models


def test_a_user_without_email_or_name_shows_empty_email_and_the_username():
  from app.db.models import UserModel

  bare = UserModel(id="u1", username="ana", email=None, full_name=None).to_dict()
  named = UserModel(id="u1", username="ana", email="a@x.co", full_name="Ana L").to_dict()
  assert (bare["email"], bare["full_name"]) == ("", "ana")
  assert (named["email"], named["full_name"]) == ("a@x.co", "Ana L")


def test_an_audit_event_without_details_has_an_empty_dict():
  from app.db.models import AuditEventModel

  assert AuditEventModel(id="a1", action="x", details_json=None, created_at=MOMENT).to_dict()["details"] == {}
  assert AuditEventModel(id="a1", action="x", details_json={"k": 1}).to_dict()["details"] == {"k": 1}


def test_a_chat_session_without_a_document_has_an_empty_one():
  from app.db.models import ChatSessionModel

  assert ChatSessionModel(id="s1", document_content=None).to_dict()["documentContent"] == ""
  assert ChatSessionModel(id="s1", document_content="doc").to_dict()["documentContent"] == "doc"


def test_a_template_takes_its_tag_from_the_column_or_else_from_the_payload():
  from app.db.models import AITemplateModel, AITemplateVersionModel

  for model in (AITemplateModel, AITemplateVersionModel):
    assert model(id="t", payload_json='{"tag": "from-payload"}', tag=None).to_dict()["tag"] == "from-payload"
    assert model(id="t", payload_json="{}", tag="column").to_dict()["tag"] == "column"
    assert model(id="t", payload_json="{}", tag=None).to_dict()["tag"] is None


def test_a_transcription_without_filenames_or_description_shows_empty_text_in_its_media_block():
  record = transcription(original_filename=None, description=None, stored_filename=None, audio_path=None).to_dict()
  media = record["media"]
  assert (media["original_filename"], media["filename"], media["description"]) == ("", "", "")
  assert (media["stored_filename"], media["path"]) == ("", "")


def test_vram_in_gigabytes_keeps_one_decimal():
  assert models._format_vram(1536) == "~1.5 GB VRAM"
