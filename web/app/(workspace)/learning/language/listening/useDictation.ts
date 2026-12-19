import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { SchemaCaptionCue, SchemaDictationAttempt, SchemaDictationProgress } from '@/contracts/generated/api'
import { requestJson, requestVoid } from '@/shared/api/client'
import { captionEndTime, nearestCaptionIndex, stepPlaybackRate } from './caption-timing'
import type { ListeningPlayback } from './ListeningPlaybackControls'
import type { ListeningSessionState } from './useListeningSession'

export const blank: SchemaDictationAttempt = { draft: '', attempts: 0, replays: 0, revealed: false }

// Use the ordered originals so timing adjustments and translation never reset practice.
function trackKey(answers: string[]) {
  let hash = 2166136261
  for (const text of answers) {
    for (let i = 0; i < text.length; i++) hash = Math.imul(hash ^ text.charCodeAt(i), 16777619)
    hash = Math.imul(hash, 16777619)
  }
  return answers.length + '-' + (hash >>> 0)
}

export function useDictation(session: ListeningSessionState | null, cues: readonly SchemaCaptionCue[],
  source: (index: number) => string, playback: ListeningPlayback | null) {
  const answers = useMemo(() => cues.map((_, i) => source(i)), [cues, source])
  const track = useMemo(() => trackKey(answers), [answers])
  const id = session?.id
  const [local, setLocal] = useState<{ id: string; progress: SchemaDictationProgress }>()
  const [remote, setRemote] = useState<{ id: string; progress: SchemaDictationProgress | null }>()
  const loadAbort = useRef<AbortController | null>(null)

  useEffect(() => () => {
    loadAbort.current?.abort()
    loadAbort.current = null
  }, [id])

  const saved = local && local.id === id
    ? local.progress
    : remote && remote.id === id
      ? (remote.progress ?? undefined)
      : undefined
  const progress = saved?.track === track ? saved : undefined
  const [selected, setSelected] = useState<string>()
  const active = Boolean(id && selected === id && progress && playback && cues.length)
  const current = progress?.current ?? 0
  const controller = playback?.controller
  const [failed, setFailed] = useState(false)
  const [autoLoop, setAutoLoop] = useState(false)
  const pending = useRef<(() => void) | null>(null)
  const debounce = useRef<number | undefined>(undefined)
  const loopDelay = useRef<number | undefined>(undefined)
  const queue = useRef(Promise.resolve())
  const settling = useRef(0)

  const flush = useCallback(() => pending.current?.(), [])
  useEffect(() => {
    window.addEventListener('pagehide', flush)
    return () => {
      window.removeEventListener('pagehide', flush)
      flush()
    }
  }, [flush, id, track])

  const save = useCallback((next: SchemaDictationProgress, immediate = false) => {
    if (!id) return
    setLocal({ id, progress: next })
    const commit = () => {
      if (pending.current !== commit) return
      pending.current = null
      queue.current = queue.current.then(async () => {
        try {
          const body = JSON.stringify(next)
          await requestVoid('/api/listening/sessions/' + encodeURIComponent(id) + '/dictation', {
            method: 'PUT', headers: { 'Content-Type': 'application/json' }, body,
            keepalive: new Blob([body]).size < 60000,
          })
          setFailed(false)
        } catch {
          setFailed(true)
        }
      })
    }
    window.clearTimeout(debounce.current)
    pending.current = commit
    if (immediate) commit()
    else debounce.current = window.setTimeout(commit, 450)
  }, [id])

  const select = useCallback((index: number, base?: SchemaDictationProgress) => {
    if (!controller || !cues[index]) return
    window.clearTimeout(loopDelay.current)
    const activeProgress = base ?? progress
    const rows = activeProgress?.rows ?? {}
    const row = rows[index] ?? blank
    const replay = selected === id && current === index
    save({ track, current: index, rows: replay ? { ...rows, [index]: { ...row, replays: row.replays + 1 } } : rows })
    setSelected(id)
    const start = cues[index].start_seconds
    controller.seek(start)
    settling.current = Math.abs(controller.currentTime() - start) < 0.01 ? 0 : performance.now() + 700
    controller.play()
  }, [controller, cues, current, id, progress, save, selected, track])

  const togglePlay = useCallback(() => {
    if (!controller || !cues[current]) return
    window.clearTimeout(loopDelay.current)
    if (playback?.playing) {
      controller.pause()
      return
    }
    const start = cues[current].start_seconds
    const end = Math.min(captionEndTime(cues, current) ?? Infinity, playback?.duration || Infinity)
    const time = controller.currentTime()
    if (time < start || (end > start && time >= end - 0.05)) {
      controller.seek(start)
      settling.current = Math.abs(time - start) < 0.01 ? 0 : performance.now() + 700
    }
    controller.play()
  }, [controller, cues, current, playback?.duration, playback?.playing])

  const stepRate = useCallback((direction: -1 | 1) => {
    if (!playback) return
    const nextRate = stepPlaybackRate(playback.rates, playback.rate, direction)
    if (nextRate !== undefined) playback.controller.setPlaybackRate(nextRate)
  }, [playback])

  const update = useCallback((index: number, row: SchemaDictationAttempt, immediate = false) => {
    save({ track, current: index, rows: { ...progress?.rows, [index]: row } }, immediate)
  }, [progress, save, track])

  const playing = playback?.playing
  const duration = playback?.duration

  // Cancel any scheduled loop replay only when leaving dictation, switching sentence, or turning autoLoop off.
  useEffect(() => {
    if (!active || !autoLoop) window.clearTimeout(loopDelay.current)
    return () => window.clearTimeout(loopDelay.current)
  }, [active, autoLoop, current])

  useEffect(() => {
    if (!active || !controller || !playing) return
    const start = cues[current].start_seconds
    const end = Math.min(captionEndTime(cues, current) ?? Infinity, duration || Infinity)
    // The YouTube iframe can report the old time for several frames after a seek.
    if (controller.currentTime() >= end && !settling.current && end > start) {
      // Resuming via the player's play button after an automatic pause.
      controller.seek(start)
      settling.current = performance.now() + 700
    }
    const stopOrLoop = () => {
      controller.pause()
      if (autoLoop) {
        window.clearTimeout(loopDelay.current)
        loopDelay.current = window.setTimeout(() => {
          controller.seek(start)
          settling.current = performance.now() + 700
          controller.play()
        }, 650)
      }
    }
    let frame: number
    const check = () => {
      const time = controller.currentTime()
      if (time >= start && time < end) settling.current = 0
      if (time >= end && performance.now() >= settling.current) {
        stopOrLoop()
        return
      }
      frame = requestAnimationFrame(check)
    }
    frame = requestAnimationFrame(check)
    const timer = window.setInterval(() => {
      if (document.hidden && controller.currentTime() >= end && performance.now() >= settling.current) stopOrLoop()
    }, 100)
    return () => {
      cancelAnimationFrame(frame)
      window.clearInterval(timer)
    }
  }, [active, autoLoop, controller, cues, current, duration, playing])

  const toggleAutoLoop = useCallback(() => {
    const next = !autoLoop
    setAutoLoop(next)
    if (!next) {
      window.clearTimeout(loopDelay.current)
    } else if (controller && cues[current] && !playing) {
      const start = cues[current].start_seconds
      controller.seek(start)
      settling.current = performance.now() + 700
      controller.play()
    }
  }, [autoLoop, controller, cues, current, playing])

  function enter() {
    if (!id || !controller || !cues.length) return
    const openWith = (loaded?: SchemaDictationProgress) => {
      const matched = loaded?.track === track ? loaded : undefined
      const time = controller.currentTime() ?? 0
      const target = time === 0 && matched && cues[matched.current]
        ? matched.current
        : Math.max(0, nearestCaptionIndex(cues, time))
      select(target, matched)
    }
    if (local?.id === id || remote?.id === id) {
      openWith(saved)
      return
    }
    loadAbort.current?.abort()
    const abort = new AbortController()
    loadAbort.current = abort
    void requestJson<SchemaDictationProgress | null>(
      '/api/listening/sessions/' + encodeURIComponent(id) + '/dictation',
      { signal: abort.signal, cache: 'no-store' },
    ).then(
      loaded => {
        if (abort.signal.aborted) return
        setRemote({ id, progress: loaded ?? null })
        openWith(loaded ?? undefined)
      },
      () => {
        if (abort.signal.aborted) return
        setRemote({ id, progress: null })
        openWith(undefined)
      },
    )
  }

  function exit() {
    loadAbort.current?.abort()
    loadAbort.current = null
    window.clearTimeout(loopDelay.current)
    flush()
    controller?.pause()
    setSelected(undefined)
  }

  return {
    active,
    answers,
    current,
    progress,
    playing: Boolean(playing),
    autoLoop,
    toggleAutoLoop,
    togglePlay,
    stepRate,
    select,
    enter,
    exit,
    update,
    failed,
    retry: () => progress && save(progress, true),
    seek: (time: number) => select(Math.max(0, nearestCaptionIndex(cues, time))),
  }
}
