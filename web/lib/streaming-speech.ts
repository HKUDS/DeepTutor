function waitForEvent(target: EventTarget, name: string, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const cleanup = () => {
      target.removeEventListener(name, complete)
      signal.removeEventListener('abort', cancel)
    }
    const complete = () => { cleanup(); resolve() }
    const cancel = () => { cleanup(); reject(signal.reason) }
    if (signal.aborted) return cancel()
    target.addEventListener(name, complete, { once: true })
    signal.addEventListener('abort', cancel, { once: true })
  })
}

async function appendAudio(
  buffer: SourceBuffer, bytes: Uint8Array<ArrayBuffer>, currentTime: number, signal: AbortSignal,
) {
  try {
    buffer.appendBuffer(bytes)
  } catch (error) {
    // A long reply can fill a mobile browser's buffer. Evict audio already heard.
    const before = currentTime - 1
    if (!(error instanceof DOMException) || error.name !== 'QuotaExceededError' ||
        !buffer.buffered.length || before <= buffer.buffered.start(0)) throw error
    buffer.remove(buffer.buffered.start(0), before)
    await waitForEvent(buffer, 'updateend', signal)
    buffer.appendBuffer(bytes)
  }
  await waitForEvent(buffer, 'updateend', signal)
}

/** Append provider MP3 frames to the same native element used for file playback. */
export async function playStreamingSpeech(
  audio: HTMLAudioElement, source: MediaSource, body: ReadableStream<Uint8Array>,
  controller: AbortController, onStart: () => void,
) {
  const signal = controller.signal
  const reader = body.getReader()
  const url = URL.createObjectURL(source)
  const fail = () => controller.abort(new Error('Speech audio could not be decoded'))
  const cancelRead = () => { void reader.cancel().catch(() => {}) }
  let buffer: SourceBuffer | undefined
  signal.addEventListener('abort', cancelRead)
  audio.addEventListener('error', fail)
  try {
    audio.preload = 'auto'
    audio.disableRemotePlayback = true // Required for ManagedMediaSource on iOS.
    audio.src = url
    audio.addEventListener('playing', onStart, { once: true })
    void audio.play().catch(error => controller.abort(error))
    if (source.readyState !== 'open') await waitForEvent(source, 'sourceopen', signal)
    buffer = source.addSourceBuffer('audio/mpeg')
    buffer.addEventListener('error', fail)
    const decoder = new TextDecoder()
    let pending = ''
    let complete = false
    while (true) {
      const packet = await reader.read()
      signal.throwIfAborted()
      pending += decoder.decode(packet.value, { stream: !packet.done })
      const lines = pending.split('\n')
      pending = lines.pop()!
      for (const line of lines) {
        if (!line.trim()) continue
        const event = JSON.parse(line)
        if (event.error || complete) throw new Error('Invalid speech stream')
        if (event.done === true) {
          complete = true
          continue
        }
        if (typeof event.mp3 !== 'string' || !event.mp3) throw new Error('Missing audio data')
        const bytes = Uint8Array.from(atob(event.mp3), char => char.charCodeAt(0))
        await appendAudio(buffer, bytes, audio.currentTime, signal)
      }
      if (packet.done) break
    }
    if (!complete || pending.trim() || !buffer.buffered.length) throw new Error('Incomplete speech stream')
    source.endOfStream()
    if (!audio.ended) await waitForEvent(audio, 'ended', signal)
  } finally {
    signal.removeEventListener('abort', cancelRead)
    audio.removeEventListener('error', fail)
    audio.removeEventListener('playing', onStart)
    buffer?.removeEventListener('error', fail)
    reader.releaseLock()
    audio.pause()
    audio.removeAttribute('src')
    audio.load()
    URL.revokeObjectURL(url)
  }
}
