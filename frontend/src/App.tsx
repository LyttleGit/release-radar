import { useEffect, useState } from 'react'
import { getToken, signOut } from './auth'
import Login from './Login'
import Timeline from './Timeline'
import Manage from './Manage'

export default function App() {
  const [authed, setAuthed] = useState<boolean | null>(null)
  const [tab, setTab] = useState<'timeline' | 'manage'>('timeline')

  useEffect(() => {
    getToken().then((t) => setAuthed(!!t))
    const out = () => setAuthed(false)
    window.addEventListener('auth-expired', out)
    return () => window.removeEventListener('auth-expired', out)
  }, [])

  if (authed === null) return <div className="center muted">Loading…</div>
  if (!authed) return <Login onDone={() => setAuthed(true)} />

  return (
    <div className="app">
      {tab === 'timeline' ? <Timeline onSignOut={() => { signOut(); setAuthed(false) }} /> : <Manage />}
      <nav className="tabbar">
        <button className={tab === 'timeline' ? 'active' : ''} onClick={() => setTab('timeline')}>Timeline</button>
        <button className={tab === 'manage' ? 'active' : ''} onClick={() => setTab('manage')}>Manage</button>
      </nav>
    </div>
  )
}
