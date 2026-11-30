import { useCallback, useEffect, useState } from 'react'
import { Check, Plug, Plus, ShieldCheck, Trash2, X } from 'lucide-react'
import { mcpClientsApi } from '../api/mcpClientsApi'
import type {
  McpClassificationCeiling,
  McpClientStatus,
  McpConnection,
  McpExternalClient,
  McpExternalStatus,
} from '../types'
import {
  buildClientPayload,
  ceilingLabel,
  CEILING_OPTIONS,
  SCOPE_OPTIONS,
  scopeLabel,
  type ClientDraft,
} from '../utils/mcpClients'

const EMPTY_DRAFT: ClientDraft = { name: '', oauthClientId: '', scopes: [], origins: '', ceiling: 'public' }

const messageOf = (error: unknown): string => (error instanceof Error ? error.message : 'No se pudo completar la acción.')

const Chip = ({ children }: { children: string }) => (
  <span className="inline-flex items-center text-[11px] bg-white border border-slate-200 px-2 py-0.5 rounded-md text-slate-700">
    {children}
  </span>
)

const CeilingSelect = ({
  value,
  disabled,
  onChange,
}: {
  value: McpClassificationCeiling
  disabled?: boolean
  onChange: (value: McpClassificationCeiling) => void
}) => (
  <select
    aria-label="Techo de clasificación"
    value={value}
    disabled={disabled}
    onChange={(event) => onChange(event.target.value as McpClassificationCeiling)}
    className="text-xs border border-slate-200 rounded-lg px-2 py-1.5 bg-white text-slate-800"
  >
    {CEILING_OPTIONS.map((option) => (
      <option key={option.value} value={option.value}>
        {option.label}
      </option>
    ))}
  </select>
)

const ClientForm = ({
  initial,
  editing,
  busy,
  onSubmit,
  onCancel,
}: {
  initial: ClientDraft
  editing: boolean
  busy: boolean
  onSubmit: (draft: ClientDraft) => Promise<string | null>
  onCancel: () => void
}) => {
  const [draft, setDraft] = useState<ClientDraft>(initial)
  const [error, setError] = useState<string | null>(null)
  const toggleScope = (scope: string) =>
    setDraft((d) => ({
      ...d,
      scopes: d.scopes.includes(scope) ? d.scopes.filter((s) => s !== scope) : [...d.scopes, scope],
    }))
  const ceiling = CEILING_OPTIONS.find((option) => option.value === draft.ceiling)

  const submit = async () => setError(await onSubmit(draft))

  return (
    <div className="rounded-xl border border-blue-200 bg-blue-50/40 p-4 space-y-4">
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="space-y-1 text-xs font-semibold text-slate-700">
          Nombre
          <input
            value={draft.name}
            onChange={(e) => setDraft({ ...draft, name: e.target.value })}
            maxLength={100}
            className="w-full border border-slate-200 rounded-lg px-3 py-2 text-sm font-normal bg-white"
          />
        </label>
        <label className="space-y-1 text-xs font-semibold text-slate-700">
          Identificador OAuth (client id del proveedor)
          <input
            value={draft.oauthClientId}
            disabled={editing}
            onChange={(e) => setDraft({ ...draft, oauthClientId: e.target.value })}
            className="w-full border border-slate-200 rounded-lg px-3 py-2 text-sm font-mono font-normal bg-white disabled:bg-slate-100"
          />
        </label>
      </div>

      <fieldset className="space-y-2">
        <legend className="text-xs font-semibold text-slate-700">Alcances permitidos</legend>
        {SCOPE_OPTIONS.map((option) => (
          <label key={option.value} className="flex items-center gap-2 text-sm text-slate-700">
            <input type="checkbox" checked={draft.scopes.includes(option.value)} onChange={() => toggleScope(option.value)} />
            {option.label}
          </label>
        ))}
      </fieldset>

      <div className="space-y-1">
        <span className="text-xs font-semibold text-slate-700">Techo de clasificación</span>
        <div>
          <CeilingSelect value={draft.ceiling} onChange={(ceilingValue) => setDraft({ ...draft, ceiling: ceilingValue })} />
        </div>
        {ceiling && <p className="text-xs text-slate-500">{ceiling.description}</p>}
      </div>

      <label className="block space-y-1 text-xs font-semibold text-slate-700">
        Orígenes de navegador permitidos (opcional, uno por línea)
        <textarea
          value={draft.origins}
          onChange={(e) => setDraft({ ...draft, origins: e.target.value })}
          rows={2}
          placeholder="https://claude.ai"
          className="w-full border border-slate-200 rounded-lg px-3 py-2 text-sm font-mono font-normal bg-white"
        />
      </label>

      {error && (
        <p role="alert" className="text-xs text-red-600">
          {error}
        </p>
      )}
      <div className="flex gap-2">
        <button
          type="button"
          disabled={busy}
          onClick={submit}
          className="inline-flex items-center gap-1.5 text-xs font-semibold bg-blue-600 text-white px-3 py-2 rounded-lg disabled:opacity-50"
        >
          <Check className="h-3.5 w-3.5" />
          {editing ? 'Guardar cambios' : 'Aprobar cliente'}
        </button>
        <button type="button" onClick={onCancel} className="inline-flex items-center gap-1.5 text-xs text-slate-600 px-3 py-2">
          <X className="h-3.5 w-3.5" />
          Cancelar
        </button>
      </div>
    </div>
  )
}

const draftOf = (client: McpExternalClient): ClientDraft => ({
  name: client.name,
  oauthClientId: client.oauth_client_id,
  scopes: client.allowed_scopes,
  origins: client.allowed_origins.join('\n'),
  ceiling: client.classification_ceiling,
})

const ClientCard = ({
  client,
  busy,
  onEdit,
  onCeiling,
  onStatus,
  onDelete,
}: {
  client: McpExternalClient
  busy: boolean
  onEdit: () => void
  onCeiling: (value: McpClassificationCeiling) => void
  onStatus: (status: McpClientStatus) => void
  onDelete: () => void
}) => {
  const approved = client.status === 'approved'
  return (
    <div className="rounded-xl border border-slate-200 bg-slate-50/60 p-4 space-y-3">
      <div className="flex items-center gap-2 flex-wrap">
        <span className="text-sm font-bold text-slate-900">{client.name}</span>
        <span className="font-mono text-[11px] text-slate-500">{client.oauth_client_id}</span>
        <span
          className={`text-[11px] font-semibold px-2.5 py-0.5 rounded-full border ${
            approved ? 'text-emerald-700 bg-emerald-50 border-emerald-200' : 'text-slate-500 bg-slate-200 border-slate-300'
          }`}
        >
          {approved ? 'Aprobado' : 'Desactivado'}
        </span>
      </div>
      <div className="flex flex-wrap gap-2">
        {client.allowed_scopes.map((scope) => (
          <Chip key={scope}>{scopeLabel(scope)}</Chip>
        ))}
        {client.allowed_origins.map((origin) => (
          <Chip key={origin}>{origin}</Chip>
        ))}
      </div>
      <div className="flex items-center gap-3 flex-wrap">
        <label className="flex items-center gap-2 text-xs text-slate-600">
          Techo
          <CeilingSelect value={client.classification_ceiling} disabled={busy} onChange={onCeiling} />
        </label>
        <button type="button" disabled={busy} onClick={onEdit} className="text-xs font-semibold text-blue-700">
          Editar
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() => onStatus(approved ? 'disabled' : 'approved')}
          className="text-xs font-semibold text-slate-700"
        >
          {approved ? 'Desactivar' : 'Activar'}
        </button>
        <button type="button" disabled={busy} onClick={onDelete} className="inline-flex items-center gap-1 text-xs font-semibold text-red-600">
          <Trash2 className="h-3.5 w-3.5" />
          Eliminar
        </button>
      </div>
    </div>
  )
}

const AdminPanel = ({ onError }: { onError: (message: string | null) => void }) => {
  const [status, setStatus] = useState<McpExternalStatus | null>(null)
  const [clients, setClients] = useState<McpExternalClient[]>([])
  const [mode, setMode] = useState<'closed' | 'new' | string>('closed')
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    try {
      const [nextStatus, nextClients] = await Promise.all([mcpClientsApi.getExternalStatus(), mcpClientsApi.listClients()])
      setStatus(nextStatus)
      setClients(nextClients)
    } catch (error) {
      onError(messageOf(error))
    }
  }, [onError])

  useEffect(() => {
    void load()
  }, [load])

  const run = async (action: () => Promise<unknown>): Promise<string | null> => {
    setBusy(true)
    onError(null)
    try {
      await action()
      await load()
      return null
    } catch (error) {
      const message = messageOf(error)
      onError(message)
      return message
    } finally {
      setBusy(false)
    }
  }

  const submit = async (draft: ClientDraft): Promise<string | null> => {
    const built = buildClientPayload(draft)
    if (!built.ok) return built.error
    const editing = mode !== 'new' ? mode : null
    const { oauth_client_id: _ignored, ...changes } = built.payload
    const error = await run(() =>
      editing ? mcpClientsApi.updateClient(editing, changes) : mcpClientsApi.createClient(built.payload),
    )
    if (!error) setMode('closed')
    return error
  }

  const remove = async (client: McpExternalClient) => {
    if (!window.confirm(`¿Eliminar el cliente ${client.name}? Sus conexiones dejarán de funcionar.`)) return
    await run(() => mcpClientsApi.deleteClient(client.id))
  }

  const editing = clients.find((client) => client.id === mode)

  return (
    <div className="space-y-4">
      <div className="rounded-xl border border-slate-200 p-4 space-y-2">
        <div className="flex items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <ShieldCheck className="h-4 w-4 text-slate-500" />
            <span className="text-sm font-semibold text-slate-900">Acceso de agentes externos</span>
          </div>
          <label className="flex items-center gap-2 text-xs text-slate-700">
            <input
              type="checkbox"
              role="switch"
              aria-label="Activar el endpoint MCP"
              checked={status?.enabled ?? false}
              disabled={busy || !status || (!status.configured && !status.enabled)}
              onChange={(event) => void run(() => mcpClientsApi.setExternalEnabled(event.target.checked))}
            />
            {status?.enabled ? 'Activado' : 'Desactivado'}
          </label>
        </div>
        {status && !status.configured && (
          <p className="text-xs text-amber-700">
            Falta configurar el proveedor de identidad (MCP_OAUTH_ISSUER y MCP_OAUTH_JWKS_URL, ambos HTTPS). Hasta
            entonces el endpoint no se puede activar.
          </p>
        )}
        {status?.configured && (
          <p className="text-xs text-slate-500">
            Proveedor: <span className="font-mono">{status.issuer}</span> · Endpoint:{' '}
            <span className="font-mono">{status.audience}</span>
          </p>
        )}
      </div>

      <div className="flex items-center justify-between">
        <h4 className="text-sm font-semibold text-slate-900">Clientes aprobados</h4>
        <button
          type="button"
          onClick={() => setMode('new')}
          className="inline-flex items-center gap-1.5 text-xs font-semibold text-blue-700"
        >
          <Plus className="h-3.5 w-3.5" />
          Aprobar cliente
        </button>
      </div>

      {mode === 'new' && (
        <ClientForm initial={EMPTY_DRAFT} editing={false} busy={busy} onSubmit={submit} onCancel={() => setMode('closed')} />
      )}
      {editing && (
        <ClientForm initial={draftOf(editing)} editing busy={busy} onSubmit={submit} onCancel={() => setMode('closed')} />
      )}

      {clients.length === 0 ? (
        <p className="text-xs text-slate-500">
          Ningún cliente aprobado. Un cliente nuevo empieza en el nivel Público: no ve herramientas con datos internos hasta
          que subas su techo.
        </p>
      ) : (
        clients.map((client) => (
          <ClientCard
            key={client.id}
            client={client}
            busy={busy}
            onEdit={() => setMode(client.id)}
            onCeiling={(value) => void run(() => mcpClientsApi.updateClient(client.id, { classification_ceiling: value }))}
            onStatus={(next) => void run(() => mcpClientsApi.updateClient(client.id, { status: next }))}
            onDelete={() => void remove(client)}
          />
        ))
      )}
    </div>
  )
}

const ConnectionsPanel = ({ onError }: { onError: (message: string | null) => void }) => {
  const [connections, setConnections] = useState<McpConnection[]>([])
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    try {
      setConnections(await mcpClientsApi.listConnections())
    } catch (error) {
      onError(messageOf(error))
    }
  }, [onError])

  useEffect(() => {
    void load()
  }, [load])

  const change = async (connection: McpConnection) => {
    if (!connection.revoked_at && !window.confirm(`¿Revocar el acceso de ${connection.client_name} a tu cuenta?`)) return
    setBusy(true)
    onError(null)
    try {
      await (connection.revoked_at
        ? mcpClientsApi.restoreConnection(connection.client_id)
        : mcpClientsApi.revokeConnection(connection.client_id))
      await load()
    } catch (error) {
      onError(messageOf(error))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-3">
      <h4 className="text-sm font-semibold text-slate-900">Aplicaciones conectadas</h4>
      {connections.length === 0 ? (
        <p className="text-xs text-slate-500">
          Ninguna aplicación externa ha accedido todavía a tu cuenta. Aparecerán aquí cuando uses un agente aprobado.
        </p>
      ) : (
        connections.map((connection) => {
          const revoked = Boolean(connection.revoked_at)
          return (
            <div key={connection.id} className="rounded-xl border border-slate-200 bg-slate-50/60 p-4 space-y-2">
              <div className="flex items-center justify-between gap-3 flex-wrap">
                <div className="flex items-center gap-2">
                  <Plug className={`h-4 w-4 ${revoked ? 'text-slate-400' : 'text-emerald-600'}`} />
                  <span className="text-sm font-bold text-slate-900">{connection.client_name}</span>
                  <span className="text-[11px] text-slate-500">{revoked ? 'Acceso revocado' : `Nivel ${ceilingLabel(connection.classification_ceiling)}`}</span>
                </div>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void change(connection)}
                  className={`text-xs font-semibold ${revoked ? 'text-blue-700' : 'text-red-600'}`}
                >
                  {revoked ? 'Restablecer acceso' : 'Revocar acceso'}
                </button>
              </div>
              <div className="flex flex-wrap gap-2">
                {connection.scopes.map((scope) => (
                  <Chip key={scope}>{scopeLabel(scope)}</Chip>
                ))}
              </div>
              {connection.last_used_at && (
                <p className="text-[11px] text-slate-400">Último uso: {new Date(connection.last_used_at).toLocaleString()}</p>
              )}
            </div>
          )
        })
      )}
    </div>
  )
}

export interface MCPExternalClientsSectionProps {
  isAdmin: boolean
}

export const MCPExternalClientsSection = ({ isAdmin }: MCPExternalClientsSectionProps) => {
  const [error, setError] = useState<string | null>(null)
  return (
    <section className="space-y-6" aria-label="Agentes externos MCP">
      <div>
        <h3 className="text-base font-bold text-slate-900">Agentes externos</h3>
        <p className="text-xs text-slate-500 max-w-2xl">
          Aplicaciones de IA ajenas a FuncAssist (como Claude o Gemini) que consultan tu información en modo solo lectura.
          Solo se conectan las aprobadas por un administrador, con tus permisos y sin acceso a contenido confidencial.
        </p>
      </div>
      {error && (
        <p role="alert" className="text-xs text-red-600 bg-red-50 border border-red-200 rounded-lg px-3 py-2">
          {error}
        </p>
      )}
      {isAdmin && <AdminPanel onError={setError} />}
      <ConnectionsPanel onError={setError} />
    </section>
  )
}
