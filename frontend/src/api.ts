import { getToken, signOut } from './auth'

const RAW_BASE = (import.meta.env.VITE_API_URL ?? import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/$/, '')
const BASE = RAW_BASE && !RAW_BASE.endsWith('/v1') ? `${RAW_BASE}/v1` : RAW_BASE

export type Category = 'MUSIC' | 'TV' | 'GAMES'
export interface Release {
  release_id: string; category: Category; release_subtype?: string
  title: string; subtitle?: string; release_date: string | null; date_precision?: string
  is_out_today?: boolean; artwork_url?: string | null; external_url?: string | null
  sources?: string[]; source_links?: Record<string, string>
  is_seen: boolean; is_dismissed: boolean
}
export type SectionKey = 'recently_dropped' | 'this_week' | 'next_30_days' | 'later'
export interface Timeline {
  last_synced_at?: string | null
  sections: Record<SectionKey, Release[]>
}
export interface TvResult {
  tmdb_id: number; title: string; first_air_date?: string | null
  overview?: string; poster_url?: string | null; is_tracked?: boolean
}
export interface TrackedTv { tmdb_id: number; title: string; poster_url?: string | null; first_air_date?: string | null; show_status?: string }
export interface TrackedGame { igdb_id: number; title: string; cover_url?: string | null; release_date?: string | null; platforms: string[] }
export interface Artist { spotify_id: string; artist_name: string; image_url?: string | null; genres: string[]; mbid_status?: string; discogs_status?: string }

async function req<T>(method: string, path: string, body?: unknown): Promise<T> {
  const token = await getToken()
  if (!token) { signOut(); window.dispatchEvent(new Event('auth-expired')); throw new Error('Not signed in') }
  const res = await fetch(`${BASE}${path}`, {
    method,
    headers: { Authorization: `Bearer ${token}`, ...(body ? { 'Content-Type': 'application/json' } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  })
  const text = await res.text()
  let data: unknown = {}
  if (text) {
    try {
      data = JSON.parse(text)
    } catch {
      if (res.ok) throw new Error(`Unexpected non-JSON response from API (${res.status})`)
    }
  }
  if (!res.ok) {
    const msg = (data as { error?: { message?: string } })?.error?.message
    throw new Error(msg ?? `Request failed (${res.status})`)
  }
  return data as T
}

export const api = {
  releases: (category: string) =>
    req<Timeline>('GET', `/releases?category=${category}&tz=${encodeURIComponent(Intl.DateTimeFormat().resolvedOptions().timeZone)}`),
  patchRelease: (id: string, patch: Partial<Pick<Release, 'is_seen' | 'is_dismissed'>>) =>
    req<unknown>('PATCH', `/releases/${encodeURIComponent(id)}`, patch),
  sync: () => req<{ run_id: string }>('POST', '/sync'),
  searchTv: (q: string) => req<{ results: TvResult[] }>('GET', `/search/tv?q=${encodeURIComponent(q)}`),
  trackedTv: () => req<{ items: TrackedTv[] }>('GET', '/tracked/tv'),
  trackTv: (tmdb_id: number) => req<unknown>('POST', '/tracked/tv', { tmdb_id }),
  untrackTv: (id: number) => req<unknown>('DELETE', `/tracked/tv/${id}`),
  trackedGames: () => req<{ items: TrackedGame[] }>('GET', '/tracked/games'),
  artists: () => req<{ items: Artist[] }>('GET', '/artists'),
}
