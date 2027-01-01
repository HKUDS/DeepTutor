import { useEffect, useState } from 'react'
import { feedbackGitHub, type GitHubConnection } from '@/lib/feedback-api'
import { isApiError } from '@/shared/api/errors'

/** The GitHub connection feedback is sent with, checked while an approval is awaited. */
export function useGitHubConnection() {
  const [connection, setConnection] = useState<GitHubConnection | null>(null)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState('')

  const run = async (action: () => Promise<void>) => {
    setBusy(true)
    setProblem('')
    try {
      await action()
    } catch (error) {
      const code = (isApiError(error) && error.code) || 'failed'
      setProblem(code)
      if (code === 'github_reconnect') setConnection(await feedbackGitHub.read().catch(() => null))
    } finally {
      setBusy(false)
    }
  }
  const connect = () => run(async () => setConnection(await feedbackGitHub.connect()))
  const disconnect = () => run(async () => setConnection(await feedbackGitHub.disconnect()))

  useEffect(() => {
    if (connection?.state !== 'waiting') return
    let stopped = false
    const timer = setTimeout(
      async () => {
        // A dropped check changes nothing; the next one asks again.
        const next = await feedbackGitHub.poll().catch(() => ({ ...connection }))
        if (stopped) return
        setConnection(next)
        setProblem(next.problem ?? '')
      },
      (connection.interval + 1) * 1000
    )
    return () => {
      stopped = true
      clearTimeout(timer)
    }
  }, [connection])

  return { connection, setConnection, busy, problem, setProblem, run, connect, disconnect }
}
