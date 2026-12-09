// Typed client for the ReviewMate API (backend/app/main.py).

export const API_URL: string = import.meta.env.VITE_API_URL ?? 'http://localhost:8000'

export type Status =
  | 'running'
  | 'awaiting_approval'
  | 'posted'
  | 'rejected'
  | 'no_comments'
  | 'blocked'
  | 'failed'
  | 'stalled'

export type Severity = 'critical' | 'major' | 'minor'
export type Action = 'approve' | 'edit' | 'reject'

export interface ExcerptLine {
  n: number | null
  tag: '+' | '-' | ' '
  text: string
}

export interface SuggestedComment {
  id: string
  path: string
  line: number
  severity: Severity
  category: string
  title: string
  confidence: number
  body: string
  verdict: 'confirmed' | 'uncertain' | 'refuted' | null
  verdict_reason: string | null
  in_diff: boolean
  excerpt: ExcerptLine[]
}

export interface PostedComment {
  finding_id: string
  path: string
  line: number
  body: string
  inline: boolean
}

export interface ReviewSummary {
  pr_url: string
  pr: { owner: string; repo: string; number: number; title: string; author: string; head_sha: string } | null
  files: string[]
  reviewed: string[]
  skipped: { path: string; reason: string }[]
  ci_state: string | null
  findings: number
  comments: number
  verdicts: { confirmed: number; uncertain: number; refuted: number }
  tokens: number
  decisions: { finding_id: string; action: Action; body: string | null }[]
  posted: { url: string; comments: PostedComment[]; already_posted: boolean } | null
  errors: string[]
  guard_log: string[]
  injection_flags: InjectionFlag[]
  verify_skipped: string | null
}

export interface InjectionFlag {
  source: 'description' | 'code'
  path: string | null
  line: number | null
  text: string
  detector: string
}

export interface ReviewView {
  id: string
  status: Status
  stage: string | null
  error: string | null
  approval: { kind: string; comments: SuggestedComment[] } | null
  review: ReviewSummary | null
}

export interface Decision {
  finding_id: string
  action: Action
  body?: string
}

export interface QuestionTurn {
  question: string
  answer: string
  revised_comment: string | null
  flagged: string | null
}

export interface QuestionThread {
  comment_id: string
  turns: QuestionTurn[]
  remaining: number
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...init?.headers },
  })
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`
    try {
      const body = await res.json()
      if (typeof body.detail === 'string') detail = body.detail
      else if (Array.isArray(body.detail)) detail = body.detail.map((d: { msg: string }) => d.msg).join('; ')
    } catch {
      /* not JSON */
    }
    throw new Error(detail)
  }
  return res.json() as Promise<T>
}

export const api = {
  create: (pr_url: string) => request<ReviewView>('/reviews', { method: 'POST', body: JSON.stringify({ pr_url }) }),
  get: (id: string) => request<ReviewView>(`/reviews/${encodeURIComponent(id)}`),
  resume: (id: string, decisions: Decision[]) =>
    request<ReviewView>(`/reviews/${encodeURIComponent(id)}/resume`, {
      method: 'POST',
      body: JSON.stringify({ decisions }),
    }),
  continue: (id: string) => request<ReviewView>(`/reviews/${encodeURIComponent(id)}/continue`, { method: 'POST' }),
  questions: (id: string, comment_id: string) =>
    request<QuestionThread>(
      `/reviews/${encodeURIComponent(id)}/questions?comment_id=${encodeURIComponent(comment_id)}`,
    ),
  ask: (id: string, comment_id: string, question: string) =>
    request<QuestionThread>(`/reviews/${encodeURIComponent(id)}/questions`, {
      method: 'POST',
      body: JSON.stringify({ comment_id, question }),
    }),
  health: () => request<{ status: string }>('/health'),
}
