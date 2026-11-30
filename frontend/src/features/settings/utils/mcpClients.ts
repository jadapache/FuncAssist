import type { McpClassificationCeiling, McpClientCreatePayload } from '../types'

export const CEILING_OPTIONS: { value: McpClassificationCeiling; label: string; description: string }[] = [
  {
    value: 'public',
    label: 'Público',
    description: 'Solo información pública. Con este nivel el cliente no ve las herramientas que devuelven datos internos.',
  },
  {
    value: 'internal',
    label: 'Interno',
    description:
      'Información interna de la organización, sin datos personales ni secretos. El contenido confidencial nunca sale hacia un agente externo.',
  },
]

export const SCOPE_OPTIONS: { value: string; label: string }[] = [
  { value: 'knowledge:read', label: 'Base de conocimiento (lectura)' },
  { value: 'documents:read', label: 'Documentos (lectura)' },
  { value: 'integrations:read', label: 'Integraciones sincronizadas (lectura)' },
]

export const ceilingLabel = (value: string): string =>
  CEILING_OPTIONS.find((option) => option.value === value)?.label ?? value

export const scopeLabel = (value: string): string =>
  SCOPE_OPTIONS.find((option) => option.value === value)?.label ?? value

const ORIGIN = /^https:\/\/[^/\s?#]+$/

/** Origins typed one per line or separated by commas, trimmed and without a trailing slash or duplicates. */
export const splitOrigins = (text: string): string[] => {
  const items = text
    .split(/[\n,]/)
    .map((item) => item.trim().replace(/\/+$/, ''))
    .filter(Boolean)
  return Array.from(new Set(items))
}

export type ClientDraft = {
  name: string
  oauthClientId: string
  scopes: string[]
  origins: string
  ceiling: McpClassificationCeiling
}

export type ClientBuild = { ok: true; payload: McpClientCreatePayload } | { ok: false; error: string }

export const buildClientPayload = (draft: ClientDraft): ClientBuild => {
  const name = draft.name.trim()
  const oauthClientId = draft.oauthClientId.trim()
  if (!name) return { ok: false, error: 'El nombre es obligatorio.' }
  if (name.length > 100) return { ok: false, error: 'El nombre admite hasta 100 caracteres.' }
  if (!oauthClientId || /\s/.test(oauthClientId)) {
    return { ok: false, error: 'El identificador OAuth es obligatorio y no puede tener espacios.' }
  }
  if (draft.scopes.length === 0) return { ok: false, error: 'Selecciona al menos un alcance.' }
  const origins = splitOrigins(draft.origins)
  const invalid = origins.find((origin) => !ORIGIN.test(origin))
  if (invalid) return { ok: false, error: `Origen no válido: ${invalid}. Usa https://host, sin ruta.` }
  return {
    ok: true,
    payload: {
      name,
      oauth_client_id: oauthClientId,
      allowed_scopes: draft.scopes,
      allowed_origins: origins,
      classification_ceiling: draft.ceiling,
    },
  }
}
