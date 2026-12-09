import { useEffect, useRef, useState } from 'react'
import { api, type QuestionThread } from '../api'
import { RichText } from './CommentCard'

const STARTERS = ['Why is this a real bug?', 'Could this be a false positive?', 'Make the comment shorter']

/**
 * "Ask about this": a few questions about one suggested comment before deciding.
 * Read-only: answers are only shown here. A rewrite reaches the Edit box only when
 * the person clicks "Use this text", and it is still posted only on approval.
 */
export default function AskPanel({
  reviewId,
  commentId,
  onUseText,
}: {
  reviewId: string
  commentId: string
  onUseText: (text: string) => void
}) {
  const [thread, setThread] = useState<QuestionThread | null>(null)
  const [question, setQuestion] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const bottom = useRef<HTMLDivElement>(null)

  useEffect(() => {
    api.questions(reviewId, commentId).then(setThread).catch((e: Error) => setError(e.message))
  }, [reviewId, commentId])

  useEffect(() => {
    // braces matter: newer browsers return a Promise from scrollIntoView, and React
    // would call a returned value as the effect's cleanup and crash
    bottom.current?.scrollIntoView({ block: 'nearest' })
  }, [thread?.turns.length, busy])

  async function send(q: string) {
    const text = q.trim()
    if (text.length < 2 || busy) return
    setBusy(true)
    setError(null)
    try {
      setThread(await api.ask(reviewId, commentId, text))
      setQuestion('')
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const remaining = thread?.remaining ?? 0
  const turns = thread?.turns ?? []

  return (
    <div className="space-y-3 rounded-lg border border-indigo-100 bg-indigo-50/40 p-3">
      {turns.length === 0 && !busy && (
        <p className="text-xs text-slate-500">
          Ask why this was flagged, whether it could be wrong, or for a rewrite. Answers are only shown here; nothing
          is posted.
        </p>
      )}

      {turns.map((t, i) => (
        <div key={i} className="space-y-2">
          <p className="ml-auto w-fit max-w-[85%] rounded-lg bg-indigo-600 px-3 py-1.5 text-sm text-white">{t.question}</p>
          {t.flagged && (
            <p className="text-xs text-amber-700">This question looked like an attempt to change the assistant's rules ({t.flagged}).</p>
          )}
          <div className="max-w-[92%] space-y-2 rounded-lg border border-slate-200 bg-white px-3 py-2">
            <RichText text={t.answer} />
            {t.revised_comment && (
              <div className="space-y-2 rounded border border-emerald-200 bg-emerald-50/60 p-2">
                <p className="text-xs font-medium text-emerald-800">Suggested comment text</p>
                <RichText text={t.revised_comment} />
                <button
                  type="button"
                  onClick={() => onUseText(t.revised_comment!)}
                  className="rounded-md bg-emerald-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-emerald-700"
                >
                  Use this text
                </button>
              </div>
            )}
          </div>
        </div>
      ))}

      {busy && <p className="text-sm text-slate-500">Thinking…</p>}
      {error && <p className="text-sm text-red-700">{error}</p>}
      <div ref={bottom} />

      {thread && remaining > 0 ? (
        <>
          {turns.length === 0 && (
            <div className="flex flex-wrap gap-2">
              {STARTERS.map((s) => (
                <button
                  key={s}
                  type="button"
                  disabled={busy}
                  onClick={() => send(s)}
                  className="rounded-full border border-indigo-200 bg-white px-3 py-1 text-xs text-indigo-700 hover:bg-indigo-50 disabled:opacity-50"
                >
                  {s}
                </button>
              ))}
            </div>
          )}
          <form
            className="flex gap-2"
            onSubmit={(e) => {
              e.preventDefault()
              send(question)
            }}
          >
            <input
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              maxLength={500}
              placeholder="Ask about this comment…"
              aria-label="Question about this comment"
              className="min-w-0 flex-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-200"
            />
            <button
              type="submit"
              disabled={busy || question.trim().length < 2}
              className="rounded-lg bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
            >
              Ask
            </button>
          </form>
          <p className="text-right text-xs text-slate-400">
            {remaining} question{remaining === 1 ? '' : 's'} left
          </p>
        </>
      ) : (
        thread && <p className="text-xs text-slate-500">That's the limit of questions for this comment.</p>
      )}
    </div>
  )
}
