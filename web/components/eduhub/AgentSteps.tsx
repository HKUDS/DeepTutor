'use client'

import { useState } from 'react'
import { ArrowUpRight, Copy, Download } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { externalLink } from '@/components/feedback/GitHubApproval'
import { copyText } from '@/lib/clipboard'
import { downloadText } from '@/lib/download-text'
import { readHtmlPage } from '@/lib/html-pages-api'
import { getSkill } from '@/lib/skills-api'
import { Button } from '@/shared/ui/Button'
import { InlineAlert } from '@/shared/ui/InlineAlert'

export type CreationKind = 'skill' | 'html'

const GUIDE = 'https://github.com/HKUDS/DeepTutor/tree/dev/eduhub'
const RULES: Record<CreationKind, string> = {
  skill: `${GUIDE}#how-to-submit-a-skill`,
  html: `${GUIDE}#how-to-submit-an-interactive-html-lesson`,
}

/** Contribute through the reader's own coding agent, as deeptutor.info/contribute explains. */
export function AgentSteps({ kind, name }: { kind: CreationKind; name: string }) {
  const { t } = useTranslation()
  const [notice, setNotice] = useState<'copied' | 'failed' | ''>('')
  const file = kind === 'skill' ? 'SKILL.md' : `${name}.html`
  const prompt = t(`eduhub.prompt.${kind}`, { name, file })

  const download = async () => {
    setNotice('')
    try {
      if (kind === 'skill') downloadText(file, (await getSkill(name)).content, 'text/markdown')
      else downloadText(file, await readHtmlPage(name), 'text/html')
    } catch {
      setNotice('failed')
    }
  }
  const copy = () =>
    copyText(prompt).then(
      () => setNotice('copied'),
      () => setNotice('failed')
    )

  return (
    <div className="space-y-4 text-sm leading-6">
      <ol className="list-decimal space-y-4 pl-5">
        <li>
          {t(`eduhub.stepFile.${kind}`)}
          <Button
            size="sm"
            variant="secondary"
            className="mt-2 flex"
            icon={<Download aria-hidden className="h-3.5 w-3.5" />}
            onClick={() => void download()}
          >
            {file}
          </Button>
        </li>
        <li>
          {t('eduhub.stepPrompt')}
          <p className="mt-2 max-h-40 select-text overflow-y-auto whitespace-pre-wrap break-words rounded-lg border border-border bg-muted px-3 py-2 text-xs leading-5">
            {prompt}
          </p>
          <Button
            size="sm"
            className="mt-2 flex"
            icon={<Copy aria-hidden className="h-3.5 w-3.5" />}
            onClick={() => void copy()}
          >
            {t(notice === 'copied' ? 'eduhub.copied' : 'eduhub.copyPrompt')}
          </Button>
        </li>
        <li>{t('eduhub.stepReview')}</li>
      </ol>
      {notice === 'failed' && <InlineAlert tone="danger">{t('eduhub.failed')}</InlineAlert>}
      <p className="text-xs leading-5 text-muted-foreground">
        {t('eduhub.byHand')}{' '}
        <a href={RULES[kind]} target="_blank" rel="noopener noreferrer" className={externalLink}>
          {t('eduhub.rules')}
          <ArrowUpRight aria-hidden className="h-3.5 w-3.5" />
        </a>
      </p>
    </div>
  )
}
