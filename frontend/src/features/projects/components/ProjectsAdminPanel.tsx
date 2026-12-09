import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react'
import { Briefcase, FolderOpen, Plus, RefreshCw, Trash2, UserPlus } from 'lucide-react'
import { useToast } from '../../../context/ToastContext'
import type { ProjectRole } from '../../agentRuns/types/harness'
import { projectsApi, type AssignableUser, type Project, type ProjectMember } from '../api/projectsApi'

const ROLE_LABELS: Record<ProjectRole, string> = {
  owner: 'Responsable',
  editor: 'Editor',
  reviewer: 'Revisor',
  viewer: 'Lector',
}

const errorText = (err: unknown, fallback: string) => (err instanceof Error ? err.message : fallback)

/**
 * Admin-only: create projects and decide who belongs to each one. Project knowledge documents are
 * visible only to members; general documents stay visible to everyone.
 */
export const ProjectsAdminPanel = () => {
  const { toast } = useToast()
  const [projects, setProjects] = useState<Project[]>([])
  const [users, setUsers] = useState<AssignableUser[]>([])
  const [selectedId, setSelectedId] = useState('')
  const [members, setMembers] = useState<ProjectMember[]>([])
  const [loading, setLoading] = useState(false)
  const [newKey, setNewKey] = useState('')
  const [newName, setNewName] = useState('')
  const [newUserId, setNewUserId] = useState('')
  const [newRole, setNewRole] = useState<ProjectRole>('editor')

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const [p, u] = await Promise.all([projectsApi.listProjects(), projectsApi.listAssignableUsers()])
      setProjects(p.projects || [])
      setUsers(u.users || [])
    } catch (err) {
      toast.error(errorText(err, 'No se pudieron cargar los proyectos'))
    } finally {
      setLoading(false)
    }
  }, [toast])

  const loadMembers = useCallback(
    async (projectId: string) => {
      try {
        setMembers((await projectsApi.listMembers(projectId)).members || [])
      } catch (err) {
        toast.error(errorText(err, 'No se pudieron cargar los miembros'))
      }
    },
    [toast],
  )

  useEffect(() => {
    void load()
  }, [load])

  useEffect(() => {
    if (selectedId) void loadMembers(selectedId)
  }, [selectedId, loadMembers])

  const userName = useMemo(() => new Map(users.map((u) => [u.id, u.full_name || u.username || u.id])), [users])
  const selected = projects.find((p) => p.id === selectedId)

  const create = async (e: FormEvent) => {
    e.preventDefault()
    try {
      const { project } = await projectsApi.createProject(newKey, newName)
      setNewKey('')
      setNewName('')
      await load()
      setMembers([])
      setSelectedId(project.id)
      toast.success(`Proyecto ${project.key} creado.`)
    } catch (err) {
      toast.error(errorText(err, 'No se pudo crear el proyecto'))
    }
  }

  const addMember = async (e: FormEvent) => {
    e.preventDefault()
    if (!selectedId || !newUserId) return
    try {
      await projectsApi.setMember(selectedId, newUserId, newRole)
      setNewUserId('')
      await loadMembers(selectedId)
    } catch (err) {
      toast.error(errorText(err, 'No se pudo añadir el miembro'))
    }
  }

  const removeMember = async (userId: string) => {
    try {
      await projectsApi.removeMember(selectedId, userId)
      await loadMembers(selectedId)
    } catch (err) {
      toast.error(errorText(err, 'No se pudo quitar el miembro'))
    }
  }

  const toggleArchived = async () => {
    if (!selected) return
    try {
      await projectsApi.updateProject(selected.id, { archived: !selected.archived })
      await load()
    } catch (err) {
      toast.error(errorText(err, 'No se pudo actualizar el proyecto'))
    }
  }

  const inputClass =
    'px-3 py-2 text-xs bg-slate-50 border border-slate-200 rounded-xl text-slate-700 focus:bg-white focus:ring-2 focus:ring-[#002777] outline-hidden'
  const memberIds = new Set(members.map((m) => m.user_id))

  return (
    <div className="card space-y-6 border border-[var(--color-border)] p-6 md:p-8 bg-white rounded-2xl shadow-sm">
      <div className="flex items-center justify-between border-b border-[var(--color-border)] pb-4">
        <div className="flex items-center gap-2.5">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-blue-100 text-[#002777]">
            <Briefcase className="h-5 w-5" />
          </div>
          <div>
            <h2 className="text-lg font-bold text-slate-900">Proyectos</h2>
            <p className="text-xs text-slate-500 mt-0.5">
              Los documentos de un proyecto solo los ven sus miembros. El conocimiento general lo ven todos.
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={() => void load()}
          disabled={loading}
          className="btn-secondary text-xs py-1.5 px-3 flex items-center gap-1.5 cursor-pointer rounded-lg border border-slate-300 hover:bg-slate-50 transition"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
          <span>Actualizar</span>
        </button>
      </div>

      <form onSubmit={create} className="flex flex-wrap items-end gap-2">
        <label className="flex flex-col gap-1 text-xs font-bold text-slate-700">
          Clave
          <input
            className={`${inputClass} w-32 uppercase`}
            value={newKey}
            onChange={(e) => setNewKey(e.target.value)}
            placeholder="MOD"
            required
            minLength={2}
            maxLength={32}
          />
        </label>
        <label className="flex flex-1 min-w-48 flex-col gap-1 text-xs font-bold text-slate-700">
          Nombre
          <input
            className={inputClass}
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            placeholder="Modernización"
            required
          />
        </label>
        <button type="submit" className="btn-primary text-xs py-2 px-3 flex items-center gap-1.5 rounded-lg">
          <Plus className="h-3.5 w-3.5" />
          Crear proyecto
        </button>
      </form>

      <div className="grid gap-4 md:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]">
        <ul className="space-y-1.5" aria-label="Proyectos">
          {projects.length === 0 && <li className="text-xs text-slate-500">Todavía no hay proyectos.</li>}
          {projects.map((p) => (
            <li key={p.id}>
              <button
                type="button"
                onClick={() => {
                  if (p.id !== selectedId) setMembers([])
                  setSelectedId(p.id)
                }}
                aria-pressed={p.id === selectedId}
                className={`w-full rounded-xl border px-3 py-2 text-left text-xs transition ${
                  p.id === selectedId ? 'border-[#002777] bg-blue-50' : 'border-slate-200 hover:bg-slate-50'
                } ${p.archived ? 'opacity-60' : ''}`}
              >
                <span className="font-bold text-slate-900">{p.key}</span> · {p.name}
                {p.archived && <span className="ml-1 text-slate-500">(archivado)</span>}
              </button>
            </li>
          ))}
        </ul>

        {selected ? (
          <div className="space-y-3 rounded-xl border border-slate-200 p-4">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold text-slate-900">
                Miembros de {selected.key} ({members.length})
              </h3>
              <button
                type="button"
                onClick={() => void toggleArchived()}
                className="text-xs flex items-center gap-1 text-slate-600 hover:text-slate-900"
              >
                <FolderOpen className="h-3.5 w-3.5" />
                {selected.archived ? 'Reactivar' : 'Archivar'}
              </button>
            </div>

            <ul className="space-y-1.5">
              {members.map((m) => (
                <li key={m.user_id} className="flex items-center justify-between rounded-lg bg-slate-50 px-3 py-2 text-xs">
                  <span className="font-medium text-slate-800">{userName.get(m.user_id) ?? m.user_id}</span>
                  <span className="flex items-center gap-2">
                    <span className="text-slate-500">{ROLE_LABELS[m.role] ?? m.role}</span>
                    <button
                      type="button"
                      onClick={() => void removeMember(m.user_id)}
                      aria-label={`Quitar a ${userName.get(m.user_id) ?? m.user_id}`}
                      className="p-1 text-slate-400 hover:text-red-600"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </span>
                </li>
              ))}
            </ul>

            <form onSubmit={addMember} className="flex flex-wrap items-center gap-2">
              <select
                aria-label="Usuario"
                className={`${inputClass} flex-1 min-w-40`}
                value={newUserId}
                onChange={(e) => setNewUserId(e.target.value)}
                required
              >
                <option value="">Selecciona un usuario…</option>
                {users
                  .filter((u) => !memberIds.has(u.id))
                  .map((u) => (
                    <option key={u.id} value={u.id}>
                      {u.full_name || u.username}
                    </option>
                  ))}
              </select>
              <select
                aria-label="Rol"
                className={inputClass}
                value={newRole}
                onChange={(e) => setNewRole(e.target.value as ProjectRole)}
              >
                {(Object.keys(ROLE_LABELS) as ProjectRole[]).map((role) => (
                  <option key={role} value={role}>
                    {ROLE_LABELS[role]}
                  </option>
                ))}
              </select>
              <button type="submit" className="btn-secondary text-xs py-2 px-3 flex items-center gap-1.5 rounded-lg border border-slate-300">
                <UserPlus className="h-3.5 w-3.5" />
                Añadir
              </button>
            </form>
          </div>
        ) : (
          <p className="text-xs text-slate-500">Selecciona un proyecto para gestionar sus miembros.</p>
        )}
      </div>
    </div>
  )
}
