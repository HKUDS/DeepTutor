import type { ComponentPropsWithoutRef } from 'react'
import { ChevronDown } from 'lucide-react'

export function WritingSelect(props: ComponentPropsWithoutRef<'select'>) {
  return (
    <span className="relative block min-w-0">
      <select
        {...props}
        className="peer block min-h-11 w-full min-w-0 appearance-none truncate rounded-lg border border-input bg-background py-2.5 ps-3 pe-10 text-sm text-foreground shadow-sm transition-colors enabled:cursor-pointer enabled:hover:border-primary/50 focus-visible:border-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/30 disabled:opacity-60"
      />
      <ChevronDown
        size={16}
        aria-hidden
        className="pointer-events-none absolute end-3 top-1/2 -translate-y-1/2 text-muted-foreground peer-focus-visible:text-primary peer-disabled:opacity-60"
      />
    </span>
  )
}
