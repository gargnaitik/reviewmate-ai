import { useState, type FormEvent } from 'react'
import { api } from '../api'

const EXAMPLE = 'https://github.com/gargnaitik/reviewmate-shop-demo/pull/1'

export default function NewReview() {
  const [url, setUrl] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const view = await api.create(url.trim())
      window.location.hash = `#/reviews/${view.id}`
    } catch (err) {
      setError((err as Error).message)
      setBusy(false)
    }
  }

  return (
    <div className="space-y-8">
      <section className="space-y-2">
        <h1 className="text-2xl font-semibold tracking-tight">Review a pull request</h1>
        <p className="max-w-2xl text-slate-600">
          Reviewer agents read each changed file with repo context and CI results. A verifier agent tries to refute
          every finding. You approve, edit or reject what's left, and only approved comments are posted to GitHub.
        </p>
      </section>

      <form onSubmit={submit} className="space-y-3 rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
        <label htmlFor="pr" className="block text-sm font-medium">
          Pull request URL
        </label>
        <div className="flex flex-col gap-2 sm:flex-row">
          <input
            id="pr"
            type="url"
            required
            placeholder={EXAMPLE}
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            className="flex-1 rounded-lg border border-slate-300 px-3 py-2 font-mono text-sm outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-200"
          />
          <button
            type="submit"
            disabled={busy || !url.trim()}
            className="rounded-lg bg-indigo-600 px-4 py-2 font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
          >
            {busy ? 'Starting…' : 'Start review'}
          </button>
        </div>
        <button type="button" onClick={() => setUrl(EXAMPLE)} className="text-xs text-indigo-600 hover:underline">
          Use a demo PR
        </button>
        {error && <p className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p>}
      </form>

      <ol className="grid gap-3 text-sm sm:grid-cols-4">
        {[
          ['1. Read', 'PR, diff and CI results via GitHub MCP'],
          ['2. Review', 'One reviewer agent per file, in parallel'],
          ['3. Verify', 'A skeptic agent tries to refute each finding'],
          ['4. Approve', 'You decide; only approved comments post'],
        ].map(([t, d]) => (
          <li key={t} className="rounded-lg border border-slate-200 bg-white p-3">
            <div className="font-medium">{t}</div>
            <div className="text-slate-500">{d}</div>
          </li>
        ))}
      </ol>
    </div>
  )
}
