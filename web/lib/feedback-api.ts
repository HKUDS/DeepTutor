import { requestJson } from '@/shared/api/client'
import { browserStorage, defineStorageKey } from '@/shared/storage'

export const FEEDBACK_KINDS = ['bug', 'idea', 'question', 'docs'] as const
export type FeedbackKind = (typeof FEEDBACK_KINDS)[number]

export interface FeedbackDraft {
  kind: FeedbackKind
  content: string
  title?: string
  page?: string
  language?: string
}

/** Exactly what becomes public, plus the same report as a form on github.com. */
export interface FeedbackPreview {
  title: string
  body: string
  web_url: string
  web_url_filled: boolean
}

/** `available` is false where this installation has no GitHub app to sign in with. */
export interface GitHubConnection {
  available: boolean
  state: 'disconnected' | 'waiting' | 'connected'
  login: string
  user_code: string
  verification_uri: string
  interval: number
  problem: 'expired' | 'denied' | null
}

export interface FiledIssue {
  number: number
  url: string
}

const PROBLEMS = [
  'github_unreachable',
  'github_unconfirmed',
  'github_refused',
  'github_reconnect',
  'expired',
  'denied',
  'copy',
]
/** The explanation of a failure code; anything unknown reads as a plain failure. */
export const feedbackProblem = (code: string) =>
  `feedback.problems.${PROBLEMS.includes(code) ? code : 'failed'}`

/** Where supervised learners go: they cannot post from the app. */
export const NEW_ISSUE_URL = 'https://github.com/HKUDS/DeepTutor/issues/new/choose'

export const MY_ISSUES_URL =
  'https://github.com/HKUDS/DeepTutor/issues?q=is%3Aissue+author%3A%40me+sort%3Acreated-desc'

const post = <T>(path: string, body?: unknown) =>
  requestJson<T>(`/api/feedback${path}`, {
    method: 'POST',
    ...(body !== undefined && {
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  })

export const feedbackGitHub = {
  read: () => requestJson<GitHubConnection>('/api/feedback/github'),
  connect: () => post<GitHubConnection>('/github/connect'),
  poll: () => post<GitHubConnection>('/github/poll'),
  disconnect: () => requestJson<GitHubConnection>('/api/feedback/github', { method: 'DELETE' }),
}
export const previewFeedback = (draft: FeedbackDraft) => post<FeedbackPreview>('/preview', draft)
export const fileFeedback = (draft: FeedbackDraft) => post<FiledIssue>('/issues', draft)

/**
 * The page a report is about, without the ids and names that follow it: the
 * issue is public, and `/partners/<name>` or `/chat/<id>` is the reader's own.
 */
export function feedbackPage(pathname: string): string {
  const [root = '', section] = pathname.split('/').filter(Boolean)
  const known = ['settings', 'learning', 'space'].includes(root) && section
  const page = `/${root}${known ? `/${section}` : ''}`
  // The About page only hosts the form; the report is about something else.
  return /^[a-z/-]{2,60}$/.test(page) && page !== '/settings/about' ? page : ''
}

type WrittenDraft = Pick<FeedbackDraft, 'kind' | 'content'>

const DRAFT = defineStorageKey<WrittenDraft>({
  name: 'feedback-draft',
  scope: 'session',
  version: 1,
  fallback: { kind: 'bug', content: '' },
  validate: (value): value is WrittenDraft => {
    const draft = value as WrittenDraft | null
    return (
      FEEDBACK_KINDS.includes(draft?.kind as FeedbackKind) && typeof draft?.content === 'string'
    )
  },
})

/** Closing the form, or leaving to approve the connection, must not lose the text. */
export const readFeedbackDraft = () => browserStorage.read(DRAFT)

export function saveFeedbackDraft(draft: WrittenDraft | null) {
  if (draft?.content) browserStorage.write(DRAFT, draft)
  else browserStorage.remove(DRAFT)
}
