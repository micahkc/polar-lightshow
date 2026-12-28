import { useCallback, useEffect, useState } from 'react'
import { api, fmtTime, uid, type Playlist, type RemoteState, type ScheduleEntry, type ScheduleStatus, type ShowSummary } from './api'

const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']

export function ShowsPage({ onOpen }: { onOpen: (id: string) => void }) {
  const [shows, setShows] = useState<ShowSummary[]>([])
  const [playlists, setPlaylists] = useState<Playlist[]>([])
  const [uploading, setUploading] = useState(false)
  const [error, setError] = useState('')
  const [remote, setRemote] = useState<RemoteState | null>(null)
  const [sending, setSending] = useState<Record<string, string>>({})   // show id -> 'sending' | error
  const [sched, setSched] = useState<ScheduleEntry[]>([])
  const [setupNames, setSetupNames] = useState<Record<string, string>>({})   // only when there are several
  const [schedStatus, setSchedStatus] = useState<ScheduleStatus | null>(null)

  const load = useCallback(async () => {
    const [s, p, st] = await Promise.all([api.shows(), api.playlists(), api.setups().catch(() => null)])
    setShows(s); setPlaylists(p); setSetupNames(st && st.setups.length > 1 ? Object.fromEntries(st.setups.map(x => [x.id, x.name])) : {})
  }, [])
  useEffect(() => { load() }, [load])
  useEffect(() => { api.remote().then(setRemote).catch(() => {}) }, [])
  // where each show stands on the show computer
  const remoteState = (s: ShowSummary) => {
    if (!remote?.ok) return null
    const t = remote.shows[s.id]
    if (t === undefined) return { label: 'not on show computer', cls: 'dim' }
    if (Math.abs(t - s.updated) < 0.01) return { label: '✓ on show computer', cls: 'ok' }
    if (t > s.updated) return { label: '⚠ changed on show computer', cls: 'warn' }
    return { label: 'changed since sent', cls: 'warn' }
  }
  const send = async (ids: string[]) => {
    const st = Object.fromEntries(ids.map(id => [id, 'sending']))
    setSending(x => ({ ...x, ...st }))
    try {
      const r = await api.sendToRemote(ids)
      setRemote(r)
      setSending(x => { const y = { ...x }; ids.forEach(id => delete y[id]); return y })
      if (r.errors.length) setError(r.errors.join(' · '))
    } catch (e: any) {
      setSending(x => { const y = { ...x }; ids.forEach(id => delete y[id]); return y }); setError(e.message)
    }
  }
  const sendOne = (s: ShowSummary) => {
    const rs = remoteState(s)
    if (rs?.cls === 'warn' && rs.label.startsWith('⚠') &&
        !confirm(`"${s.name}" was edited on the show computer after you last sent it. Replace that version? (It can still be undone there.)`)) return
    send([s.id])
  }
  const changed = shows.filter(s => { const r = remoteState(s); return r && r.label !== '✓ on show computer' && !r.label.startsWith('⚠') })
  const importFile = async (f: File) => {
    setUploading(true); setError('')
    try { await api.importShow(f); await load() } catch (e: any) { setError(e.message) } finally { setUploading(false) }
  }
  useEffect(() => {
    const get = () => api.schedule().then(r => { setSched(r.entries); setSchedStatus(r.status) }).catch(() => {})
    get()
    const t = setInterval(() => api.schedule().then(r => setSchedStatus(r.status)).catch(() => {}), 20000)
    return () => clearInterval(t)
  }, [])
  const saveSched = async (e: ScheduleEntry[]) => {
    setSched(e)
    try { const r = await api.saveSchedule(e); setSchedStatus(r.status); setError('') }
    catch (err: any) { setError('Schedule: ' + err.message) }
  }
  const editSched = (id: string, patch: Partial<ScheduleEntry>) => saveSched(sched.map(x => (x.id === id ? { ...x, ...patch } : x)))
  useEffect(() => {
    if (!shows.some(s => s.analysis === 'running')) return
    const t = setTimeout(load, 1500)
    return () => clearTimeout(t)
  }, [shows, load])

  const upload = async (f: File) => {
    setUploading(true); setError('')
    try { const s = await api.createShow(f, f.name.replace(/\.[^.]+$/, '')); await load(); onOpen(s.id) }
    catch (e: any) { setError(e.message) }
    finally { setUploading(false) }
  }
  const savePls = async (p: Playlist[]) => { setPlaylists(p); await api.savePlaylists(p) }

  return (
    <div className="page">
      <div className="page-head">
        <h2>Shows</h2>
        <span className="spacer" />
        {remote?.ok && remote.version && remote.version.build !== remote.my_version.build && (
          <a className="button" href="#/settings" title="The show computer runs an older version of the app">⟳ Show computer app out of date</a>
        )}
        {remote?.ok && changed.length > 0 && (
          <button onClick={() => send(changed.map(s => s.id))} disabled={Object.keys(sending).length > 0}
            title={changed.map(s => s.name).join(', ')}>📤 Send {changed.length} new or changed to show computer</button>
        )}
        <label className="button" title="Add a show exported from another computer (.lightshow.zip)">
          Import show file
          <input type="file" accept=".zip" hidden disabled={uploading}
            onChange={e => { e.target.files?.[0] && importFile(e.target.files[0]); e.target.value = '' }} />
        </label>
        <label className="button primary">
          {uploading ? 'Uploading…' : '+ New show from a song'}
          <input type="file" accept="audio/*,.mp3,.wav,.flac,.ogg,.m4a" hidden disabled={uploading}
            onChange={e => e.target.files?.[0] && upload(e.target.files[0])} />
        </label>
      </div>
      {error && <div className="error-bar">{error}</div>}
      {shows.length === 0 && <div className="empty"><b>The elves are ready</b>Upload a song (mp3, wav, flac or ogg). It gets analysed for beats and sections, then you can auto-design a show.</div>}
      <div className="show-grid">
        {shows.map(s => (
          <div key={s.id} className="show-card" onClick={() => onOpen(s.id)}>
            <b>{s.name}</b>
            <span className="dim">{fmtTime(s.duration)} · {s.effects} effects</span>
            {setupNames[s.setup_id] && <span className="setup-tag">💡 {setupNames[s.setup_id]}</span>}
            <span className={'status ' + s.analysis}>{s.analysis === 'ready' ? '' : s.analysis === 'running' ? 'analyzing…' : s.analysis}</span>
            {(() => { const r = remoteState(s); return r && <span className={'remote-state ' + r.cls}>{sending[s.id] ? 'sending…' : r.label}</span> })()}
            <div className="row actions" onClick={e => e.stopPropagation()}>
              <button onClick={() => api.play({ show_id: s.id })}>▶ Play on lights</button>
              {remote?.ok && <button disabled={!!sending[s.id]} onClick={() => sendOne(s)}>📤 Send</button>}
              <a className="button" href={api.exportUrl(s.id)} title="Download this show as a file (to copy by USB, or keep as a backup)">⬇</a>
              <button className="danger" onClick={async () => { if (confirm(`Delete "${s.name}"?`)) { await api.deleteShow(s.id); load() } }}>Delete</button>
            </div>
          </div>
        ))}
      </div>

      <div className="page-head"><h2>Playlists</h2><span className="spacer" />
        <button onClick={() => savePls([...playlists, { id: uid('pl_'), name: `Playlist ${playlists.length + 1}`, show_ids: [], loop: true, gap_seconds: 2 }])}>+ New playlist</button>
      </div>
      {playlists.map(pl => (
        <div className="card playlist" key={pl.id}>
          <div className="row">
            <input value={pl.name} onChange={e => savePls(playlists.map(x => (x.id === pl.id ? { ...x, name: e.target.value } : x)))} />
            <label className="chk"><input type="checkbox" checked={pl.loop} onChange={e => savePls(playlists.map(x => (x.id === pl.id ? { ...x, loop: e.target.checked } : x)))} />Loop</label>
            <label>Gap (s) <input className="num" type="number" value={pl.gap_seconds} onChange={e => savePls(playlists.map(x => (x.id === pl.id ? { ...x, gap_seconds: +e.target.value } : x)))} /></label>
            <span className="spacer" />
            <button className="primary" disabled={!pl.show_ids.length} onClick={() => api.play({ playlist_id: pl.id })}>▶ Play</button>
            <button className="danger" onClick={() => savePls(playlists.filter(x => x.id !== pl.id))}>Delete</button>
          </div>
          <ol>
            {pl.show_ids.map((sid, i) => (
              <li key={i}>{shows.find(s => s.id === sid)?.name ?? '(deleted show)'}
                <button className="tiny" onClick={() => savePls(playlists.map(x => (x.id === pl.id ? { ...x, show_ids: x.show_ids.filter((_, j) => j !== i) } : x)))}>✕</button></li>
            ))}
          </ol>
          <select value="" onChange={e => e.target.value && savePls(playlists.map(x => (x.id === pl.id ? { ...x, show_ids: [...x.show_ids, e.target.value] } : x)))}>
            <option value="">+ Add show…</option>
            {shows.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}
          </select>
        </div>
      ))}

      <div className="page-head"><h2>Showtimes</h2><span className="spacer" />
        <button disabled={!playlists.length} title={playlists.length ? '' : 'Make a playlist first'}
          onClick={() => saveSched([...sched, { id: uid('sch_'), playlist_id: playlists[0]?.id ?? '', days: [0, 1, 2, 3, 4, 5, 6], start: '17:30', end: '22:00', enabled: true }])}>
          + Add showtime</button>
      </div>
      <p className="hint">
        The lights computer starts the playlist at the start time and plays it on repeat until the end time, using
        <b> its own clock</b>{schedStatus && <> (it's {schedStatus.now} there now)</>}. If you stop the show by hand, it stays stopped
        until the next showtime. An end time before the start time runs past midnight.
      </p>
      {schedStatus && (sched.length > 0) && (
        <div className="sched-status">
          {schedStatus.active ? <>🎄 Showtime now: <b>{schedStatus.active.playlist}</b> until {schedStatus.active.until}</>
            : schedStatus.next ? <>Next showtime: <b>{schedStatus.next.playlist}</b>, {schedStatus.next.at}</>
            : <>No upcoming showtimes</>}
          {schedStatus.message && <span className="dim"> · {schedStatus.message}</span>}
        </div>
      )}
      {sched.map(e => (
        <div className={'card sched' + (e.enabled ? '' : ' off')} key={e.id}>
          <label className="chk"><input type="checkbox" checked={e.enabled} onChange={ev => editSched(e.id, { enabled: ev.target.checked })} />On</label>
          <select value={e.playlist_id} onChange={ev => editSched(e.id, { playlist_id: ev.target.value })}>
            {!playlists.some(p => p.id === e.playlist_id) && <option value={e.playlist_id}>(missing playlist)</option>}
            {playlists.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
          <label>from <input type="time" value={e.start} onChange={ev => ev.target.value && editSched(e.id, { start: ev.target.value })} /></label>
          <label>to <input type="time" value={e.end} onChange={ev => ev.target.value && editSched(e.id, { end: ev.target.value })} /></label>
          <span className="days">
            {DAYS.map((d, i) => (
              <button key={d} className={'tiny day' + (e.days.includes(i) ? ' on' : '')}
                onClick={() => editSched(e.id, { days: e.days.includes(i) ? e.days.filter(x => x !== i) : [...e.days, i].sort() })}>{d}</button>
            ))}
          </span>
          <span className="spacer" />
          <button className="danger" onClick={() => saveSched(sched.filter(x => x.id !== e.id))}>Delete</button>
        </div>
      ))}
    </div>
  )
}
