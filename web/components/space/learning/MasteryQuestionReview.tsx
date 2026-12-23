'use client'

import { lazy, Suspense, useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { useTranslation } from 'react-i18next'
import { ListChecks } from 'lucide-react'
import Modal from '@/components/common/Modal'
import { getMasteryPracticeQueue, type PracticeRef } from '@/lib/practice-api'

const PracticeSession = lazy(() =>
  import('@/components/learning/practice/PracticeSession').then(module => ({
    default: module.PracticeSession,
  }))
)

export function MasteryQuestionReview({ pathId }: { pathId: string }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const [questions, setQuestions] = useState<PracticeRef[] | null>(null)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    let active = true
    // Probe for one card. Fetch a fresh batch only on opt-in, since Practice
    // may have rescheduled cards while the learner was studying.
    void getMasteryPracticeQueue(pathId, open ? 20 : 1)
      .then(cards => {
        if (!active) return
        setQuestions(
          cards
            .filter(({ entry }) => entry.mastery_path_id === pathId)
            .map(({ entry, content_workspace_id }) => ({ id: entry.id, content_workspace_id }))
        )
      })
      .catch(() => {
        if (active) setFailed(true)
      })
    return () => {
      active = false
    }
  }, [open, pathId])

  function toggle(next: boolean) {
    setQuestions(null)
    setFailed(false)
    setOpen(next)
  }

  if (!open && !questions?.length) return null
  const label = t('Review due questions from this path')
  const loading = <p role="status">{t('Loading…')}</p>
  return (
    <>
      <button
        type="button"
        className="inline-flex items-center gap-1.5 rounded-lg bg-primary/10 px-3 py-2 text-xs font-medium text-primary hover:bg-primary/15"
        onClick={() => toggle(true)}
      >
        <ListChecks size={15} aria-hidden="true" />
        {label}
      </button>
      {open &&
        createPortal(
          <Modal isOpen onClose={() => toggle(false)} title={label} width="xl">
            <div className="p-5">
              {failed ? (
                <p role="alert">{t('Could not load practice questions.')}</p>
              ) : !questions ? (
                loading
              ) : questions.length ? (
                <Suspense fallback={loading}>
                  <PracticeSession
                    questions={questions}
                    onClose={() => toggle(false)}
                    backLabel={t('Back')}
                  />
                </Suspense>
              ) : (
                <p role="status">{t('All caught up')}</p>
              )}
            </div>
          </Modal>,
          document.body
        )}
    </>
  )
}
