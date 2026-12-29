import { useCallback, useEffect, useState } from 'react'
import { api, type Release, type SectionKey, type Timeline as T } from './api'

const SECTIONS: [SectionKey, string][] = [
  ['recently_dropped', 'Recently Dropped (Last 14 Days)'],
  ['this_week', 'This Week'],
  ['next_30_days', 'Next 30 Days'],
  ['later', 'Later'],
]
const FILTERS = [['ALL', 'All'], ['MUSIC', 'Music'], ['TV', 'TV'], ['GAMES', 'Games']] as const

function fmt(r: Release) {
  if (!r.release_date) return 'TBD'
  if (r.is_out_today) return 'Out today'
  const [y, m, d] = r.release_date.split('-').map(Number)
  const dt = new Date(y, (m || 1) - 1, d || 1)
  const p = r.date_precision
  if (p === 'YEAR') return String(y)
  if (p === 'MONTH') return dt.toLocaleDateString(undefined, { month: 'long', year: 'numeric' })
  return dt.toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' })
}

export default function Timeline({ onSignOut }: { onSignOut: () => void }) {
  const [filter, setFilter] = useState<string>('ALL')
  const [data, setData] = useState<T | null>(null)
  const [err, setErr] = useState('')
  const [refreshing, setRefreshing] = useState(false)
  const [note, setNote] = useState('')

  const load = useCallback(() => {
    setErr('')
    api.releases(filter).then(setData).catch((e: Error) => setErr(e.message))
  }, [filter])
  useEffect(load, [load])

  async function refresh() {
    setRefreshing(true); setNote('')
    try { await api.sync(); setNote('Refresh started — reload in a minute.'); setTimeout(load, 15000) }
    catch (e) { setNote((e as Error).message) }
    finally { setRefreshing(false) }
  }

  async function toggle(r: Release) {
    const next = !r.is_seen
    const patch = (seen: boolean) =>
      setData((d) => d && {
        ...d,
        sections: Object.fromEntries(Object.entries(d.sections ?? {}).map(([k, v]) =>
          [k, (v ?? []).map((x) => (x.release_id === r.release_id ? { ...x, is_seen: seen } : x))])) as T['sections'],
      })
    patch(next)
    try { await api.patchRelease(r.release_id, { is_seen: next }) } catch { patch(!next) }
  }

  async function dismiss(r: Release) {
    setData((d) => d && {
      ...d,
      sections: Object.fromEntries(Object.entries(d.sections ?? {}).map(([k, v]) =>
        [k, (v ?? []).filter((x) => x.release_id !== r.release_id)])) as T['sections'],
    })
    try { await api.patchRelease(r.release_id, { is_dismissed: true }) } catch { load() }
  }

  return (
    <>
      <header className="header">
        <h1>Release Radar</h1>
        <div className="row">
          <button className="ghost" onClick={refresh} disabled={refreshing}>{refreshing ? '…' : '⟳ Force Refresh'}</button>
          <button className="ghost" onClick={onSignOut}>Sign out</button>
        </div>
      </header>
      <div className="chips">
        {FILTERS.map(([k, l]) => (
          <button key={k} className={`chip ${filter === k ? 'on' : ''}`} onClick={() => setFilter(k)}>{l}</button>
        ))}
      </div>
      <main className="content">
        {note && <p className="muted">{note}</p>}
        {err && <p className="error">{err}</p>}
        {!data && !err && <p className="muted">Loading…</p>}
        {data && SECTIONS.map(([key, label]) => {
          const items = data.sections?.[key] ?? []
          if (!items.length) return null
          return (
            <section key={key}>
              <h2>{label}</h2>
              {items.map((r) => (
                <article key={r.release_id} className={`card ${r.is_seen ? 'seen' : ''}`}>
                  {r.artwork_url ? <img src={r.artwork_url} alt="" loading="lazy" /> : <div className="art ph">{r.category[0]}</div>}
                  <div className="info">
                    <a className="title" href={r.external_url ?? undefined} target="_blank" rel="noreferrer">{r.title}</a>
                    {r.subtitle && <div className="muted">{r.subtitle}</div>}
                    <div className="muted small">{fmt(r)}{r.release_subtype ? ` · ${r.release_subtype}` : ''}</div>
                    <div className="badges">
                      <span className="badge cat">{r.category}</span>
                      {r.category === 'MUSIC' && r.sources?.map((s) => {
                        const href = r.source_links?.[s]
                        return href
                          ? <a key={s} className="badge" href={href} target="_blank" rel="noreferrer">{s}</a>
                          : <span key={s} className="badge">{s}</span>
                      })}
                    </div>
                    <div className="row">
                      <button className="small-btn" onClick={() => toggle(r)}>{r.is_seen ? '✓ Seen' : 'Mark as Seen'}</button>
                      <button className="small-btn" onClick={() => dismiss(r)}>Dismiss</button>
                    </div>
                  </div>
                </article>
              ))}
            </section>
          )
        })}
        {data && Object.values(data.sections ?? {}).every((s) => !s?.length) && <p className="muted">Nothing here yet.</p>}
      </main>
    </>
  )
}
