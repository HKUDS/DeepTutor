'use client'

import React, { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { chordChartToMusicXml, parseChordChart } from '@/lib/music/chord-chart'
import { subscribeToThemeChanges } from '@/lib/theme'

interface MusicNotationProps {
  /** MusicXML, or a text chord chart when `format` is "chords". */
  source: string
  format: 'musicxml' | 'chords'
  className?: string
}

type Osmd = import('opensheetmusicdisplay').OpenSheetMusicDisplay

function cssVar(name: string, fallback: string): string {
  if (typeof window === 'undefined') return fallback
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim()
  return value || fallback
}

function release(osmd: Osmd | null, container: HTMLElement | null) {
  if (osmd) {
    try {
      // OSMD 3 has destroy(); 2.x only has clear().
      const disposable = osmd as Osmd & { destroy?: () => void }
      if (typeof disposable.destroy === 'function') disposable.destroy()
      else osmd.clear()
    } catch {
      // The instance never finished loading; nothing to release.
    }
  }
  if (container) container.replaceChildren()
}

const MusicNotation: React.FC<MusicNotationProps> = ({ source, format, className = '' }) => {
  const { t } = useTranslation()
  const containerRef = useRef<HTMLDivElement>(null)
  // The error remembers which drawing it belongs to, so a corrected source or
  // a theme change shows the score again without resetting state in an effect.
  const [failure, setFailure] = useState<{ of: object; message: string } | null>(null)
  const fallbackMessage = useRef('')
  fallbackMessage.current = t('Failed to render diagram')
  const [themeToken, setThemeToken] = useState(0)

  useEffect(() => subscribeToThemeChanges(() => setThemeToken(value => value + 1)), [])

  const prepared = useMemo(() => {
    if (format === 'musicxml') {
      return { xml: source.trim(), problems: [], title: '' }
    }
    const chart = parseChordChart(source)
    return {
      xml: chart.bars.length > 0 ? chordChartToMusicXml(chart) : '',
      problems: chart.errors,
      title: chart.title,
    }
    // themeToken is listed so a theme change redraws with the new ink colour.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [format, source, themeToken])

  useEffect(() => {
    const container = containerRef.current
    if (!container || !prepared.xml || prepared.problems.length > 0) return
    let cancelled = false
    let osmd: Osmd | null = null

    const draw = async () => {
      try {
        const { OpenSheetMusicDisplay, ChordSymbolEnum } = await import('opensheetmusicdisplay')
        if (cancelled) return
        const ink = cssVar('--foreground', '#1f1d1b')
        osmd = new OpenSheetMusicDisplay(container, {
          backend: 'svg',
          autoResize: true,
          drawTitle: false,
          newSystemFromXML: true,
          drawSubtitle: false,
          drawComposer: false,
          drawPartNames: false,
          drawMeasureNumbers: false,
          defaultColorMusic: ink,
          defaultColorLabel: ink,
          defaultColorTitle: ink,
        })
        if (format === 'chords') {
          // Spell chords the way jazz charts do: D-, C∆, Bø.
          const labels: [number, string][] = [
            [ChordSymbolEnum.minor, '-'],
            [ChordSymbolEnum.majorminor, '-∆'],
            [ChordSymbolEnum.minorseventh, '-7'],
            [ChordSymbolEnum.minorsixth, '-6'],
            [ChordSymbolEnum.minorninth, '-9'],
            [ChordSymbolEnum.minor11th, '-11'],
            [ChordSymbolEnum.majorseventh, '∆'],
            [ChordSymbolEnum.majorninth, '∆9'],
            [ChordSymbolEnum.halfdiminished, 'ø'],
            [ChordSymbolEnum.diminished, '°'],
            [ChordSymbolEnum.diminishedseventh, '°7'],
          ]
          for (const [kind, label] of labels) {
            osmd.EngravingRules.setChordSymbolLabelText(kind, label)
          }
        }
        await osmd.load(prepared.xml)
        if (cancelled) return
        osmd.render()
      } catch (err) {
        if (cancelled || (err instanceof Error && err.name === 'AbortError')) {
          return
        }
        setFailure({
          of: prepared,
          message: err instanceof Error ? err.message : fallbackMessage.current,
        })
      }
    }

    void draw()
    return () => {
      cancelled = true
      release(osmd, container)
    }
  }, [prepared, format])

  const message =
    prepared.problems.length > 0
      ? prepared.problems.join('\n')
      : failure?.of === prepared
        ? failure.message
        : null

  return (
    <>
      {message ? (
        <div className={`my-4 p-4 bg-red-50 border border-red-200 rounded-lg ${className}`}>
          <p className="text-red-600 text-sm font-medium mb-2">{t('Diagram rendering error')}</p>
          <pre className="text-xs text-red-500 whitespace-pre-wrap">{message}</pre>
          <details className="mt-2">
            <summary className="text-xs text-[var(--muted-foreground)] cursor-pointer">
              {t('Show source')}
            </summary>
            <pre className="mt-2 p-2 bg-[var(--muted)] rounded text-xs overflow-x-auto text-[var(--foreground)]">
              {source}
            </pre>
          </details>
        </div>
      ) : null}
      {prepared.title && !message ? (
        <p className="mt-6 -mb-3 text-sm font-medium text-[var(--foreground)]">{prepared.title}</p>
      ) : null}
      {/* Kept mounted so a corrected source can draw into it. */}
      <div
        ref={containerRef}
        data-music-notation={format}
        hidden={Boolean(message)}
        className={`my-6 w-full overflow-x-auto ${className}`}
      />
    </>
  )
}

export default MusicNotation
