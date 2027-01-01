'use client'

import { useEffect, useState, useCallback } from 'react'
import { apiFetch, apiUrl } from '@/lib/api'

export interface ModuleStatus {
  id: string
  installed: boolean
  enabled: boolean
  ready: boolean | null
  navigation: string[]
  issues: string[]
}

export function moduleRouteAvailable(path: string, modules: ModuleStatus[]): boolean {
  const owners = modules.filter(module => module.navigation.some(
    prefix => path === prefix || path.startsWith(`${prefix}/`)
  ))
  return owners.length === 0 || owners.every(module => module.installed && module.enabled)
}

// One deployment inventory request serves the sidebar, route gate and runtimes.
// A focus/retry refresh observes a server restarted with a different selection.
let pending: Promise<ModuleStatus[]> | null = null
const RELOAD_EVENT = 'deeptutor:modules-reload'
function readModules() {
  if (!pending) {
    pending = apiFetch(apiUrl('/api/modules'))
      .then(async response => {
        if (!response.ok) throw new Error('Module inventory unavailable')
        const result = await response.json() as { modules: ModuleStatus[] }
        return result.modules
      })
  }
  return pending
}

export function useModules() {
  const [modules, setModules] = useState<ModuleStatus[] | null>(null)
  const [error, setError] = useState(false)
  const [revision, setRevision] = useState(0)
  // A retry in one place updates every reader, so the navigation agrees with the page.
  const reload = useCallback(() => {
    pending = null
    window.dispatchEvent(new Event(RELOAD_EVENT))
  }, [])
  useEffect(() => {
    let active = true
    void readModules()
      .then(result => { if (active) setModules(result) })
      .catch(() => { if (active) setError(true) })
    const refresh = () => {
      setError(false)
      setRevision(value => value + 1)
    }
    const refocus = () => {
      pending = null
      refresh()
    }
    window.addEventListener('focus', refocus)
    window.addEventListener(RELOAD_EVENT, refresh)
    return () => {
      active = false
      window.removeEventListener('focus', refocus)
      window.removeEventListener(RELOAD_EVENT, refresh)
    }
  }, [revision])
  return { modules, error, reload, available: (path: string) => modules !== null && moduleRouteAvailable(path, modules) }
}
