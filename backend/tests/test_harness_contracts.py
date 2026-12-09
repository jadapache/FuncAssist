"""Phase 0 contracts: harness models, permission matrix and SSE v2 wire format."""

import json
import typing
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.core.harness_permissions import MATRIX, Action, authorize, authorize_tool
from app.schemas.agent_events import AgentEvent, StreamEventType, sse_event
from app.schemas.harness import (
  RUN_TRANSITIONS,
  TERMINAL_RUN_STATUSES,
  AgentRun,
  AgentStep,
  ApprovalRequest,
  ArtifactVersion,
  Citation,
  ProjectContext,
  RunStatus,
  ToolProposal,
  can_transition,
)


def ctx(project_role=None, org_role=None, org="org-a"):
  return ProjectContext(organization_id=org, project_id="p1", user_id="u1",
                        project_role=project_role, org_role=org_role)


def proposal(**overrides):
  data = {"tool_call_id": "tc1", "run_id": "r1", "tool_name": "create_jira_issue",
          "risk": "mutate", "idempotency_key": "k1"}
  data.update(overrides)
  return ToolProposal(**data)


# --- models -----------------------------------------------------------------

def test_project_context_requires_scope():
  with pytest.raises(ValidationError):
    ProjectContext(organization_id="", project_id="p1", user_id="u1")
  with pytest.raises(ValidationError):
    ProjectContext(organization_id="o", project_id="p1", user_id="u1", extra="x")


def test_mutating_proposal_needs_idempotency_key():
  with pytest.raises(ValidationError, match="idempotency_key"):
    proposal(idempotency_key=None)
  assert proposal(risk="read", idempotency_key=None).risk == "read"


def test_decided_approval_needs_who_and_when():
  with pytest.raises(ValidationError):
    ApprovalRequest(approval_id="a1", run_id="r1", context=ctx("editor"), proposal=proposal(), status="approved")
  ok = ApprovalRequest(approval_id="a1", run_id="r1", context=ctx("editor"), proposal=proposal(),
                       status="rejected", decided_by="u1", decided_at=datetime.now(timezone.utc))
  assert ok.status == "rejected"


def test_artifact_version_parent_must_precede():
  base = dict(artifact_id="a", project_id="p1", created_by="u1")
  with pytest.raises(ValidationError):
    ArtifactVersion(version=2, parent_version=2, **base)
  assert ArtifactVersion(version=2, parent_version=1, **base).version == 2


def test_citation_page_is_positive():
  with pytest.raises(ValidationError):
    Citation(document_id="d", page=0)


def test_run_and_step_round_trip_json():
  run = AgentRun(run_id="r1", context=ctx("editor"), goal="Revisar HU")
  assert AgentRun.model_validate_json(run.model_dump_json()) == run
  step = AgentStep(step_id="s1", run_id="r1", sequence=0, kind="tool", tool_call_id="tc1")
  assert json.loads(step.model_dump_json())["kind"] == "tool"


def test_run_transitions():
  assert can_transition("queued", "planning")
  assert can_transition(RunStatus.EXECUTING, RunStatus.AWAITING_APPROVAL)
  assert not can_transition("queued", "completed")
  for terminal in TERMINAL_RUN_STATUSES:
    assert RUN_TRANSITIONS[terminal] == frozenset()
    assert not can_transition(terminal, "planning")
  assert set(RUN_TRANSITIONS) == set(RunStatus)


# --- permissions ------------------------------------------------------------

def test_non_member_is_denied_everything_but_shared_knowledge():
  for action in Action:
    assert authorize(ctx(), action).allowed is (action == Action.KNOWLEDGE_READ)


def test_knowledge_is_readable_across_organizations():
  assert authorize(ctx(), Action.KNOWLEDGE_READ, organization_id="org-b").allowed
  assert not authorize(ctx(org_role="owner"), Action.KNOWLEDGE_WRITE, organization_id="org-b").allowed


def test_cross_organization_is_denied_even_for_org_owner():
  decision = authorize(ctx(org_role="owner"), Action.STORY_READ, organization_id="org-b")
  assert not decision.allowed and decision.reason == "cross_organization"


def test_org_admin_acts_as_project_owner():
  assert authorize(ctx(org_role="admin"), Action.KNOWLEDGE_DELETE).allowed
  assert not authorize(ctx(org_role="member"), Action.KNOWLEDGE_DELETE).allowed


@pytest.mark.parametrize("role,action,allowed", [
  ("viewer", Action.KNOWLEDGE_READ, True),
  ("viewer", Action.RUN_START, False),
  ("reviewer", Action.RUN_START, True),
  ("reviewer", Action.STORY_WRITE, False),
  ("reviewer", Action.APPROVAL_DECIDE, False),
  ("editor", Action.APPROVAL_DECIDE, True),
  ("editor", Action.KNOWLEDGE_DELETE, False),
  ("owner", Action.PROJECT_MANAGE, True),
])
def test_matrix(role, action, allowed):
  assert authorize(ctx(role), action).allowed is allowed


def test_mutating_tools_always_require_approval():
  for role in ("editor", "owner"):
    decision = authorize_tool(ctx(role), "mutate")
    assert decision.allowed and decision.requires_approval
  assert not authorize_tool(ctx("reviewer"), "mutate").allowed
  read = authorize_tool(ctx("viewer"), "read")
  assert read.allowed and not read.requires_approval


def test_matrix_covers_every_action():
  assert set(MATRIX) == set(Action)


# --- SSE v2 wire contract -----------------------------------------------------

def parse_sse(packet: str):
  assert packet.endswith("\n\n")
  lines = packet.rstrip("\n").split("\n")
  event = next(line[6:].strip() for line in lines if line.startswith("event:"))
  data = "\n".join(line[5:].lstrip() for line in lines if line.startswith("data:"))
  return event, json.loads(data)


def test_v2_event_names_are_stable():
  # Clients (frontend/src/features/chat/api/sseV2.ts) switch on these names: adding is fine,
  # renaming or removing breaks them.
  assert set(typing.get_args(StreamEventType)) >= {
    "status", "delta", "tool_call", "tool_result", "artifact_start", "artifact_delta",
    "artifact_end", "plan", "usage", "error", "done",
  }


def test_v2_packet_is_single_frame_with_json_data():
  text = "línea 1\nlínea 2\n\nfin"
  event, data = parse_sse(sse_event("delta", {"text": text, "run_id": "r1", "step_id": "s1"}))
  assert event == "delta"
  assert data == {"text": text, "run_id": "r1", "step_id": "s1"}


def test_model_and_fast_path_render_identically():
  payload = {"name": "search_project_knowledge", "id": "tc1", "at": datetime(2026, 1, 1, tzinfo=timezone.utc)}
  assert AgentEvent(type="tool_call", data=payload).to_sse() == sse_event("tool_call", payload)
