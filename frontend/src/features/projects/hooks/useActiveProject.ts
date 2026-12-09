import { useCallback, useEffect, useState } from 'react'
import { projectsApi, type Project } from '../api/projectsApi'

const STORAGE_KEY = 'funcassist.activeProjectId'

const readStored = (): string => {
  try {
    return window.localStorage.getItem(STORAGE_KEY) || ''
  } catch {
    return ''
  }
}

/**
 * The user's projects and the one the chat works in ('' = all of them). The choice is remembered
 * in this browser; a stored project the user no longer belongs to is dropped.
 */
export function useActiveProject() {
  const [projects, setProjects] = useState<Project[]>([])
  const [activeProjectId, setActive] = useState<string>(readStored)

  useEffect(() => {
    let cancelled = false
    projectsApi
      .listProjects()
      .then((data) => {
        if (cancelled) return
        const open = (data.projects || []).filter((p) => !p.archived)
        setProjects(open)
        setActive((current) => (current && !open.some((p) => p.id === current) ? '' : current))
      })
      .catch(() => {
        if (!cancelled) setProjects([])
      })
    return () => {
      cancelled = true
    }
  }, [])

  const setActiveProjectId = useCallback((id: string) => {
    setActive(id)
    try {
      if (id) window.localStorage.setItem(STORAGE_KEY, id)
      else window.localStorage.removeItem(STORAGE_KEY)
    } catch {
      // Storage may be unavailable (private mode); the choice then lasts for this session only.
    }
  }, [])

  return { projects, activeProjectId, setActiveProjectId }
}
