import type { Cpu } from 'lucide-react'

export type TabType = 'ai_models' | 'templates' | 'integrations' | 'knowledge' | 'approvals' | 'projects'

export type BuiltInModel = {
  id: string
  name: string
  tag: string
  description: string
  size: string
  tokens: string
}

export type RecommendedModel = {
  id: string
  name: string
}

export type CloudProvider = {
  id: string
  name: string
  recommendedModels?: RecommendedModel[]
}

export type SettingsTabItem = {
  id: TabType
  label: string
  subtitle: string
  icon: typeof Cpu
  badgeCount?: number
}

export type AISettings = {
  provider: string | null
  model: string | null
  transcription_provider?: string | null
  transcription_model?: string | null
  voice_command_provider?: string | null
  voice_command_model?: string | null
  openai_api_key_set: boolean
  claude_api_key_set: boolean
  groq_api_key_set: boolean
  gemini_api_key_set?: boolean
  openrouter_api_key_set?: boolean
  deepseek_api_key_set?: boolean
  transcription_groq_api_key_set?: boolean
  transcription_openai_api_key_set?: boolean
  ollama_base_url: string
  active_api_key_set?: boolean
  /** Model for auxiliary calls (planning, summaries, map-reduce). Empty: picked from the catalog. */
  fast_model?: string | null
  /** Up to 3 models of the same provider tried in order if the main model fails. */
  fallback_models?: string[]
  /** Names, acronyms and domain terms sent to the transcription model (max 1000 chars). */
  transcription_vocabulary?: string | null
  /** Extra filler words removed by the rule-based cleanup. */
  transcription_fillers?: string[] | null
  /** Transcript cleanup: off, rules (default) or llm. */
  transcription_cleanup?: 'off' | 'rules' | 'llm' | null
  /** auto: diarize with OpenAI when a key is available; off: never. */
  transcription_diarization?: 'auto' | 'off' | null
  /** on: identify speakers in the browser for in-browser jobs by default (slower, ~30 MB of models). */
  transcription_browser_diarization?: 'on' | 'off' | null
}

export type ModelCatalogItem = {
  id: string
  raw_id: string
  name: string
  provider: 'groq' | 'openai' | 'claude' | 'gemini' | 'ollama' | 'builtin' | 'local' | string
  provider_name: string
  description: string
  context_window: string
  context_length: number
  task_type: 'chat_writing' | 'transcription'
  task_label: string
  tier_type: 'free' | 'paid' | 'freemium'
  pricing_prompt: number
  pricing_completion: number
  pricing_label: string
  rate_limits: string
  max_output_tokens?: number
  badge?: string
  is_free: boolean
  size?: string
  accuracy?: string
  is_downloaded?: boolean
  disk_size_mb?: number
  vram_required_mb?: number
  vram_formatted?: string
  tier?: string
  required_features?: string[]
}

export type LocalWhisperModelInfo = {
  id: string
  name: string
  size: string
  accuracy: string
  description: string
  is_downloaded: boolean
  disk_size_mb: number
  file_path?: string | null
}

export type LocalBuiltinModelInfo = {
  id: string
  name: string
  size: string
  tokens?: string
  description: string
  filename?: string
  is_downloaded: boolean
  disk_size_mb: number
  file_path?: string | null
}

export type ModelCatalogResponse = {
  updated_at: string
  source: string
  providers: string[]
  models: ModelCatalogItem[]
  error?: string
}

export type CorporateTemplate = {
  id: string
  title: string
  filename: string
  file_type: string
  file_size: number
  module: string
  tags?: string[]
  created_at: string
}

export type SystemTag = {
  tag: string
  label: string
  description: string
  type?: 'ai' | 'function'
}

export type TemplateDetail = {
  template: CorporateTemplate
  content: string
  header_content?: string
  footer_content?: string
  detected_tags: string[]
  system_tags: SystemTag[]
}

export type AIPromptTemplate = {
  version: number
  feature: string
  allowed_sources?: string[]
  system?: string
  user_template?: string
  [key: string]: unknown
}

export type AIRubric = {
  version: number
  feature: string
  criteria: string[]
  [key: string]: unknown
}


export type UserPreferences = {
  id: string
  user_id: string
  inference_provider: string | null
  inference_model: string | null
  transcription_provider: string | null
  transcription_model: string | null
  language: string
  created_at: string
  updated_at: string
}

export type ProviderCredentialInfo = {
  id?: string
  provider: string
  status?: string
  is_configured?: boolean
  configured?: boolean
  is_valid?: boolean
  last_validated_at: string | null
  validation_error?: string | null
  created_at?: string
  updated_at?: string
}

export type JiraConnectionStatus = {
  connected: boolean
  account_email?: string | null
  cloud_id?: string | null
  jira_url?: string | null
  site_url?: string | null
  scopes?: string[]
  expires_at?: number | null
  status?: string
  configured_at?: string | null
  auth_mode?: string
}

export type McpToolInfo = {
  name: string
  read_only: boolean
}

export type McpServerInfo = {
  id: string
  name: string
  description: string
  status: string
  tools: McpToolInfo[]
}

export type McpAdminTool = McpToolInfo & {
  approved: boolean
  fingerprint: string
  approved_by?: string | null
  approved_at?: string | null
}

export type McpAdminServer = {
  id: string
  name: string
  description: string
  endpoint_url: string
  transport_type: string
  auth_type: string
  status: string
  tools: McpAdminTool[]
  allowed_tools: string[]
  created_at?: string | null
  updated_at?: string | null
}

export type McpServerCreatePayload = {
  name: string
  endpoint_url: string
  description?: string
  transport_type?: string
  auth_type?: string
}

export type McpServerUpdatePayload = Partial<McpServerCreatePayload> & { status?: string }

export type McpToolApprovalInput = {
  name: string
  description?: string
  input_schema?: Record<string, unknown>
  read_only?: boolean
  approved?: boolean
}

export type McpClassificationCeiling = 'public' | 'internal'
export type McpClientStatus = 'approved' | 'disabled'

export type McpExternalClient = {
  id: string
  name: string
  oauth_client_id: string
  status: McpClientStatus
  classification_ceiling: McpClassificationCeiling
  allowed_scopes: string[]
  allowed_origins: string[]
  created_at?: string | null
  updated_at?: string | null
}

export type McpExternalStatus = {
  enabled: boolean
  configured: boolean
  issuer: string | null
  audience: string | null
}

export type McpClientCreatePayload = {
  name: string
  oauth_client_id: string
  allowed_scopes: string[]
  allowed_origins: string[]
  classification_ceiling: McpClassificationCeiling
}

export type McpClientUpdatePayload = Partial<Omit<McpClientCreatePayload, 'oauth_client_id'>> & {
  status?: McpClientStatus
}

export type McpConnection = {
  id: string
  client_id: string
  client_name: string
  client_status: McpClientStatus
  classification_ceiling: McpClassificationCeiling
  scopes: string[]
  revoked_at: string | null
  last_used_at: string | null
}

