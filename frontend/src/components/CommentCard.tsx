import { useState } from 'react'
import type { Action, ExcerptLine, Severity, SuggestedComment } from '../api'
import AskPanel from './AskPanel'

const SEVERITY: Record<Severity, string> = {
  critical: 'bg-red-100 text-red-800',
  major: 'bg-amber-100 text-amber-800',
  minor: 'bg-slate-100 text-slate-700',
}

const VERDICT: Record<string, string> = {
  confirmed: 'text-emerald-700',
  uncertain: 'text-amber-700',
}

/** Renders **bold** and `code` from the comment text; everything else stays plain text. */
export function RichText({ text }: { text: string }) {
  const parts = text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g)
  return (
    <div className="whitespace-pre-wrap text-sm leading-relaxed">
      {parts.map((p, i) =>
        p.startsWith('**') && p.endsWith('**') ? (
          <strong key={i}>{p.slice(2, -2)}</strong>
        ) : p.startsWith('`') && p.endsWith('`') ? (
          <code key={i} className="rounded bg-slate-100 px-1 font-mono text-[0.85em]">
            {p.slice(1, -1)}
          </code>
        ) : (
          <span key={i}>{p}</span>
        ),
      )}
    </div>
  )
}

export function DiffExcerpt({ lines, focus }: { lines: ExcerptLine[]; focus: number }) {
  if (!lines.length) return null
  return (
    <pre className="overflow-x-auto rounded-lg border border-slate-200 bg-slate-950 py-2 font-mono text-xs leading-5 text-slate-200">
      {lines.map((l, i) => {
        const bg =
          l.n === focus ? 'bg-indigo-500/30' : l.tag === '+' ? 'bg-emerald-500/10' : l.tag === '-' ? 'bg-red-500/10' : ''
        const color = l.tag === '+' ? 'text-emerald-300' : l.tag === '-' ? 'text-red-300' : ''
        return (
          <div key={i} className={`flex ${bg}`}>
            <span className="w-12 shrink-0 select-none pr-3 text-right text-slate-500">{l.n ?? ''}</span>
            <span className={`w-4 shrink-0 select-none ${color}`}>{l.tag}</span>
            <span className={`pr-4 ${color}`}>{l.text || ' '}</span>
          </div>
        )
      })}
    </pre>
  )
}

interface Props {
  reviewId: string
  comment: SuggestedComment
  action: Action | null
  body: string
  onAction: (a: Action) => void
  onBody: (text: string) => void
  onUseText: (text: string) => void
}

export default function CommentCard({ reviewId, comment: c, action, body, onAction, onBody, onUseText }: Props) {
  const [asking, setAsking] = useState(false)
  const ring =
    action === 'approve' || action === 'edit'
      ? 'border-emerald-300 ring-1 ring-emerald-200'
      : action === 'reject'
        ? 'border-slate-200 opacity-60'
        : 'border-slate-200'

  return (
    <article className={`space-y-3 rounded-xl border bg-white p-4 shadow-sm transition ${ring}`}>
      <header className="flex flex-wrap items-center gap-2 text-sm">
        <span className={`rounded px-2 py-0.5 text-xs font-medium ${SEVERITY[c.severity]}`}>{c.severity}</span>
        <span className="rounded bg-slate-100 px-2 py-0.5 text-xs text-slate-600">{c.category}</span>
        <code className="font-mono text-xs text-slate-600">
          {c.path}:{c.line}
        </code>
        {!c.in_diff && (
          <span className="rounded bg-amber-50 px-2 py-0.5 text-xs text-amber-700">line not in diff · goes in summary</span>
        )}
        <span className="ml-auto text-xs text-slate-500">confidence {Math.round(c.confidence * 100)}%</span>
      </header>

      <DiffExcerpt lines={c.excerpt} focus={c.line} />

      {action === 'edit' ? (
        <textarea
          value={body}
          onChange={(e) => onBody(e.target.value)}
          rows={Math.min(14, Math.max(5, body.split('\n').length + 1))}
          maxLength={4000}
          className="w-full rounded-lg border border-slate-300 p-3 font-mono text-sm outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-200"
          aria-label="Edit comment"
        />
      ) : (
        <RichText text={c.body} />
      )}

      {c.verdict && (
        <p className="text-xs text-slate-500">
          <span className={`font-medium ${VERDICT[c.verdict] ?? ''}`}>Verifier: {c.verdict}.</span> {c.verdict_reason}
        </p>
      )}

      <footer className="flex gap-2">
        {(
          [
            ['approve', 'Approve', 'bg-emerald-600 text-white hover:bg-emerald-700'],
            ['edit', 'Edit', 'bg-indigo-600 text-white hover:bg-indigo-700'],
            ['reject', 'Reject', 'bg-slate-700 text-white hover:bg-slate-800'],
          ] as const
        ).map(([a, label, on]) => (
          <button
            key={a}
            type="button"
            onClick={() => onAction(a)}
            aria-pressed={action === a}
            className={`rounded-lg px-3 py-1.5 text-sm font-medium transition ${
              action === a ? on : 'border border-slate-300 bg-white text-slate-700 hover:bg-slate-50'
            }`}
          >
            {label}
          </button>
        ))}
        <button
          type="button"
          onClick={() => setAsking((v) => !v)}
          aria-expanded={asking}
          className="ml-auto rounded-lg px-3 py-1.5 text-sm font-medium text-indigo-700 hover:bg-indigo-50"
        >
          {asking ? 'Hide questions' : 'Ask about this'}
        </button>
      </footer>

      {asking && <AskPanel reviewId={reviewId} commentId={c.id} onUseText={onUseText} />}
    </article>
  )
}
