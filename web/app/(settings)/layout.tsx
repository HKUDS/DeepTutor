import { SettingsCapabilityBoundary } from './SettingsCapabilityBoundary'

/** Settings owns its navigation, independently of the conversation sidebar. */
export default function SettingsRouteLayout({ children }: { children: React.ReactNode }) {
  return <SettingsCapabilityBoundary>{children}</SettingsCapabilityBoundary>
}
