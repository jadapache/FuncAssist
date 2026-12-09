import { API_BASE, getAuthHeaders, handleResponse } from '../../../api/client'
import type { ProjectRole } from '../../agentRuns/types/harness'

export type Project = {
  id: string
  key: string
  name: string
  description: string
  archived: boolean
  created_by?: string | null
  created_at?: string | null
}

export type ProjectMember = {
  id?: string
  project_id: string
  user_id: string
  role: ProjectRole
}

export type AssignableUser = { id: string; username?: string | null; full_name?: string | null }

const json = (method: string, body?: unknown): RequestInit => ({
  method,
  headers: { 'Content-Type': 'application/json', ...getAuthHeaders() },
  body: body === undefined ? undefined : JSON.stringify(body),
})

/** Projects: admins create them and manage members; everyone else sees the projects they belong to. */
export const projectsApi = {
  listProjects: () =>
    fetch(`${API_BASE}/api/projects`, { headers: { ...getAuthHeaders() } }).then((r) =>
      handleResponse<{ projects: Project[] }>(r),
    ),

  listAssignableUsers: () =>
    fetch(`${API_BASE}/api/projects/assignable-users`, { headers: { ...getAuthHeaders() } }).then((r) =>
      handleResponse<{ users: AssignableUser[] }>(r),
    ),

  createProject: (key: string, name: string, description = '') =>
    fetch(`${API_BASE}/api/projects`, json('POST', { key, name, description })).then((r) =>
      handleResponse<{ project: Project }>(r),
    ),

  updateProject: (id: string, changes: Partial<Pick<Project, 'name' | 'description' | 'archived'>>) =>
    fetch(`${API_BASE}/api/projects/${encodeURIComponent(id)}`, json('PATCH', changes)).then((r) =>
      handleResponse<{ project: Project }>(r),
    ),

  listMembers: (id: string) =>
    fetch(`${API_BASE}/api/projects/${encodeURIComponent(id)}/members`, { headers: { ...getAuthHeaders() } }).then(
      (r) => handleResponse<{ members: ProjectMember[] }>(r),
    ),

  setMember: (id: string, userId: string, role: ProjectRole = 'editor') =>
    fetch(
      `${API_BASE}/api/projects/${encodeURIComponent(id)}/members/${encodeURIComponent(userId)}`,
      json('PUT', { role }),
    ).then((r) => handleResponse<{ member: ProjectMember }>(r)),

  removeMember: (id: string, userId: string) =>
    fetch(
      `${API_BASE}/api/projects/${encodeURIComponent(id)}/members/${encodeURIComponent(userId)}`,
      json('DELETE'),
    ).then((r) => handleResponse<{ ok: boolean }>(r)),
}
