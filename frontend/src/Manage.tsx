import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { api, type Artist, type TrackedGame, type TrackedTv, type TvResult } from './api'

type Tab = 'tv' | 'games' | 'artists'

export default function Manage() {
  const [tab, setTab] = useState<Tab>('tv')
  return (
    <>
      <header className="header"><h1>Manage</h1></header>
      <div className="chips">
        {([['tv', 'TV'], ['games', 'Games'], ['artists', 'Artists']] as const).map(([k, l]) => (
          <button key={k} className={`chip ${tab === k ? 'on' : ''}`} onClick={() => setTab(k)}>{l}</button>
        ))}
      </div>
      <main className="content">
        {tab === 'tv' && <Tv />}
        {tab === 'games' && <Games />}
        {tab === 'artists' && <Artists />}
      </main>
    </>
  )
}

function Tv() {
  const [q, setQ] = useState('')
  const [results, setResults] = useState<TvResult[]>([])
  const [tracked, setTracked] = useState<TrackedTv[]>([])
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState<number | null>(null)

  const loadTracked = useCallback(() => {
    api.trackedTv().then((r) => setTracked(r.items)).catch((e: Error) => setErr(e.message))
  }, [])
  useEffect(loadTracked, [loadTracked])

  async function search(e: FormEvent) {
    e.preventDefault(); setErr('')
    if (!q.trim()) return setResults([])
    try { setResults((await api.searchTv(q.trim())).results) } catch (x) { setErr((x as Error).message) }
  }
  async function track(id: number) {
    setBusy(id)
    try {
      await api.trackTv(id)
      setResults((r) => r.map((x) => (x.tmdb_id === id ? { ...x, is_tracked: true } : x)))
      loadTracked()
    } catch (x) { setErr((x as Error).message) } finally { setBusy(null) }
  }
  async function untrack(id: number) {
    setBusy(id)
    try {
      await api.untrackTv(id)
      setResults((r) => r.map((x) => (x.tmdb_id === id ? { ...x, is_tracked: false } : x)))
      setTracked((t) => t.filter((x) => x.tmdb_id !== id))
    } catch (x) { setErr((x as Error).message) } finally { setBusy(null) }
  }

  return (
    <>
      <form className="search" onSubmit={search}>
        <input type="search" placeholder="Search TV shows…" value={q} onChange={(e) => setQ(e.target.value)} />
        <button className="primary">Search</button>
      </form>
      {err && <p className="error">{err}</p>}
      {results.length > 0 && <h2>Results</h2>}
      {results.map((r) => (
        <article key={r.tmdb_id} className="card">
          {r.poster_url ? <img src={r.poster_url} alt="" loading="lazy" /> : <div className="art ph">TV</div>}
          <div className="info">
            <div className="title">{r.title}</div>
            <div className="muted small">{r.first_air_date ?? 'TBD'}</div>
            {r.is_tracked
              ? <button className="small-btn" disabled={busy === r.tmdb_id} onClick={() => untrack(r.tmdb_id)}>✓ Tracked · Remove</button>
              : <button className="small-btn accent" disabled={busy === r.tmdb_id} onClick={() => track(r.tmdb_id)}>+ Track</button>}
          </div>
        </article>
      ))}
      <h2>Tracked shows</h2>
      {!tracked.length && <p className="muted">No tracked shows yet.</p>}
      {tracked.map((t) => (
        <article key={t.tmdb_id} className="card">
          {t.poster_url ? <img src={t.poster_url} alt="" loading="lazy" /> : <div className="art ph">TV</div>}
          <div className="info">
            <div className="title">{t.title}</div>
            <div className="muted small">{t.show_status ?? ''}</div>
            <button className="small-btn" disabled={busy === t.tmdb_id} onClick={() => untrack(t.tmdb_id)}>Remove</button>
          </div>
        </article>
      ))}
    </>
  )
}

function Games() {
  const [items, setItems] = useState<TrackedGame[]>([])
  const [err, setErr] = useState('')
  useEffect(() => { api.trackedGames().then((r) => setItems(r.items)).catch((e: Error) => setErr(e.message)) }, [])
  return (
    <>
      <p className="muted">Game search &amp; tracking is coming soon (IGDB). Existing tracked games:</p>
      {err && <p className="error">{err}</p>}
      {!items.length && !err && <p className="muted">No tracked games.</p>}
      {items.map((g) => (
        <article key={g.igdb_id} className="card">
          {g.cover_url ? <img src={g.cover_url} alt="" loading="lazy" /> : <div className="art ph">G</div>}
          <div className="info">
            <div className="title">{g.title}</div>
            <div className="muted small">{g.release_date ?? 'TBD'}{g.platforms.length ? ` · ${g.platforms.join(', ')}` : ''}</div>
          </div>
        </article>
      ))}
    </>
  )
}

function Artists() {
  const [items, setItems] = useState<Artist[] | null>(null)
  const [err, setErr] = useState('')
  useEffect(() => { api.artists().then((r) => setItems(r.items)).catch((e: Error) => setErr(e.message)) }, [])
  return (
    <>
      <p className="muted">Synced from Spotify (read-only).</p>
      {err && <p className="error">{err}</p>}
      {items && !items.length && <p className="muted">No artists synced yet.</p>}
      {items?.map((a) => (
        <article key={a.spotify_id} className="card compact">
          {a.image_url ? <img className="round" src={a.image_url} alt="" loading="lazy" /> : <div className="art ph round">♪</div>}
          <div className="info">
            <div className="title">{a.artist_name}</div>
            <div className="muted small">{a.genres.slice(0, 3).join(', ')}</div>
          </div>
        </article>
      ))}
    </>
  )
}
