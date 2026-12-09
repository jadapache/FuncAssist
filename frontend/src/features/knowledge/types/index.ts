export type KnowledgeDocument = {
  id: string
  filename: string
  tags: string[]
  chunk_count: number
  uploaded_at: string
  char_count: number
  created_by?: string | null
  checksum?: string | null
  version?: number
  source_type?: string
  /** pending/indexing while large files are processed in the background; failed keeps the reason. */
  index_status?: 'pending' | 'indexing' | 'indexed' | 'failed' | string
  index_error?: string | null
  /** null/undefined: general document, visible to everyone. */
  project_id?: string | null
  /** Set on upload when the same bytes were already in the knowledge base. */
  duplicate?: boolean
}

export type KnowledgePathResponse = {
  configured_path: string
  resolved_path: string
  is_custom: boolean
  is_accessible: boolean
  engine?: string
  pgvector_enabled?: boolean
  doc_count?: number
  chunk_count?: number
  ok?: boolean
}

export type KnowledgeIntegrityResponse = {
  ok: boolean
  details: string[]
  db_path: string
}

export type KnowledgeRebuildResponse = {
  ok: boolean
  chunks_reindexed: number
}

export type KnowledgeExportResponse = {
  ok: boolean
  manifest_path: string
  chunks_path: string
}
