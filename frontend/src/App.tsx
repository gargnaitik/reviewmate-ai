import { useEffect, useState } from 'react'
import { api } from './api'
import NewReview from './pages/NewReview'
import ReviewPage from './pages/ReviewPage'

// Hash routes keep the static build host-agnostic (no rewrite rules needed):
//   #/              new review
//   #/reviews/<id>  progress -> approval -> result
function useRoute(): string {
  const [hash, setHash] = useState(window.location.hash)
  useEffect(() => {
    const onChange = () => setHash(window.location.hash)
    window.addEventListener('hashchange', onChange)
    return () => window.removeEventListener('hashchange', onChange)
  }, [])
  return hash.replace(/^#/, '') || '/'
}

export default function App() {
  const route = useRoute()
  const match = route.match(/^\/reviews\/([\w-]+)$/)

  // The free backend sleeps when idle; ping it on load so it's warm by the time
  // someone has pasted a URL.
  useEffect(() => {
    api.health().catch(() => {})
  }, [])

  return (
    <div className="min-h-screen">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-4xl items-center justify-between px-4 py-3">
          <a href="#/" className="flex items-center gap-2 font-semibold tracking-tight">
            <span className="grid h-7 w-7 place-items-center rounded-md bg-indigo-600 text-sm text-white">R</span>
            ReviewMate AI
          </a>
          <span className="text-xs text-slate-500">AI review · human approval · then GitHub</span>
        </div>
      </header>
      <main className="mx-auto max-w-4xl px-4 py-8">
        {match ? <ReviewPage id={match[1]} /> : <NewReview />}
      </main>
    </div>
  )
}
