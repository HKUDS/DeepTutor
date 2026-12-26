'use client'

import { useSyncExternalStore } from 'react'
import { RECOVERY_PRINCIPAL_CHANGED, recoveryPrincipal } from '@/lib/recovery-principal'

function subscribe(notify: () => void) {
  window.addEventListener(RECOVERY_PRINCIPAL_CHANGED, notify)
  return () => window.removeEventListener(RECOVERY_PRINCIPAL_CHANGED, notify)
}

/** Subscribe to the server-confirmed account, including changes in other tabs. */
export function useWorkspaceAccount() {
  return useSyncExternalStore(subscribe, recoveryPrincipal, () => null)
}
