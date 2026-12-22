import { ChevronUp, Loader2, RefreshCw } from 'lucide-react'
import { Fragment, useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { Tooltip } from '@/shared/ui/Tooltip'
import type { ListeningSpeechAnalysis, SpeechPhenomenonKind } from './media'

type AnnotatedToken =
  | { type: 'plain'; text: string }
  | { type: 'stress'; text: string }
  | { type: 'linking'; text: string }
  | { type: 'weak'; text: string }
  | { type: 'elision'; text: string }
  | { type: 'change'; text: string }

const TOKEN_PATTERN = /(ˈ|‿|˘|\([^()\s]{1,6}\)|~[^\s‿(])/g

function tokenizeAnnotatedText(text: string): AnnotatedToken[] {
  const tokens: AnnotatedToken[] = []
  let lastIndex = 0
  for (const match of text.matchAll(TOKEN_PATTERN)) {
    const value = match[0]
    const index = match.index ?? 0
    if (index > lastIndex) {
      tokens.push({ type: 'plain', text: text.slice(lastIndex, index) })
    }
    if (value === 'ˈ') {
      tokens.push({ type: 'stress', text: value })
    } else if (value === '‿') {
      tokens.push({ type: 'linking', text: value })
    } else if (value === '˘') {
      tokens.push({ type: 'weak', text: value })
    } else if (value.startsWith('(') && value.endsWith(')')) {
      tokens.push({ type: 'elision', text: value })
    } else {
      tokens.push({ type: 'change', text: value })
    }
    lastIndex = index + value.length
  }
  if (lastIndex < text.length) {
    tokens.push({ type: 'plain', text: text.slice(lastIndex) })
  }
  return tokens
}

const KIND_META: Record<SpeechPhenomenonKind, { symbol: string; badgeClass: string; labelKey: string }> = {
  stress: {
    symbol: 'ˈ',
    badgeClass: 'bg-primary/15 text-primary',
    labelKey: 'languageLearning.listening.speechStress',
  },
  linking: {
    symbol: '‿',
    badgeClass: 'bg-sky-500/15 text-sky-700 dark:text-sky-300',
    labelKey: 'languageLearning.listening.speechLinking',
  },
  weak_form: {
    symbol: '˘',
    badgeClass: 'bg-amber-500/15 text-amber-700 dark:text-amber-300',
    labelKey: 'languageLearning.listening.speechWeakForm',
  },
  elision_change: {
    symbol: '~',
    badgeClass: 'bg-violet-500/15 text-violet-700 dark:text-violet-300',
    labelKey: 'languageLearning.listening.speechElisionChange',
  },
}

export function AnnotatedSpeechLine({ text }: { text: string }) {
  const tokens = useMemo(() => tokenizeAnnotatedText(text), [text])
  return (
    <>
      {tokens.map((token, idx) => {
        if (token.type === 'plain') {
          return <Fragment key={idx}>{token.text}</Fragment>
        }
        if (token.type === 'stress') {
          return (
            <span key={idx} className="inline-block pr-0.5 text-[1.25em] font-extrabold leading-none text-primary">
              {token.text}
            </span>
          )
        }
        if (token.type === 'linking') {
          return (
            <span key={idx} className="inline-block px-0.5 text-[1.25em] font-bold leading-none text-sky-600 dark:text-sky-400">
              {token.text}
            </span>
          )
        }
        if (token.type === 'weak') {
          return (
            <span key={idx} className="inline-block pr-0.5 text-[1.25em] font-bold leading-none text-amber-600 dark:text-amber-400">
              {token.text}
            </span>
          )
        }
        if (token.type === 'elision') {
          return (
            <span key={idx} className="font-medium text-muted-foreground">
              {token.text}
            </span>
          )
        }
        return (
          <span key={idx} className="underline decoration-violet-500/70 decoration-dotted underline-offset-4">
            <span className="inline-block pr-0.5 text-[1.15em] font-bold leading-none text-violet-600 dark:text-violet-400">{token.text[0]}</span>
            {token.text.slice(1)}
          </span>
        )
      })}
    </>
  )
}

export function SpeechAnalysisCard({
  analysis,
  loading,
  error,
  onReanalyze,
  onCollapse,
}: {
  analysis?: ListeningSpeechAnalysis
  loading?: boolean
  error?: string
  onReanalyze: () => void
  onCollapse?: () => void
}) {
  const { t } = useTranslation()

  return (
    <div
      className="mt-2.5 rounded-xl border border-border/80 bg-muted/40 px-3.5 py-3 text-sm leading-6"
      role="region"
      aria-label={t('languageLearning.listening.speechAnalysisTitle')}
    >
      {loading && !analysis && (
        <div className="flex items-center gap-2 text-muted-foreground" role="status">
          <Loader2 size={14} aria-hidden className="shrink-0 animate-spin" />
          <span>{t('languageLearning.listening.analyzingSpeech')}</span>
        </div>
      )}

      {!loading && error && !analysis && (
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p role="alert" className="text-destructive">
            {t(error)}
          </p>
          <button
            type="button"
            onClick={onReanalyze}
            className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs font-medium text-foreground hover:bg-muted focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring"
          >
            <RefreshCw size={12} aria-hidden />
            {t('languageLearning.listening.retryAnalysis')}
          </button>
        </div>
      )}

      {analysis && (
        <div className="space-y-2.5">
          <div className="flex items-start justify-between gap-2">
            <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
              <span className="inline-flex items-center gap-1">
                <span className="inline-flex h-5 min-w-5 items-center justify-center rounded bg-primary/15 px-1 font-mono text-base font-bold leading-none text-primary">ˈ</span>
                {t('languageLearning.listening.speechStress')}
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="inline-flex h-5 min-w-5 items-center justify-center rounded bg-sky-500/15 px-1 font-mono text-base font-bold leading-none text-sky-700 dark:text-sky-300">‿</span>
                {t('languageLearning.listening.speechLinking')}
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="inline-flex h-5 min-w-5 items-center justify-center rounded bg-amber-500/15 px-1 font-mono text-base font-bold leading-none text-amber-700 dark:text-amber-300">˘</span>
                {t('languageLearning.listening.speechWeakForm')}
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="inline-flex h-5 min-w-5 items-center justify-center rounded bg-muted px-1 font-mono text-sm font-semibold leading-none text-foreground/80">( )</span>
                {t('languageLearning.listening.speechElision')}
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="inline-flex h-5 min-w-5 items-center justify-center rounded bg-violet-500/15 px-1 font-mono text-base font-bold leading-none text-violet-700 dark:text-violet-300">~</span>
                {t('languageLearning.listening.speechChange')}
              </span>
            </p>
            {onCollapse && (
              <Tooltip label={t('languageLearning.listening.hideSpeechAnalysis')}>
                <button
                  type="button"
                  aria-label={t('languageLearning.listening.hideSpeechAnalysis')}
                  onClick={onCollapse}
                  className="inline-flex size-6 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring"
                >
                  <ChevronUp size={14} aria-hidden />
                </button>
              </Tooltip>
            )}
          </div>

          {analysis.items.length > 0 ? (
            <ul className="space-y-1.5 border-t border-border/60 pt-2">
              {analysis.items.map((item, idx) => {
                const meta = KIND_META[item.kind]
                return (
                  <li key={`${item.kind}-${idx}`} className="flex items-start gap-2">
                    <span
                      title={t(meta.labelKey)}
                      aria-label={t(meta.labelKey)}
                      className={`mt-0.5 inline-flex h-6 min-w-6 shrink-0 items-center justify-center rounded-md px-1 font-mono text-base font-bold leading-none ${meta.badgeClass}`}
                    >
                      {meta.symbol}
                    </span>
                    <div className="min-w-0 flex-1">
                      <span className="font-medium text-foreground">{item.target}</span>
                      {item.pronunciation && (
                        <span className="ml-1.5 font-mono text-xs text-muted-foreground">
                          {item.pronunciation}
                        </span>
                      )}
                      <span className="mx-1.5 text-muted-foreground/70">—</span>
                      <span className="text-muted-foreground">{item.explanation}</span>
                    </div>
                  </li>
                )
              })}
            </ul>
          ) : (
            <p className="border-t border-border/60 pt-2 text-xs text-muted-foreground">
              {analysis.note || t('languageLearning.listening.speechNoNotable')}
            </p>
          )}

          {analysis.items.length > 0 && analysis.note && (
            <p className="text-xs text-muted-foreground">{analysis.note}</p>
          )}

          <div className="flex items-center justify-between gap-2 pt-0.5 text-xs text-muted-foreground">
            <span>{t('languageLearning.listening.speechReferenceHint')}</span>
            <button
              type="button"
              disabled={loading}
              onClick={onReanalyze}
              className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-xs font-medium text-muted-foreground hover:bg-muted hover:text-foreground disabled:opacity-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring"
            >
              {loading ? <Loader2 size={12} aria-hidden className="animate-spin" /> : <RefreshCw size={12} aria-hidden />}
              {t('languageLearning.listening.reanalyzeSpeech')}
            </button>
          </div>
          {error && (
            <p role="alert" className="text-xs text-destructive">
              {t(error)}
            </p>
          )}
        </div>
      )}
    </div>
  )
}
