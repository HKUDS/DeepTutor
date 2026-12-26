'use client'

import { useEffect, useMemo, useState, useSyncExternalStore } from 'react'
import { apiFetch, apiUrl } from '@/lib/api'
import { fetchAuthStatus, type AuthStatus } from '@/lib/auth'
import { parseAvatarMarker } from '@/lib/avatar'
import { browserStorage } from '@/shared/storage'

export interface LocalProfile {
  name: string
  bio: string
  /** An uploaded picture as a data URL, a picked `icon:<name>:<color>`, or empty for the initial. */
  image: string
}

const LOCAL_PROFILE = 'deeptutor.local-profile.v1'
const PROFILE_CHANGED = 'deeptutor:local-profile'
const empty: LocalProfile = { name: '', bio: '', image: '' }

function decode(raw: string | null): LocalProfile {
  if (!raw) return empty
  try {
    const data = JSON.parse(raw)
    return {
      name: typeof data.name === 'string' ? data.name.trim().slice(0, 32) : '',
      bio: typeof data.bio === 'string' ? data.bio.trim().slice(0, 160) : '',
      image:
        typeof data.image === 'string' &&
        (/^data:image\/(webp|png);base64,/.test(data.image) ||
          parseAvatarMarker(data.image).kind === 'icon')
          ? data.image
          : '',
    }
  } catch {
    return empty
  }
}

const PROFILE_URL = '/api/settings/user-profile'

async function putProfile({ name, bio }: LocalProfile): Promise<boolean> {
  try {
    const response = await apiFetch(apiUrl(PROFILE_URL), {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, bio }),
    })
    return response.ok
  } catch {
    return false
  }
}

/** The server gets the name and bio, which the tutor reads; the picture stays here. */
export async function saveProfile(profile: LocalProfile): Promise<boolean> {
  return (await putProfile(profile)) && saveLocalProfile(profile)
}

/**
 * Bring this browser and the server to the same name and bio. The server's
 * copy wins; one saved here before the server kept any is handed over.
 */
export async function syncProfile(): Promise<void> {
  try {
    const response = await apiFetch(apiUrl(PROFILE_URL))
    if (!response.ok) return
    const { profile: saved } = (await response.json()) as {
      profile: Pick<LocalProfile, 'name' | 'bio'> | null
    }
    const local = decode(readLocal())
    if (!saved) {
      if (local.name || local.bio) await putProfile(local)
    } else if (saved.name !== local.name || saved.bio !== local.bio) {
      saveLocalProfile({ ...local, name: saved.name, bio: saved.bio })
    }
  } catch {
    // The local copy still works; the next page load tries again.
  }
}

export function saveLocalProfile(profile: LocalProfile) {
  if (!browserStorage.writeRaw('local', LOCAL_PROFILE, JSON.stringify(profile))) return false
  window.dispatchEvent(new Event(PROFILE_CHANGED))
  return true
}

function subscribe(update: () => void) {
  const onStorage = (event: StorageEvent) => {
    if (!event.key || event.key === LOCAL_PROFILE) update()
  }
  window.addEventListener(PROFILE_CHANGED, update)
  window.addEventListener('storage', onStorage)
  return () => {
    window.removeEventListener(PROFILE_CHANGED, update)
    window.removeEventListener('storage', onStorage)
  }
}

const readLocal = () => browserStorage.readRaw('local', LOCAL_PROFILE)
const noProfile = () => null

/** Only an explicitly unauthenticated installation uses this browser's profile. */
export function useFocusProfile() {
  const [auth, setAuth] = useState<AuthStatus | null>(null)
  useEffect(() => {
    let alive = true
    const refresh = () =>
      void fetchAuthStatus().then(status => {
        if (alive) setAuth(status)
      })
    const onStorage = (event: StorageEvent) => {
      if (event.key === 'deeptutor.authBoundary') {
        setAuth(null)
        refresh()
      }
    }
    refresh()
    window.addEventListener('deeptutor:avatar-changed', refresh)
    window.addEventListener('storage', onStorage)
    return () => {
      alive = false
      window.removeEventListener('deeptutor:avatar-changed', refresh)
      window.removeEventListener('storage', onStorage)
    }
  }, [])
  const local = auth?.enabled === false
  const raw = useSyncExternalStore(subscribe, local ? readLocal : noProfile, noProfile)
  const profile = useMemo(() => decode(raw), [raw])
  const account = auth?.enabled && auth.authenticated ? auth : null
  return { local, profile, account, name: local ? profile.name : (account?.username ?? '') }
}
