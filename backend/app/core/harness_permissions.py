"""Permission matrix for the agentic harness (plan phase 0).

The backend decides; the model never does. `authorize` is a pure function over a
`ProjectContext` so it can be tested exhaustively and reused by every endpoint and tool.

Rules:
- Reading the knowledge base is open to every authenticated user (shared context).
- A request for another organization is always denied.
- Organization owners/admins act as project owners inside their own organization.
- Otherwise the project role decides; a user without a project role gets nothing.
- Mutating tools are never executed directly: when allowed they require approval.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from app.schemas.harness import OrgRole, ProjectContext, ProjectRole, ToolRisk


class Action(str, Enum):
  KNOWLEDGE_READ = "knowledge.read"
  KNOWLEDGE_WRITE = "knowledge.write"
  KNOWLEDGE_DELETE = "knowledge.delete"
  STORY_READ = "story.read"
  STORY_WRITE = "story.write"
  RUN_START = "run.start"
  RUN_READ = "run.read"
  RUN_CANCEL = "run.cancel"
  APPROVAL_DECIDE = "approval.decide"
  PROJECT_MANAGE = "project.manage"
  TOOL_READ = "tool.read"
  TOOL_PROPOSE = "tool.propose"
  TOOL_MUTATE = "tool.mutate"


_V, _R, _E, _O = ProjectRole.VIEWER, ProjectRole.REVIEWER, ProjectRole.EDITOR, ProjectRole.OWNER

# Minimum roles allowed per action.
MATRIX: dict[Action, frozenset[ProjectRole]] = {
  Action.KNOWLEDGE_READ: frozenset({_V, _R, _E, _O}),
  Action.KNOWLEDGE_WRITE: frozenset({_E, _O}),
  Action.KNOWLEDGE_DELETE: frozenset({_O}),
  Action.STORY_READ: frozenset({_V, _R, _E, _O}),
  Action.STORY_WRITE: frozenset({_E, _O}),
  Action.RUN_START: frozenset({_R, _E, _O}),
  Action.RUN_READ: frozenset({_V, _R, _E, _O}),
  Action.RUN_CANCEL: frozenset({_R, _E, _O}),
  Action.APPROVAL_DECIDE: frozenset({_E, _O}),
  Action.PROJECT_MANAGE: frozenset({_O}),
  Action.TOOL_READ: frozenset({_V, _R, _E, _O}),
  Action.TOOL_PROPOSE: frozenset({_R, _E, _O}),
  Action.TOOL_MUTATE: frozenset({_E, _O}),
}

# The knowledge base is shared by design: every authenticated user reads all of it,
# whatever their organization or project. Writing and deleting stay restricted.
SHARED_ACTIONS: frozenset[Action] = frozenset({Action.KNOWLEDGE_READ})

_TOOL_ACTION = {
  ToolRisk.READ: Action.TOOL_READ,
  ToolRisk.PROPOSE: Action.TOOL_PROPOSE,
  ToolRisk.MUTATE: Action.TOOL_MUTATE,
}


@dataclass(frozen=True)
class Decision:
  allowed: bool
  requires_approval: bool = False
  reason: str = ""


def effective_project_role(ctx: ProjectContext) -> ProjectRole | None:
  if ctx.org_role in (OrgRole.OWNER, OrgRole.ADMIN, OrgRole.OWNER.value, OrgRole.ADMIN.value):
    return ProjectRole.OWNER
  return ProjectRole(ctx.project_role) if ctx.project_role else None


def authorize(ctx: ProjectContext, action: Action, *, organization_id: str | None = None) -> Decision:
  """Decide whether `ctx` may perform `action`, optionally on a resource of `organization_id`."""
  if action in SHARED_ACTIONS:
    return Decision(True)
  if organization_id is not None and organization_id != ctx.organization_id:
    return Decision(False, reason="cross_organization")
  role = effective_project_role(ctx)
  if role is None:
    return Decision(False, reason="not_a_project_member")
  if role not in MATRIX[action]:
    return Decision(False, reason=f"role_{role.value}_cannot_{action.value}")
  return Decision(True, requires_approval=action == Action.TOOL_MUTATE)


def authorize_tool(ctx: ProjectContext, risk: ToolRisk | str, *, organization_id: str | None = None) -> Decision:
  return authorize(ctx, _TOOL_ACTION[ToolRisk(risk)], organization_id=organization_id)
