"""Contracts for the agentic harness (plan phase 0).

These models describe the entities that later phases persist (projects, runs, steps, tool
proposals, approvals, artifact versions and citations). They are pure data contracts: no
storage, no behaviour beyond validation. The TypeScript mirror lives in
`frontend/src/features/agentRuns/types/harness.ts`; keep both in sync.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


def _now() -> datetime:
  return datetime.now(timezone.utc)


class _Contract(BaseModel):
  model_config = ConfigDict(extra="forbid", use_enum_values=True)


class OrgRole(str, Enum):
  OWNER = "owner"
  ADMIN = "admin"
  MEMBER = "member"


class ProjectRole(str, Enum):
  OWNER = "owner"
  EDITOR = "editor"
  REVIEWER = "reviewer"
  VIEWER = "viewer"


class ProjectContext(_Contract):
  """Who is acting, and in which organization/project. Resolved by the backend, never by the model."""

  organization_id: str = Field(min_length=1)
  project_id: str = Field(min_length=1)
  user_id: str = Field(min_length=1)
  org_role: Optional[OrgRole] = None
  project_role: Optional[ProjectRole] = None


class RunStatus(str, Enum):
  QUEUED = "queued"
  PLANNING = "planning"
  AWAITING_APPROVAL = "awaiting_approval"
  EXECUTING = "executing"
  VERIFYING = "verifying"
  PAUSED = "paused"
  COMPLETED = "completed"
  FAILED = "failed"
  CANCELLED = "cancelled"


TERMINAL_RUN_STATUSES = frozenset({RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED})

# Allowed run state transitions (plan phase 3). Terminal states have no exits.
RUN_TRANSITIONS: Dict[RunStatus, frozenset] = {
  RunStatus.QUEUED: frozenset({RunStatus.PLANNING, RunStatus.CANCELLED, RunStatus.FAILED}),
  RunStatus.PLANNING: frozenset({
    RunStatus.EXECUTING, RunStatus.AWAITING_APPROVAL, RunStatus.COMPLETED,
    RunStatus.PAUSED, RunStatus.FAILED, RunStatus.CANCELLED,
  }),
  RunStatus.AWAITING_APPROVAL: frozenset({
    RunStatus.EXECUTING, RunStatus.PLANNING, RunStatus.PAUSED, RunStatus.FAILED, RunStatus.CANCELLED,
  }),
  RunStatus.EXECUTING: frozenset({
    RunStatus.VERIFYING, RunStatus.PLANNING, RunStatus.AWAITING_APPROVAL,
    RunStatus.PAUSED, RunStatus.FAILED, RunStatus.CANCELLED,
  }),
  RunStatus.VERIFYING: frozenset({
    RunStatus.COMPLETED, RunStatus.PLANNING, RunStatus.FAILED, RunStatus.CANCELLED,
  }),
  RunStatus.PAUSED: frozenset({
    RunStatus.PLANNING, RunStatus.EXECUTING, RunStatus.FAILED, RunStatus.CANCELLED,
  }),
  RunStatus.COMPLETED: frozenset(),
  RunStatus.FAILED: frozenset(),
  RunStatus.CANCELLED: frozenset(),
}


def can_transition(current: RunStatus | str, target: RunStatus | str) -> bool:
  return RunStatus(target) in RUN_TRANSITIONS[RunStatus(current)]


class RunLimits(_Contract):
  max_seconds: int = Field(default=600, gt=0)
  max_iterations: int = Field(default=12, gt=0)
  max_tool_calls: int = Field(default=30, gt=0)
  max_tokens: int = Field(default=200_000, gt=0)
  max_cost_usd: float = Field(default=2.0, gt=0)


class AgentRun(_Contract):
  run_id: str = Field(min_length=1)
  context: ProjectContext
  conversation_id: Optional[str] = None
  goal: str = ""
  status: RunStatus = RunStatus.QUEUED
  limits: RunLimits = Field(default_factory=RunLimits)
  created_at: datetime = Field(default_factory=_now)
  updated_at: datetime = Field(default_factory=_now)
  last_sequence: int = Field(default=0, ge=0)
  error_code: Optional[str] = None


class StepKind(str, Enum):
  PLAN = "plan"
  RETRIEVAL = "retrieval"
  MODEL = "model"
  TOOL = "tool"
  APPROVAL = "approval"
  VERIFICATION = "verification"


class StepStatus(str, Enum):
  PENDING = "pending"
  IN_PROGRESS = "in_progress"
  COMPLETED = "completed"
  FAILED = "failed"
  SKIPPED = "skipped"


class ErrorKind(str, Enum):
  TOOL = "tool"
  PROVIDER = "provider"
  AUTHORIZATION = "authorization"
  VALIDATION = "validation"
  LIMIT = "limit"


class AgentStep(_Contract):
  step_id: str = Field(min_length=1)
  run_id: str = Field(min_length=1)
  sequence: int = Field(ge=0)
  kind: StepKind
  label: str = ""
  status: StepStatus = StepStatus.PENDING
  started_at: Optional[datetime] = None
  finished_at: Optional[datetime] = None
  tool_call_id: Optional[str] = None
  error_kind: Optional[ErrorKind] = None
  error_message: Optional[str] = None


class ToolRisk(str, Enum):
  READ = "read"
  PROPOSE = "propose"
  MUTATE = "mutate"


class Citation(_Contract):
  """Points to the exact source that supports a claim."""

  document_id: str = Field(min_length=1)
  document_version: Optional[int] = Field(default=None, ge=1)
  chunk_id: Optional[str] = None
  title: str = ""
  source_type: str = "document"
  source_uri: Optional[str] = None
  page: Optional[int] = Field(default=None, ge=1)
  section: Optional[str] = None
  snippet: Optional[str] = None
  score: Optional[float] = None


class ToolProposal(_Contract):
  """An action the agent wants to take. Mutating proposals always go through an ApprovalRequest."""

  tool_call_id: str = Field(min_length=1)
  run_id: str = Field(min_length=1)
  tool_name: str = Field(min_length=1)
  risk: ToolRisk
  arguments: Dict[str, Any] = Field(default_factory=dict)
  target: Optional[str] = None
  summary: str = ""
  diff: Optional[str] = None
  citations: List[Citation] = Field(default_factory=list)
  idempotency_key: Optional[str] = None

  @model_validator(mode="after")
  def _mutations_are_idempotent(self) -> "ToolProposal":
    if self.risk == ToolRisk.MUTATE and not self.idempotency_key:
      raise ValueError("Mutating proposals require an idempotency_key")
    return self


class ApprovalStatus(str, Enum):
  PENDING = "pending"
  APPROVED = "approved"
  REJECTED = "rejected"
  EXPIRED = "expired"


class ApprovalRequest(_Contract):
  approval_id: str = Field(min_length=1)
  run_id: str = Field(min_length=1)
  context: ProjectContext
  proposal: ToolProposal
  status: ApprovalStatus = ApprovalStatus.PENDING
  requested_at: datetime = Field(default_factory=_now)
  decided_at: Optional[datetime] = None
  decided_by: Optional[str] = None
  reason: Optional[str] = None

  @model_validator(mode="after")
  def _decision_is_complete(self) -> "ApprovalRequest":
    decided = self.status in (ApprovalStatus.APPROVED, ApprovalStatus.REJECTED)
    if decided and not (self.decided_by and self.decided_at):
      raise ValueError("An approved or rejected request needs decided_by and decided_at")
    return self


class ArtifactVersion(_Contract):
  artifact_id: str = Field(min_length=1)
  version: int = Field(ge=1)
  project_id: str = Field(min_length=1)
  run_id: Optional[str] = None
  title: str = ""
  extension: str = "md"
  content: str = ""
  checksum: str = ""
  created_by: str = Field(min_length=1)
  created_at: datetime = Field(default_factory=_now)
  parent_version: Optional[int] = Field(default=None, ge=1)
  citations: List[Citation] = Field(default_factory=list)

  @model_validator(mode="after")
  def _parent_precedes(self) -> "ArtifactVersion":
    if self.parent_version is not None and self.parent_version >= self.version:
      raise ValueError("parent_version must be lower than version")
    return self
