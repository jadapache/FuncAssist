import { afterEach, describe, expect, it, vi } from 'vitest'
import { knowledgeApi } from '../../knowledge/api/knowledgeApi'
import { projectsApi } from '../api/projectsApi'

const ok = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } })

afterEach(() => vi.restoreAllMocks())

describe('project-scoped API calls', () => {
  it('uploads to a project, or to general knowledge when no project is chosen', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(async () => ok({ document: {} }))
    await knowledgeApi.uploadDocument(new File(['x'], 'a.txt'), 'prd', 'p-1')
    await knowledgeApi.uploadDocument(new File(['x'], 'b.txt'), 'prd')
    const forms = fetchMock.mock.calls.map(([, init]) => (init as RequestInit).body as FormData)
    expect(forms.map((f) => f.get('project_id'))).toEqual(['p-1', ''])
  })

  it('lists documents of one project when asked', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(async () => ok({ documents: [] }))
    await knowledgeApi.listDocuments('p 1')
    await knowledgeApi.listDocuments()
    const urls = fetchMock.mock.calls.map(([url]) => String(url))
    expect(urls[0]).toMatch(/\/api\/knowledge\/documents\?project_id=p%201$/)
    expect(urls[1]).toMatch(/\/api\/knowledge\/documents$/)
  })

  it('sends the member role and encodes ids', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(async () => ok({ member: {} }))
    await projectsApi.setMember('p/1', 'u 1', 'viewer')
    const [url, init] = fetchMock.mock.calls[0]
    expect(String(url)).toMatch(/\/api\/projects\/p%2F1\/members\/u%201$/)
    expect((init as RequestInit).method).toBe('PUT')
    expect(JSON.parse(String((init as RequestInit).body))).toEqual({ role: 'viewer' })
  })
})
