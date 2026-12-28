import { useCallback, useEffect, useState } from 'react'
import { api, type Setup, type SystemInfo } from './api'
import { Editor } from './Editor'
import { RemotePage } from './RemotePage'
import { HardwarePage } from './HardwarePage'
import { LightSetupPage } from './LightSetupPage'
import { SettingsPage } from './SettingsPage'
import { ShowsPage } from './ShowsPage'

function useHash() {
  const [hash, setHash] = useState(location.hash)
  useEffect(() => {
    const f = () => setHash(location.hash)
    window.addEventListener('hashchange', f)
    return () => window.removeEventListener('hashchange', f)
  }, [])
  return hash
}

export default function App() {
  const hash = useHash()
  const [setup, setSetup] = useState<Setup | null>(null)
  const [system, setSystem] = useState<SystemInfo | null>(null)
  const [error, setError] = useState('')

  const refreshSystem = useCallback(() => { api.system().then(setSystem).catch(() => {}) }, [])
  useEffect(() => { api.setup().then(setSetup).catch(e => setError(e.message)); refreshSystem() }, [refreshSystem])

  // the app was updated (e.g. sent from the laptop): offer to reload this page
  const [build, setBuild] = useState<{ first: string; now: string } | null>(null)
  useEffect(() => {
    const check = () => api.version().then(v => setBuild(b => ({ first: b?.first ?? v.build, now: v.build }))).catch(() => {})
    check()
    const t = setInterval(check, 15000)
    return () => clearInterval(t)
  }, [])

  // phones land on the remote by default
  const route = hash.replace(/^#\/?/, '') || (window.innerWidth < 700 ? 'remote' : 'shows')
  const go = (r: string) => { location.hash = '/' + r }
  const [page, arg] = route.split('/')

  if (!setup) return <div className="page">{error ? `Can't reach Santa's Workshop server: ${error}` : 'Warming up the workshop…'}</div>
  return (
    <div className="app">
      <nav className="nav">
        <a className="logo" href="#/shows"><SantaHat /><span>Santa's Workshop</span></a>
        <a className={'tab ' + (page === 'shows' || page === 'show' ? 'on' : '')} href="#/shows">Shows</a>
        <a className={'tab ' + (page === 'lights' ? 'on' : '')} href="#/lights">Light Setup</a>
        <a className={'tab ' + (page === 'hardware' ? 'on' : '')} href="#/hardware">Hardware test</a>
        <a className={'tab ' + (page === 'settings' ? 'on' : '')} href="#/settings">Settings</a>
        <a className={'tab ' + (page === 'remote' ? 'on' : '')} href="#/remote">Remote</a>
      </nav>
      <LightString />
      {build && build.first !== build.now && (
        <div className="update-banner">
          🎁 Santa's Workshop was updated. <button className="primary" onClick={() => location.reload()}>⟳ Reload</button>
        </div>
      )}
      {page === 'show' && arg ? <Editor key={arg} showId={arg} setup={setup} system={system} onBack={() => go('shows')} />
        : page === 'lights' ? <LightSetupPage setup={setup} onSaved={setSetup} />
        : page === 'settings' || page === 'setup' ? <SettingsPage setup={setup} system={system} onSaved={setSetup} refreshSystem={refreshSystem} />
        : page === 'remote' ? <RemotePage setup={setup} />
        : page === 'hardware' ? <HardwarePage setup={setup} system={system} onSaved={setSetup} refreshSystem={refreshSystem} />
        : <ShowsPage onOpen={id => go('show/' + id)} />}
    </div>
  )
}

function SantaHat() {
  return (
    <svg viewBox="0 0 64 64" aria-hidden="true">
      <path d="M10 46 C14 24 28 8 44 10 C52 11 56 18 54 26 C50 22 44 22 42 28 L50 46 Z" fill="#d42a3c" />
      <path d="M44 10 C52 11 56 18 54 26 C50 22 46 22 44 26 C46 20 46 14 44 10 Z" fill="#8e1726" />
      <rect x="6" y="44" width="48" height="12" rx="6" fill="#f7efdc" />
      <circle cx="54" cy="28" r="6" fill="#f7efdc" />
    </svg>
  )
}

const BULBS = Array.from({ length: 90 }, (_, i) => ({ left: 10 + i * 26, color: i % 4, delay: ((i * 37) % 23) / 10 }))

function LightString() {
  return (
    <div className="light-string" aria-hidden="true">
      {BULBS.map((b, i) => (
        <span key={i} className={'bulb c' + b.color} style={{ left: b.left, animationDelay: `${b.delay}s`, top: 3 + Math.sin(i * 0.9) * 1.5 }} />
      ))}
    </div>
  )
}
