'use client'

import type { ReactNode } from 'react'
import { CapabilityAccessProvider } from '@/components/access/CapabilityAccessContext'
import CapabilityGate from '@/components/access/CapabilityGate'

/**
 * Client boundary unique to the `(settings)` route group so Next.js's RSC
 * client-reference manifest does not associate `(settings)/layout` with the
 * `(shell)/layout` chunk graph.
 */
export function SettingsCapabilityBoundary({ children }: { children: ReactNode }) {
  return (
    <CapabilityAccessProvider>
      <CapabilityGate>{children}</CapabilityGate>
    </CapabilityAccessProvider>
  )
}
