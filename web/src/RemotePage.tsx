import { useEffect, useRef, useState } from 'react'
import { api, channelCount, fmtTime, type Playlist, type Setup, type ShowSummary } from './api'
import { useLive } from './live'
import { Preview } from './Preview'

/** Phone-friendly remote: what's playing, big controls, live preview. */
export function RemotePage({ setup }: { setup: Setup }) {
  const { status, frame, connected } = useLive(true)
  const [shows, setShows] = useState<ShowSummary[]>([])
  const [playlists, setPlaylists] = useState<Playlist[]>([])
  const [bright, setBright] = useState<number | null>(null)
  const [vol, setVol] = useState<number | null>(null)
  // lights timing: + = lights later, - = earlier. Live while dragging (throttled), saved on release.
  const [offset, setOffset] = useState<number | null>(null)
  const offTimer = useRef<number | undefined>(undefined)
  const offLast = useRef(0)
  const liveOffset = (ms: number) => {
    setOffset(ms)
    clearTimeout(offTimer.current)
    const wait = Math.max(0, 80 - (Date.now() - offLast.current))
    offTimer.current = window.setTimeout(() => { offLast.current = Date.now(); api.setOffset(ms, false).catch(() => {}) }, wait)
  }
  const saveOffset = (ms: number) => {
    clearTimeout(offTimer.current)
    setOffset(ms)
    api.setOffset(ms, true).then(() => setTimeout(() => setOffset(null), 1500)).catch(e => setErr(e.message))
  }
  const [err, setErr] = useState('')

  useEffect(() => { api.shows().then(setShows); api.playlists().then(setPlaylists) }, [])
  // preview with the lights of the show that is playing (shows can be made for different setups)
  const playingSetupId = status?.setup_id
  const [playingSetup, setPlayingSetup] = useState<Setup | null>(null)
  useEffect(() => {
    if (!playingSetupId) { setPlayingSetup(null); return }
    let stop = false
    api.setupById(playingSetupId).then(s => { if (!stop) setPlayingSetup(s) }).catch(() => {})
    return () => { stop = true }
  }, [playingSetupId, setup])
  const shown = playingSetup ?? setup

  const act = (p: Promise<unknown>) => p.catch(e => setErr(e.message))
  const total = shown.props.reduce((a, p) => a + channelCount(p), 0)
  const st = status
  const active = st && (st.state === 'playing' || st.state === 'paused')
  // Lights stay on by themselves when nothing plays (setup "idle on"): All on just goes back to that,
  // so visitor requests stay open. Otherwise All on is manual: every channel at full (RGB shows white).
  const idleOn = setup.idle_mode === 'on' && !!st?.idle_lit
  const allOn = async () => {
    if (st?.blackout) await api.action('blackout', false)
    if (idleOn) { if (active) await api.action('stop'); await api.test(null); return }
    const vals: Record<string, number[]> = {}
    for (const p of setup.props) vals[p.id] = Array(channelCount(p)).fill(255)
    await api.test(vals)
  }
  // All off: stops a show that is playing too, so everything goes dark (and visitor requests pause).
  const allOff = async () => {
    if (active) await api.action('stop')
    if (!idleOn) { await api.test(null); return }
    const vals: Record<string, number[]> = {}
    for (const p of setup.props) vals[p.id] = Array(channelCount(p)).fill(0)
    await api.test(vals)
  }

  return (
    <div className="remote">
      <div className={'conn ' + (connected ? 'ok' : 'bad')}>{connected ? '● Connected' : '○ Reconnecting…'}</div>
      <Preview setup={shown} frame={frame && frame.length === total ? frame : null} />
      <div className="now">
        <div className="np-title">{active ? st!.show_name : st?.state === 'test' ? 'Test mode' : 'Nothing playing'}</div>
        {st?.playlist && <div className="dim">{st.playlist} · {st.playlist_index + 1}/{st.playlist_length}</div>}
        {(st?.request || !!st?.requests_waiting) && <div className="dim">
          {st?.request && '🙋 Picked by a visitor'}{st?.request && !!st?.requests_waiting && ' · '}
          {!!st?.requests_waiting && `${st.requests_waiting} visitor request${st.requests_waiting > 1 ? 's' : ''} waiting`}
        </div>}
        {active && (
          <>
            <input className="progress" type="range" min={0} max={st!.duration || 1} step={0.5} value={st!.position}
              onChange={e => act(api.action('seek', +e.target.value))} />
            <div className="dim times"><span>{fmtTime(st!.position)}</span><span>{fmtTime(st!.duration)}</span></div>
          </>
        )}
        {st?.message && <div className="warn">{st.message}</div>}
        {err && <div className="warn" onClick={() => setErr('')}>{err}</div>}
      </div>
      <div className="big-buttons">
        {st?.state === 'playing' && <button onClick={() => act(api.action('pause'))}>❚❚<span>Pause</span></button>}
        {st?.state === 'paused' && <button className="primary" onClick={() => act(api.action('resume'))}>▶<span>Resume</span></button>}
        {active && <button onClick={() => act(api.action('stop'))}>■<span>Stop</span></button>}
        {active && (st?.playlist || !!st?.requests_waiting) && <button onClick={() => act(api.action('next'))}>⏭<span>Next</span></button>}
        <button className={st?.blackout ? 'on' : ''} onClick={() => act(api.action('blackout', !st?.blackout))}>◐<span>{st?.blackout ? 'Lights back' : 'Blackout'}</span></button>
      </div>
      <h3>Lights</h3>
      <div className="big-buttons">
        <button className={(idleOn ? st?.state === 'idle' : st?.state === 'test') ? 'on' : ''} onClick={() => act(allOn())}>💡<span>All on</span></button>
        <button onClick={() => act(allOff())}>⚫<span>All off</span></button>
      </div>
      <div className="sliders">
        <label>Brightness <input type="range" min={0} max={1} step={0.05} value={bright ?? st?.brightness ?? 1}
          onChange={e => { setBright(+e.target.value); act(api.action('brightness', +e.target.value)) }} /></label>
        <label>Volume <input type="range" min={0} max={1} step={0.05} value={vol ?? st?.volume ?? 1}
          onChange={e => { setVol(+e.target.value); act(api.action('volume', +e.target.value)) }} /></label>
      </div>
      <div className="timing">
        {(() => {
          const ms = offset ?? status?.offset_ms ?? 0
          return <>
            <div className="timing-head">
              <span>Lights timing</span>
              <b>{ms === 0 ? 'in sync (0 ms)' : ms < 0 ? `${-ms} ms earlier` : `${ms} ms later`}</b>
            </div>
            <input type="range" min={-1000} max={1000} step={10} value={ms}
              onChange={e => liveOffset(+e.target.value)}
              onPointerUp={e => saveOffset(+(e.target as HTMLInputElement).value)}
              onKeyUp={e => saveOffset(+(e.target as HTMLInputElement).value)} />
            <div className="timing-btns">
              <button onClick={() => saveOffset(ms - 50)}>−50</button>
              <button onClick={() => saveOffset(ms - 10)}>−10</button>
              <button onClick={() => saveOffset(0)}>0</button>
              <button onClick={() => saveOffset(ms + 10)}>+10</button>
              <button onClick={() => saveOffset(ms + 50)}>+50</button>
            </div>
            <p className="dim small">Lights behind the music on the radio? Slide <b>left</b> (earlier). Ahead? Slide right. Changes right away while a show plays, and is remembered.</p>
          </>
        })()}
      </div>
      {playlists.length > 0 && <h3>Playlists</h3>}
      <div className="pick-list">
        {playlists.map(p => <button key={p.id} disabled={!p.show_ids.length} onClick={() => act(api.play({ playlist_id: p.id }))}>▶ {p.name} <span className="dim">{p.show_ids.length} songs</span></button>)}
      </div>
      <h3>Shows</h3>
      <div className="pick-list">
        {shows.map(s => <button key={s.id} className={st?.show_id === s.id ? 'on' : ''} onClick={() => act(api.play({ show_id: s.id }))}>▶ {s.name} <span className="dim">{fmtTime(s.duration)}</span></button>)}
        {shows.length === 0 && <p className="dim">No shows yet. Create one on a computer.</p>}
      </div>
    </div>
  )
}
