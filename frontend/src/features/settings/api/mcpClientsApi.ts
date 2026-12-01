import { API_BASE, getAuthHeaders, handleResponse } from '../../../api/client'
import type {
  McpClientCreatePayload,
  McpClientUpdatePayload,
  McpConnection,
  McpExternalClient,
  McpExternalStatus,
} from '../types'

const JSON_HEADERS = () => ({ 'Content-Type': 'application/json', ...getAuthHeaders() })
const clientUrl = (id: string) => `${API_BASE}/api/mcp-clients/${encodeURIComponent(id)}`
const connectionUrl = (id: string) => `${API_BASE}/api/me/mcp-connections/${encodeURIComponent(id)}`

export const mcpClientsApi = {
  getExternalStatus: () =>
    fetch(`${API_BASE}/api/mcp-clients/status`, { headers: getAuthHeaders() }).then((r) =>
      handleResponse<McpExternalStatus>(r),
    ),

  setExternalEnabled: (enabled: boolean) =>
    fetch(`${API_BASE}/api/mcp-clients/status`, {
      method: 'PUT',
      headers: JSON_HEADERS(),
      body: JSON.stringify({ enabled }),
    }).then((r) => handleResponse<McpExternalStatus>(r)),

  listClients: () =>
    fetch(`${API_BASE}/api/mcp-clients`, { headers: getAuthHeaders() }).then((r) =>
      handleResponse<McpExternalClient[]>(r),
    ),

  createClient: (payload: McpClientCreatePayload) =>
    fetch(`${API_BASE}/api/mcp-clients`, {
      method: 'POST',
      headers: JSON_HEADERS(),
      body: JSON.stringify(payload),
    }).then((r) => handleResponse<McpExternalClient>(r)),

  updateClient: (id: string, payload: McpClientUpdatePayload) =>
    fetch(clientUrl(id), {
      method: 'PATCH',
      headers: JSON_HEADERS(),
      body: JSON.stringify(payload),
    }).then((r) => handleResponse<McpExternalClient>(r)),

  deleteClient: (id: string) =>
    fetch(clientUrl(id), { method: 'DELETE', headers: getAuthHeaders() }).then((r) => handleResponse<void>(r)),

  listConnections: () =>
    fetch(`${API_BASE}/api/me/mcp-connections`, { headers: getAuthHeaders() }).then((r) =>
      handleResponse<McpConnection[]>(r),
    ),

  revokeConnection: (clientId: string) =>
    fetch(connectionUrl(clientId), { method: 'DELETE', headers: getAuthHeaders() }).then((r) =>
      handleResponse<void>(r),
    ),

  restoreConnection: (clientId: string) =>
    fetch(`${connectionUrl(clientId)}/restore`, { method: 'POST', headers: getAuthHeaders() }).then((r) =>
      handleResponse<void>(r),
    ),
}
