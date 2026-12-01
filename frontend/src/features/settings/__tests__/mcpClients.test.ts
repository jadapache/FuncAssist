import { describe, expect, it } from 'vitest'
import {
  buildClientPayload,
  ceilingLabel,
  CEILING_OPTIONS,
  scopeLabel,
  splitOrigins,
  type ClientDraft,
} from '../utils/mcpClients'

const draft: ClientDraft = {
  name: ' Claude ',
  oauthClientId: ' claude-app ',
  scopes: ['knowledge:read'],
  origins: '',
  ceiling: 'public',
}

describe('splitOrigins', () => {
  it('separa por líneas o comas, recorta, quita la barra final y los duplicados', () => {
    expect(splitOrigins(' https://a.org/ \nhttps://b.org, https://a.org ,,')).toEqual(['https://a.org', 'https://b.org'])
    expect(splitOrigins('')).toEqual([])
  })
})

describe('buildClientPayload', () => {
  it('construye el cuerpo recortado, con el techo elegido', () => {
    expect(buildClientPayload({ ...draft, origins: 'https://claude.ai/', ceiling: 'internal' })).toEqual({
      ok: true,
      payload: {
        name: 'Claude',
        oauth_client_id: 'claude-app',
        allowed_scopes: ['knowledge:read'],
        allowed_origins: ['https://claude.ai'],
        classification_ceiling: 'internal',
      },
    })
  })

  it('un cliente nuevo puede quedar en el nivel más bajo y sin orígenes', () => {
    const result = buildClientPayload(draft)
    expect(result.ok && result.payload.classification_ceiling).toBe('public')
    expect(result.ok && result.payload.allowed_origins).toEqual([])
  })

  it.each([
    [{ name: '  ' }, 'nombre es obligatorio'],
    [{ name: 'x'.repeat(101) }, 'hasta 100'],
    [{ oauthClientId: '' }, 'identificador OAuth'],
    [{ oauthClientId: 'a b' }, 'identificador OAuth'],
    [{ scopes: [] }, 'al menos un alcance'],
    [{ origins: 'http://inseguro.org' }, 'Origen no válido: http://inseguro.org'],
    [{ origins: 'https://a.org/ruta' }, 'Origen no válido'],
  ])('rechaza %j', (over, message) => {
    const result = buildClientPayload({ ...draft, ...over })
    expect(result.ok).toBe(false)
    expect(!result.ok && result.error).toContain(message)
  })
})

describe('etiquetas', () => {
  it('traduce niveles y alcances conocidos y deja los demás tal cual', () => {
    expect(ceilingLabel('public')).toBe('Público')
    expect(ceilingLabel('internal')).toBe('Interno')
    expect(ceilingLabel('otro')).toBe('otro')
    expect(scopeLabel('knowledge:read')).toContain('conocimiento')
    expect(scopeLabel('x:y')).toBe('x:y')
    expect(CEILING_OPTIONS.map((o) => o.value)).toEqual(['public', 'internal'])
  })
})
