import { SkipBack, SkipForward } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/shared/ui/Button'
import { Tooltip } from '@/shared/ui/Tooltip'

export type CaptionNavigationDirection = 'previous' | 'next'

export type CaptionNavigationConfig = {
  canPrevious: boolean
  canNext: boolean
  onJump: (direction: CaptionNavigationDirection) => void
}

export function CaptionNavigation({ navigation, children }: {
  navigation?: CaptionNavigationConfig
  children: ReactNode
}) {
  const { t } = useTranslation()
  const previousLabel = t('languageLearning.listening.previousCaption')
  const nextLabel = t('languageLearning.listening.nextCaption')

  return (
    <>
      {navigation && (
        <Tooltip label={previousLabel}>
          <Button
            variant="ghost"
            size="sm"
            className="w-9 px-0"
            aria-label={previousLabel}
            disabled={!navigation.canPrevious}
            onClick={() => navigation.onJump('previous')}
          >
            <SkipBack size={17} aria-hidden />
          </Button>
        </Tooltip>
      )}
      {children}
      {navigation && (
        <Tooltip label={nextLabel}>
          <Button
            variant="ghost"
            size="sm"
            className="w-9 px-0"
            aria-label={nextLabel}
            disabled={!navigation.canNext}
            onClick={() => navigation.onJump('next')}
          >
            <SkipForward size={17} aria-hidden />
          </Button>
        </Tooltip>
      )}
    </>
  )
}
