'use client'

import { useState } from 'react'
import { createPortal } from 'react-dom'
import { useTranslation } from 'react-i18next'
import { AgentSteps, type CreationKind } from '@/components/eduhub/AgentSteps'
import { ShareSkillDialog } from '@/components/eduhub/ShareSkillDialog'
import { Button } from '@/shared/ui/Button'
import { Dialog } from '@/shared/ui/Dialog'

/** Brings a saved creation to EduHub: a skill is shared from here, a page by a coding agent. */
export function EduHubContribute({ kind, name }: { kind: CreationKind; name: string }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const close = () => setOpen(false)

  return (
    <>
      <Button size="sm" variant="secondary" onClick={() => setOpen(true)}>
        {t(kind === 'skill' ? 'eduhub.share.title' : 'eduhub.contribute')}
      </Button>
      {open &&
        (kind === 'skill' ? (
          <ShareSkillDialog name={name} close={close} />
        ) : (
          createPortal(
            <Dialog
              open
              size="md"
              title={t('eduhub.contribute')}
              description={t('eduhub.hint')}
              onClose={close}
              closeLabel={t('Close')}
            >
              <AgentSteps kind={kind} name={name} />
            </Dialog>,
            document.body
          )
        ))}
    </>
  )
}
