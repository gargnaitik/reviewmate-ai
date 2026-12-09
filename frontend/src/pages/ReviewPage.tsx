import { useCallback, useEffect, useState } from 'react'
import { api, type Action, type Decision, type InjectionFlag, type ReviewSummary, type ReviewView } from '../api'
import CommentCard, { RichText } from '../components/CommentCard'

const POLL_MS = 2000
const STEPS = ['Reading the pull request', 'Reviewing files', 'Verifying findings', 'Waiting for approval']

export default function ReviewPage({ id }: { id: string }) {
  const [view, setView] = useState<ReviewView | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)

  const refresh = useCallback(async () => {
    try {
      setView(await api.get(id))
      setLoadError(null)
    } catch (e) {
      setLoadError((e as Error).message)
    }
  }, [id])

  // Poll while the graph is running; stop once it pauses or finishes.
  const running = !view || view.status === 'running'
  useEffect(() => {
    if (!running) return
    const t = setTimeout(refresh, view ? POLL_MS : 0)
    return () => clearTimeout(t)
  }, [running, view, refresh])

  if (loadError && !view) return <Notice tone="error" title="Couldn't load this review" text={loadError} />
  if (!view) return <p className="text-slate-500">Loading…</p>

  return (
    <div className="space-y-6">
      <PrHeader review={view.review} />
      {view.status === 'running' && <Progress view={view} />}
      {view.status === 'awaiting_approval' && view.approval && (
        <Approval view={view} onSubmitted={setView} />
      )}
      <Outcome view={view} onChange={setView} />
      {view.review && view.status !== 'running' && <Stats review={view.review} />}
    </div>
  )
}

function PrHeader({ review }: { review: ReviewSummary | null }) {
  const pr = review?.pr
  if (!pr) return <h1 className="text-xl font-semibold">Review</h1>
  return (
    <div>
      <a href={review.pr_url} target="_blank" rel="noreferrer" className="text-sm text-indigo-600 hover:underline">
        {pr.owner}/{pr.repo}#{pr.number}
      </a>
      <h1 className="text-xl font-semibold tracking-tight">{pr.title}</h1>
      <p className="text-sm text-slate-500">
        by {pr.author} · <code className="font-mono">{pr.head_sha.slice(0, 7)}</code>
        {review.ci_state && <> · CI {review.ci_state}</>}
      </p>
    </div>
  )
}

function Progress({ view }: { view: ReviewView }) {
  const [seconds, setSeconds] = useState(0)
  useEffect(() => {
    const t = setInterval(() => setSeconds((n) => n + 1), 1000)
    return () => clearInterval(t)
  }, [])
  const current = Math.max(0, STEPS.indexOf(view.stage ?? ''))
  const r = view.review
  const posting = view.stage === 'Posting to GitHub'

  return (
    <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <div className="mb-4 flex items-center gap-3">
        <span className="h-4 w-4 animate-spin rounded-full border-2 border-indigo-600 border-t-transparent" />
        <span className="font-medium">{view.stage ?? 'Working'}…</span>
        <span className="ml-auto text-sm tabular-nums text-slate-500">
          {seconds}s
        </span>
      </div>
      {!posting && (
        <ol className="space-y-2 text-sm">
          {STEPS.map((s, i) => (
            <li key={s} className={i < current ? 'text-slate-500' : i === current ? 'font-medium' : 'text-slate-400'}>
              {i < current ? '✓' : i === current ? '•' : '○'} {s}
              {s === 'Reviewing files' && r && r.files.length > 0 && (
                <span className="text-slate-500">
                  {' '}
                  ({r.reviewed.length}/{r.files.length})
                </span>
              )}
            </li>
          ))}
        </ol>
      )}
      <p className="mt-4 text-xs text-slate-500">
        Usually 15–60 seconds. You can leave this page; the review keeps going and this link stays valid.
      </p>
    </section>
  )
}

function Approval({ view, onSubmitted }: { view: ReviewView; onSubmitted: (v: ReviewView) => void }) {
  const comments = view.approval!.comments
  const [actions, setActions] = useState<Record<string, Action | null>>({})
  const [bodies, setBodies] = useState<Record<string, string>>(() =>
    Object.fromEntries(comments.map((c) => [c.id, c.body])),
  )
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const decided = comments.filter((c) => actions[c.id]).length
  const toPost = comments.filter((c) => actions[c.id] === 'approve' || actions[c.id] === 'edit').length
  const emptyEdit = comments.some((c) => actions[c.id] === 'edit' && !bodies[c.id]?.trim())

  function setAll(a: Action) {
    setActions(Object.fromEntries(comments.map((c) => [c.id, a])))
  }

  async function submit() {
    setBusy(true)
    setError(null)
    const decisions: Decision[] = comments.map((c) => {
      const action = actions[c.id] ?? 'reject'
      return action === 'edit' ? { finding_id: c.id, action, body: bodies[c.id] } : { finding_id: c.id, action }
    })
    try {
      onSubmitted(await api.resume(view.id, decisions))
    } catch (e) {
      setError((e as Error).message)
      setBusy(false)
    }
  }

  return (
    <section className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold">
            {comments.length} suggested comment{comments.length === 1 ? '' : 's'}
          </h2>
          <p className="text-sm text-slate-500">
            The verifier already removed {view.review?.verdicts.refuted ?? 0} finding
            {view.review?.verdicts.refuted === 1 ? '' : 's'} it could refute. Nothing is posted until you submit.
          </p>
        </div>
        <div className="flex gap-2 text-sm">
          <button onClick={() => setAll('approve')} className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 hover:bg-slate-50">
            Approve all
          </button>
          <button onClick={() => setAll('reject')} className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 hover:bg-slate-50">
            Reject all
          </button>
        </div>
      </div>

      {view.review && view.review.injection_flags.length > 0 && <InjectionWarning flags={view.review.injection_flags} />}
      {view.review?.verify_skipped && (
        <Notice tone="error" title="Not verified" text={`The verifier didn't run: ${view.review.verify_skipped}.`} />
      )}

      {comments.map((c) => (
        <CommentCard
          key={c.id}
          reviewId={view.id}
          comment={c}
          action={actions[c.id] ?? null}
          body={bodies[c.id] ?? c.body}
          onAction={(a) => setActions((s) => ({ ...s, [c.id]: a }))}
          onBody={(t) => setBodies((s) => ({ ...s, [c.id]: t }))}
          onUseText={(t) => {
            setBodies((s) => ({ ...s, [c.id]: t }))
            setActions((s) => ({ ...s, [c.id]: 'edit' }))
          }}
        />
      ))}

      <div className="sticky bottom-4 flex flex-wrap items-center gap-3 rounded-xl border border-slate-200 bg-white/95 p-4 shadow-lg backdrop-blur">
        <span className="text-sm text-slate-600">
          {decided}/{comments.length} decided · {toPost} to post
        </span>
        {error && <span className="text-sm text-red-700">{error}</span>}
        <button
          onClick={submit}
          disabled={busy || decided < comments.length || emptyEdit}
          className="ml-auto rounded-lg bg-indigo-600 px-4 py-2 font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
        >
          {busy ? 'Submitting…' : toPost ? `Post ${toPost} comment${toPost === 1 ? '' : 's'} to GitHub` : 'Submit (post nothing)'}
        </button>
      </div>
    </section>
  )
}

function Outcome({ view, onChange }: { view: ReviewView; onChange: (v: ReviewView) => void }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const r = view.review

  async function resume() {
    setBusy(true)
    setError(null)
    try {
      onChange(await api.continue(view.id))
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  switch (view.status) {
    case 'posted': {
      const p = r!.posted!
      return (
        <section className="space-y-3">
          <Notice
            tone="ok"
            title={p.already_posted ? 'Already posted' : `Posted ${p.comments.length} comment${p.comments.length === 1 ? '' : 's'}`}
            text="Every comment below was approved by a human before it reached GitHub."
            link={{ href: p.url, label: 'Open the review on GitHub' }}
          />
          {p.comments.map((c) => (
            <div key={c.finding_id} className="rounded-xl border border-slate-200 bg-white p-4">
              <code className="mb-2 block font-mono text-xs text-slate-500">
                {c.path}:{c.line} {c.inline ? '' : '(in review summary)'}
              </code>
              <RichText text={c.body} />
            </div>
          ))}
        </section>
      )
    }
    case 'rejected':
      return <Notice tone="info" title="Nothing posted" text="You rejected every suggested comment." />
    case 'no_comments':
      return (
        <Notice
          tone="ok"
          title="No problems found"
          text={
            r && r.findings > 0
              ? `The reviewers raised ${r.findings} finding(s); the verifier refuted all of them.`
              : 'The reviewers found nothing worth a comment.'
          }
        />
      )
    case 'blocked':
      return <Notice tone="error" title="Review blocked" text={view.error ?? 'Blocked by a guardrail.'} />
    case 'failed':
    case 'stalled':
      return (
        <div className="space-y-2">
          <Notice
            tone="error"
            title={view.status === 'stalled' ? 'This review was interrupted' : 'This review failed'}
            text={
              (view.error ?? 'The server stopped mid-run.') +
              ' Continuing picks up from the last saved step; posting is idempotent, so nothing is posted twice.'
            }
          />
          <button
            onClick={resume}
            disabled={busy}
            className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
          >
            {busy ? 'Continuing…' : 'Continue from last step'}
          </button>
          {error && <p className="text-sm text-red-700">{error}</p>}
        </div>
      )
    default:
      return null
  }
}

function InjectionWarning({ flags }: { flags: InjectionFlag[] }) {
  return (
    <div className="rounded-xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-950">
      <p className="font-medium">Possible prompt injection in this PR</p>
      <p className="opacity-90">
        This text looks like it was written to steer an AI reviewer. The review ignored it, but check for anything it might
        have talked the reviewer out of.
      </p>
      <ul className="mt-2 space-y-1">
        {flags.map((f, i) => (
          <li key={i}>
            <span className="font-medium">{f.source === 'description' ? 'PR description' : `${f.path}:${f.line}`}</span>{' '}
            <span className="text-amber-800">({f.detector})</span>
            <code className="mt-0.5 block truncate rounded bg-amber-100 px-2 py-1 font-mono text-xs">{f.text}</code>
          </li>
        ))}
      </ul>
    </div>
  )
}

function Stats({ review: r }: { review: ReviewSummary }) {
  return (
    <details className="rounded-xl border border-slate-200 bg-white p-4 text-sm">
      <summary className="cursor-pointer font-medium">Run details</summary>
      <dl className="mt-3 grid grid-cols-2 gap-x-6 gap-y-1 sm:grid-cols-4">
        <Stat k="Files reviewed" v={r.reviewed.length} />
        <Stat k="Findings" v={r.findings} />
        <Stat k="Refuted by verifier" v={r.verdicts.refuted} />
        <Stat k="Tokens" v={r.tokens.toLocaleString()} />
      </dl>
      {r.skipped.length > 0 && (
        <ul className="mt-3 text-slate-500">
          {r.skipped.map((s) => (
            <li key={s.path}>
              skipped <code className="font-mono">{s.path}</code> ({s.reason})
            </li>
          ))}
        </ul>
      )}
      {r.errors.length > 0 && <p className="mt-3 text-amber-700">Non-fatal errors: {r.errors.join('; ')}</p>}
      {r.guard_log.length > 0 && (
        <>
          <p className="mt-3 font-medium">Guardrails</p>
          <ul className="font-mono text-xs text-slate-500">
            {r.guard_log.map((g, i) => (
              <li key={i}>{g}</li>
            ))}
          </ul>
        </>
      )}
    </details>
  )
}

function Stat({ k, v }: { k: string; v: string | number }) {
  return (
    <div>
      <dt className="text-slate-500">{k}</dt>
      <dd className="font-medium tabular-nums">{v}</dd>
    </div>
  )
}

function Notice({
  tone,
  title,
  text,
  link,
}: {
  tone: 'ok' | 'info' | 'error'
  title: string
  text: string
  link?: { href: string; label: string }
}) {
  const style = {
    ok: 'border-emerald-200 bg-emerald-50 text-emerald-900',
    info: 'border-slate-200 bg-white text-slate-800',
    error: 'border-red-200 bg-red-50 text-red-900',
  }[tone]
  return (
    <div className={`rounded-xl border p-4 ${style}`}>
      <p className="font-medium">{title}</p>
      <p className="text-sm opacity-90">{text}</p>
      {link && (
        <a href={link.href} target="_blank" rel="noreferrer" className="mt-2 inline-block text-sm font-medium underline">
          {link.label} →
        </a>
      )}
    </div>
  )
}
