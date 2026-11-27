"""Chat, standup, PRD and test plan repositories against a real PostgreSQL (skipped without TEST_DATABASE_URL)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.db import models
from app.db.models import ChatMessageModel, ChatSessionModel, StandupModel, UserModel
from app.db.repositories import history_repository as hr
from app.db.repositories.history_repository import ChatRepository, PRDRepository, StandupRepository, TestPlanRepository


@pytest_asyncio.fixture
async def session(pg_async_session):
  pg_async_session.add(UserModel(id="u1", username="ana"))
  pg_async_session.add(UserModel(id="u2", username="bob"))
  await pg_async_session.flush()
  return pg_async_session


@pytest.fixture
def chat(session):
  return ChatRepository(session)


# ----------------------------------------------------------------------------- helpers


def test_a_list_is_stored_as_readable_json_and_nothing_as_none():
  assert hr._json_list(["ñandú"]) == '["ñandú"]'
  assert hr._json_list([]) is None and hr._json_list(None) is None


def test_session_values_accept_both_naming_styles_and_keep_text_readable():
  values = hr._session_values({"name": "Reunión", "specification": "prd", "documentContent": "doc", "artifacts": [{"t": "ñ"}], "activeArtifactId": "a1"})
  assert values == {
    "title": "Reunión", "feature_slug": "prd", "document_content": "doc",
    "artifacts_json": '[{"t": "ñ"}]', "active_artifact_id": "a1",
  }
  legacy = hr._session_values({"title": "T", "feature_slug": "f", "document_content": "d", "active_artifact_id": "a2"})
  assert (legacy["title"], legacy["feature_slug"], legacy["document_content"], legacy["active_artifact_id"]) == ("T", "f", "d", "a2")


def test_session_values_have_defaults():
  assert hr._session_values({}) == {
    "title": "Nueva conversación", "feature_slug": "general", "document_content": "",
    "artifacts_json": "[]", "active_artifact_id": None,
  }


def message(id, role, content):
  return SimpleNamespace(id=id, role=role, content=content, to_dict=lambda: {"id": id, "role": role, "content": content})


def test_repeated_ids_and_immediate_repeats_are_dropped():
  messages = [message("1", "user", "hi"), message("1", "user", "other"), message("2", "user", " hi "), message("3", "assistant", "hi"), message("4", "user", "hi")]
  assert [m["id"] for m in hr._without_repeats(messages)] == ["1", "3", "4"]


def test_messages_without_id_or_content_are_kept_and_compared_by_role_and_trimmed_content():
  messages = [message(None, "user", None), message(None, "user", ""), message(None, "user", "x"), message("", "user", "y")]
  kept = hr._without_repeats(messages)
  assert [(m["role"], m["content"]) for m in kept] == [("user", None), ("user", "x"), ("user", "y")]


# ----------------------------------------------------------------------------- sessions


@pytest.mark.asyncio
async def test_a_session_is_created_then_updated_without_wiping_what_the_update_does_not_send(chat):
  created = await chat.save_session({"id": "s1", "user_id": "u1", "title": "A", "documentContent": "doc", "artifacts": [{"id": "x"}]})
  assert created["title"] == "A"
  updated = await chat.save_session({"id": "s1", "title": "B"})
  assert updated["title"] == "B"
  assert (await chat.get_session_artifacts("s1")) == [{"id": "x"}]
  row = await chat._find_session("s1")
  assert row.document_content == "doc" and row.user_id == "u1"


@pytest.mark.asyncio
async def test_an_update_replaces_document_artifacts_and_active_artifact_when_sent(chat):
  await chat.save_session({"id": "s1", "documentContent": "old", "artifacts": [{"id": "x"}]})
  await chat.save_session({"id": "s1", "document_content": "new", "artifacts": [{"id": "y"}], "activeArtifactId": "y"})
  row = await chat._find_session("s1")
  assert (row.document_content, row.active_artifact_id) == ("new", "y")
  assert await chat.get_session_artifacts("s1") == [{"id": "y"}]
  await chat.save_session({"id": "s1", "artifacts": []})
  assert await chat.get_session_artifacts("s1") == []
  assert (await chat._find_session("s1")).active_artifact_id == "y"


@pytest.mark.asyncio
async def test_an_owner_is_assigned_only_when_the_session_has_none(chat):
  await chat.save_session({"id": "s1"})
  await chat.save_session({"id": "s1", "user_id": "u1"})
  await chat.save_session({"id": "s1", "user_id": "u2"})
  assert (await chat._find_session("s1")).user_id == "u1"


@pytest.mark.asyncio
async def test_a_new_session_without_an_id_gets_one_and_stores_text_readable(chat):
  created = await chat.save_session({"title": "Reunión ñ", "artifacts": [{"t": "ñ"}]})
  assert created["id"]
  assert "ñ" in (await chat._find_session(created["id"])).artifacts_json


@pytest.mark.asyncio
async def test_sessions_are_listed_newest_first_filtered_by_user_and_feature_and_limited(chat):
  await chat.save_session({"id": "a", "user_id": "u1", "feature_slug": "prd"})
  await chat.save_session({"id": "b", "user_id": "u1", "feature_slug": "qa"})
  await chat.save_session({"id": "c", "user_id": "u2", "feature_slug": "prd"})
  assert [s["id"] for s in await chat.get_user_sessions()] == ["c", "b", "a"]
  assert [s["id"] for s in await chat.get_user_sessions(user_id="u1")] == ["b", "a"]
  assert [s["id"] for s in await chat.get_user_sessions(feature_slug="prd")] == ["c", "a"]
  assert [s["id"] for s in await chat.get_user_sessions(limit=1)] == ["c"]
  assert len(await chat.get_user_sessions(limit=0)) == 3


@pytest.mark.asyncio
async def test_a_session_comes_with_its_messages_and_only_to_its_owner(chat):
  await chat.save_session({"id": "s1", "user_id": "u1"})
  await chat.save_message("s1", "user", "hello", user_id="u1")
  found = await chat.get_session("s1", user_id="u1")
  assert [m["content"] for m in found["messages"]] == ["hello"]
  assert await chat.get_session("s1", user_id="u2") is None
  assert await chat.get_session("missing") is None
  assert (await chat.get_session("s1"))["id"] == "s1"


@pytest.mark.asyncio
async def test_artifacts_are_read_only_for_the_owner_and_only_valid_dicts(chat):
  await chat.save_session({"id": "s1", "user_id": "u1", "artifacts": [{"id": "x"}]})
  assert await chat.get_session_artifacts("s1", user_id="u2") == []
  assert await chat.get_session_artifacts("missing") == []
  row = await chat._find_session("s1")
  for raw, expected in (("not json", []), ('{"a": 1}', []), ('[1, {"id": "z"}, "s"]', [{"id": "z"}]), ("", []), (None, [])):
    row.artifacts_json = raw
    await chat.session.flush()
    assert await chat.get_session_artifacts("s1") == expected


@pytest.mark.asyncio
async def test_deleting_a_session_removes_it_and_its_messages_only_for_its_owner(chat):
  await chat.save_session({"id": "s1", "user_id": "u1"})
  await chat.save_message("s1", "user", "hello", user_id="u1")
  assert await chat.delete_session("s1", user_id="u2") is True
  assert await chat._find_session("s1") is not None
  assert await chat.delete_session("s1", user_id="u1") is True
  assert await chat._find_session("s1") is None
  assert await chat.get_session_messages("s1") == []


@pytest.mark.asyncio
async def test_deleting_a_session_leaves_the_messages_of_other_sessions(chat):
  await chat.save_session({"id": "s1"})
  await chat.save_session({"id": "s2"})
  await chat.save_message("s1", "user", "one")
  await chat.save_message("s2", "user", "two")
  await chat.delete_session("s1")
  assert [m["content"] for m in await chat.get_session_messages("s2")] == ["two"]


@pytest.mark.asyncio
async def test_deleting_without_an_owner_removes_any_session(chat):
  await chat.save_session({"id": "s1", "user_id": "u1"})
  await chat.delete_session("s1")
  assert await chat._find_session("s1") is None


@pytest.mark.asyncio
async def test_clearing_a_session_keeps_it_but_drops_its_messages(chat):
  await chat.save_session({"id": "s1"})
  await chat.save_session({"id": "s2"})
  await chat.save_message("s1", "user", "one")
  await chat.save_message("s2", "user", "two")
  assert await chat.clear_session("s1") is True
  assert await chat.get_session_messages("s1") == []
  assert len(await chat.get_session_messages("s2")) == 1
  assert await chat._find_session("s1") is not None


# ----------------------------------------------------------------------------- messages


@pytest.mark.asyncio
async def test_a_saved_message_has_defaults_and_touches_its_session(chat):
  await chat.save_session({"id": "s1"})
  before = (await chat._find_session("s1")).updated_at
  saved = await chat.save_message("s1", "user", "hello")
  row = await chat.session.get(ChatMessageModel, saved["id"])
  assert (row.attachments_json, row.context_sources_json) == ("[]", None)
  assert (await chat._find_session("s1")).updated_at >= before


@pytest.mark.asyncio
async def test_a_message_without_a_session_is_still_stored(chat):
  await chat.save_session({"id": "s1"})
  saved = await chat.save_message("s1", "assistant", "hi", context_sources=[{"title": "ñ"}], attachments=[{"name": "a"}])
  row = await chat.session.get(ChatMessageModel, saved["id"])
  assert "ñ" in row.context_sources_json and "a" in row.attachments_json


@pytest.mark.asyncio
async def test_saving_the_same_id_twice_updates_the_message_instead_of_duplicating(chat):
  await chat.save_session({"id": "s1", "user_id": "u1"})
  await chat.save_message("s1", "user", "v1", id="m1", user_id="u1")
  await chat.save_message("s1", "user", "v2", id="m1", user_id="u1", context_sources=[{"t": 1}], attachments=[{"n": 1}])
  rows = (await chat.session.execute(select(ChatMessageModel))).scalars().all()
  assert len(rows) == 1
  assert (rows[0].content, rows[0].context_sources_json, rows[0].attachments_json) == ("v2", '[{"t": 1}]', '[{"n": 1}]')


@pytest.mark.asyncio
async def test_saving_again_with_empty_values_does_not_wipe_the_stored_ones(chat):
  await chat.save_session({"id": "s1", "user_id": "u1"})
  await chat.save_message("s1", "user", "keep", id="m1", user_id="u1", context_sources=[{"t": 1}], attachments=[{"n": 1}])
  await chat.save_message("s1", "user", "", id="m1", user_id="u1")
  row = await chat.session.get(ChatMessageModel, "m1")
  assert (row.content, row.context_sources_json, row.attachments_json) == ("keep", '[{"t": 1}]', '[{"n": 1}]')


@pytest.mark.asyncio
async def test_an_id_owned_by_another_session_or_user_is_never_overwritten(chat):
  await chat.save_session({"id": "s1", "user_id": "u1"})
  await chat.save_session({"id": "s2", "user_id": "u1"})
  await chat.save_message("s1", "user", "mine", id="m1", user_id="u1")
  other_session = await chat.save_message("s2", "user", "theirs", id="m1", user_id="u1")
  other_user = await chat.save_message("s1", "user", "stolen", id="m1", user_id="u2")
  assert other_session["id"] != "m1" and other_user["id"] != "m1"
  assert (await chat.session.get(ChatMessageModel, "m1")).content == "mine"


@pytest.mark.asyncio
async def test_messages_are_read_oldest_first_limited_and_filtered_by_user(chat):
  await chat.save_session({"id": "s1"})
  for text, user in (("one", "u1"), ("two", "u2"), ("three", "u1")):
    await chat.save_message("s1", "user", text, user_id=user)
  assert [m["content"] for m in await chat.get_session_messages("s1")] == ["one", "two", "three"]
  assert [m["content"] for m in await chat.get_session_messages("s1", user_id="u1")] == ["one", "three"]
  assert [m["content"] for m in await chat.get_session_messages("s1", limit=2)] == ["one", "two"]
  assert len(await chat.get_session_messages("s1", limit=0)) == 3
  assert await chat.get_session_messages("other") == []


# ----------------------------------------------------------------------------- summary


@pytest.mark.asyncio
async def test_the_rolling_summary_is_stored_read_and_scoped_to_the_owner(chat):
  await chat.save_session({"id": "s1", "user_id": "u1"})
  assert await chat.get_history_summary("s1") is None
  assert await chat.save_history_summary("s1", "k1", "summary", user_id="u2") is False
  assert await chat.save_history_summary("missing", "k1", "summary") is False
  assert await chat.save_history_summary("s1", "k1", "summary", user_id="u1") is True
  assert await chat.get_history_summary("s1") == ("k1", "summary")
  assert await chat.get_history_summary("s1", user_id="u1") == ("k1", "summary")
  assert await chat.get_history_summary("s1", user_id="u2") is None
  assert await chat.get_history_summary("missing") is None


@pytest.mark.asyncio
async def test_a_partial_summary_counts_as_none_and_saving_keeps_the_session_position(chat):
  await chat.save_session({"id": "s1"})
  row = await chat._find_session("s1")
  stamp = row.updated_at
  await chat.save_history_summary("s1", "k", "")
  assert await chat.get_history_summary("s1") is None
  await chat.save_history_summary("s1", "", "text")
  assert await chat.get_history_summary("s1") is None
  await chat.session.refresh(row)
  assert row.updated_at == stamp


# ----------------------------------------------------------------------------- standups, PRDs, test plans


@pytest.mark.asyncio
async def test_standups_are_created_with_readable_sources_and_listed_newest_first_per_user(session):
  repo = StandupRepository(session)
  first = await repo.create_standup("A", "content", sources=["fuente ñ"], user_id="u1")
  await repo.create_standup("B", "content", user_id="u2")
  await repo.create_standup("C", "content", user_id="u1")
  assert "ñ" in (await session.get(StandupModel, first["id"])).sources_json
  assert (await session.get(StandupModel, (await repo.get_all_standups(user_id="u2"))[0]["id"])).sources_json is None
  assert [s["title"] for s in await repo.get_all_standups()] == ["C", "B", "A"]
  assert [s["title"] for s in await repo.get_all_standups(user_id="u1")] == ["C", "A"]
  assert len(await repo.get_all_standups(limit=1)) == 1
  assert len(await repo.get_all_standups(limit=0)) == 3


@pytest.mark.asyncio
async def test_prd_reviews_have_defaults_and_are_listed_per_user(session):
  repo = PRDRepository(session)
  plain = await repo.create_prd_review("PRD", "content", user_id="u1")
  scored = await repo.create_prd_review("PRD2", "content", score=80, risk_level="LOW", user_id="u2")
  assert (plain["score"], plain["risk_level"]) == (0, "MEDIUM")
  assert (scored["score"], scored["risk_level"]) == (80, "LOW")
  assert [r["prd_title"] for r in await repo.get_all_prd_reviews(user_id="u2")] == ["PRD2"]
  assert [r["prd_title"] for r in await repo.get_all_prd_reviews()] == ["PRD2", "PRD"]


@pytest.mark.asyncio
async def test_test_plans_have_defaults_and_are_listed_per_user(session):
  repo = TestPlanRepository(session)
  plain = await repo.create_test_plan("Login", "content", user_id="u1")
  typed = await repo.create_test_plan("Pay", "content", test_type="regression", user_id="u2")
  assert plain["test_type"] == "general" and typed["test_type"] == "regression"
  assert [p["feature_name"] for p in await repo.get_all_test_plans(user_id="u1")] == ["Login"]
  assert len(await repo.get_all_test_plans(limit=1)) == 1


def test_the_models_module_is_the_one_the_repository_uses():
  assert hr.ChatSessionModel is models.ChatSessionModel
