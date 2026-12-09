/**
 * Harness contracts (plan phase 0). Mirror of `backend/app/schemas/harness.py`; keep both in sync.
 * Timestamps travel as ISO-8601 strings.
 */

export type OrgRole = 'owner' | 'admin' | 'member'
export type ProjectRole = 'owner' | 'editor' | 'reviewer' | 'viewer'

export interface ProjectContext {
  organization_id: string
  project_id: string
  user_id: string
  org_role?: OrgRole | null
  project_role?: ProjectRole | null
}

export type RunStatus =
  | 'queued'
  | 'planning'
  | 'awaiting_approval'
  | 'executing'
  | 'verifying'
  | 'paused'
  | 'completed'
  | 'failed'
  | 'cancelled'

export const TERMINAL_RUN_STATUSES: readonly RunStatus[] = ['completed', 'failed', 'cancelled']

export const isTerminalRunStatus = (status: RunStatus): boolean => TERMINAL_RUN_STATUSES.includes(status)

export interface RunLimits {
  max_seconds: number
  max_iterations: number
  max_tool_calls: number
  max_tokens: number
  max_cost_usd: number
}

export interface AgentRun {
  run_id: string
  context: ProjectContext
  conversation_id?: string | null
  goal: string
  status: RunStatus
  limits: RunLimits
  created_at: string
  updated_at: string
  last_sequence: number
  error_code?: string | null
}

export type StepKind = 'plan' | 'retrieval' | 'model' | 'tool' | 'approval' | 'verification'
export type StepStatus = 'pending' | 'in_progress' | 'completed' | 'failed' | 'skipped'
export type ErrorKind = 'tool' | 'provider' | 'authorization' | 'validation' | 'limit'

export interface AgentStep {
  step_id: string
  run_id: string
  sequence: number
  kind: StepKind
  label: string
  status: StepStatus
  started_at?: string | null
  finished_at?: string | null
  tool_call_id?: string | null
  error_kind?: ErrorKind | null
  error_message?: string | null
}

export type ToolRisk = 'read' | 'propose' | 'mutate'

export interface Citation {
  document_id: string
  document_version?: number | null
  chunk_id?: string | null
  title: string
  source_type: string
  source_uri?: string | null
  page?: number | null
  section?: string | null
  snippet?: string | null
  score?: number | null
}

export interface ToolProposal {
  tool_call_id: string
  run_id: string
  tool_name: string
  risk: ToolRisk
  arguments: Record<string, unknown>
  target?: string | null
  summary: string
  diff?: string | null
  citations: Citation[]
  /** Required by the backend when `risk` is `mutate`. */
  idempotency_key?: string | null
}

export type ApprovalStatus = 'pending' | 'approved' | 'rejected' | 'expired'

export interface ApprovalRequest {
  approval_id: string
  run_id: string
  context: ProjectContext
  proposal: ToolProposal
  status: ApprovalStatus
  requested_at: string
  decided_at?: string | null
  decided_by?: string | null
  reason?: string | null
}

export interface ArtifactVersion {
  artifact_id: string
  version: number
  project_id: string
  run_id?: string | null
  title: string
  extension: string
  content: string
  checksum: string
  created_by: string
  created_at: string
  parent_version?: number | null
  citations: Citation[]
}
