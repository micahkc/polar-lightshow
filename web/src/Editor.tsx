import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  api, fmtEstimate, fmtTime, frameAt, labelColor, uid, waitJob,
  type AIEstimate, type Analysis, type Catalog, type ChatMsg, type CostEstimate, type TrackLabel, type Effect, type Frames, type Job, type Setup, type Show, type SystemInfo, type SetupList } from './api'
import { Inspector } from './Inspector'
import { Preview } from './Preview'
import { Overview } from './Overview'
import { Timeline, type Range } from './Timeline'
import { Inspiration } from './Inspiration'
import { createClock } from './clock'

const MAX_ZOOM = 400                          // px per second
import { useLive } from './live'

type Tab = 'design' | 'chat' | 'effect'

const QUICK_PROMPTS = [
  'Make the choruses more intense',
  'Calmer, warmer verses',
  'Relays only on downbeats',
  'White flashes on the biggest hits',
  'Slow fade-out at the end',
]

export function Editor({ showId, setup: setupInUse, system, onBack }: {
  showId: string; setup: Setup; system: SystemInfo | null; onBack: () => void
}) {
  const [show, setShow] = useState<Show | null>(null)
  // the light setup this show is made for (may differ from the one selected on the Light Setup page)
  const [setups, setSetups] = useState<SetupList | null>(null)
  const [showSetup, setShowSetup] = useState<Setup | null>(null)
  const showSetupId = show?.setup_id || 'main'
  useEffect(() => { api.setups().then(setSetups).catch(() => {}) }, [setupInUse])
  useEffect(() => {
    if (!setups) return
    const known = setups.setups.some(x => x.id === showSetupId)
    if (!known || showSetupId === setups.active) { setShowSetup(setupInUse); return }
    let stop = false
    api.setupById(showSetupId).then(s => { if (!stop) setShowSetup(s) }).catch(() => setShowSetup(setupInUse))
    return () => { stop = true }
  }, [showSetupId, setups, setupInUse])
  const setup = showSetup ?? setupInUse
  const [analysis, setAnalysis] = useState<Analysis | null>(null)
  const [analysisStatus, setAnalysisStatus] = useState('')
  const [catalog, setCatalog] = useState<Catalog>({})
  const [frames, setFrames] = useState<Frames | null>(null)
  const [time, setTimeState] = useState(0)
  const clock = useMemo(createClock, [])         // playhead position for the timeline (no full re-render per frame)
  const setTime = useCallback((t: number) => { clock.set(t); setTimeState(t) }, [clock])
  const [playing, setPlaying] = useState(false)
  const [selected, setSelected] = useState<string | null>(null)
  const [selLabel, setSelLabel] = useState<string | null>(null)       // selected track label
  const [editLabel, setEditLabel] = useState<string | null>(null)     // label being renamed
  const [showNames, setShowNames] = useState(() => localStorage.getItem('preview-names') === '1')
  const [zoom, setZoomRaw] = useState(() => +(localStorage.getItem('tl-zoom') || 40))
  const [viewW, setViewW] = useState(800)        // visible timeline width (px), for "fit"
  const [snap, setSnap] = useState(true)
  const [tab, setTab] = useState<Tab>('design')
  const [saving, setSaving] = useState<'saved' | 'saving' | 'error'>('saved')
  const [job, setJob] = useState<Job | null>(null)
  const [estimate, setEstimate] = useState<AIEstimate | null>(null)
  const [chat, setChat] = useState<ChatMsg[]>([])
  const [chatInput, setChatInput] = useState('')
  const [prompt, setPrompt] = useState('')
  const [palette, setPalette] = useState<string[]>([])
  const [keepExisting, setKeepExisting] = useState(false)
  const [onlyRange, setOnlyRange] = useState(true)          // with a part highlighted, design only that part
  const [error, setError] = useState('')
  const [range, setRange] = useState<Range | null>(null)
  const [grid, setGrid] = useState(true)
  const [showInst, setShowInst] = useState(() => localStorage.getItem('tl-instruments') !== '0')
  const clipboard = useRef<Effect | null>(null)
  const [loop, setLoop] = useState(false)
  const playFrom = useRef(0)                 // where Play was pressed (Stop returns here)
  const loopRef = useRef<{ on: boolean; range: Range | null }>({ on: false, range: null })
  loopRef.current = { on: loop, range }
  const live = useLive(false)                // to know if the real lights are playing this show
  const audio = useRef<HTMLAudioElement>(null)
  const saveTimer = useRef<number | undefined>(undefined)
  const busy = job?.status === 'running'

  // timeline zoom (px per second): from "whole song fits" up to MAX_ZOOM
  const songLen = show?.duration || analysis?.duration || 60
  const fitZoom = Math.max(0.05, (viewW - 12) / songLen)
  const minZoom = Math.min(fitZoom, 10)
  const setZoom = useCallback((z: number) => {
    const c = Math.max(minZoom, Math.min(MAX_ZOOM, z))
    setZoomRaw(c)
    localStorage.setItem('tl-zoom', String(c))
  }, [minZoom])
  useEffect(() => { if (zoom < minZoom) setZoomRaw(minZoom) }, [minZoom])   // window or song changed

  const loadFrames = useCallback(async () => setFrames(await api.frames(showId)), [showId])
  const reload = useCallback(async () => {
    const s = await api.show(showId)
    setShow(s)
    setPalette(p => (p.length ? p : s.palette))
    await loadFrames()
  }, [showId, loadFrames])

  useEffect(() => { reload().catch(e => setError(e.message)); api.catalog().then(setCatalog) }, [reload])
  // re-render frames when the hardware setup (props) changes
  useEffect(() => { loadFrames().catch(() => {}) }, [setup, loadFrames])

  // The AI works on the server: coming back to the page picks up a job that is still running, and the chat.
  useEffect(() => {
    let stop = false
    setChat([]); setJob(null)
    api.chatHistory(showId).then(c => { if (!stop) setChat(c) }).catch(() => {})
    api.showJob(showId).then(async j => {
      if (stop || !j) return
      setJob(j)
      if (j.status !== 'running') return
      const fin = await waitJob(j.id, x => { if (!stop) setJob(x) })
      if (stop) return
      if (fin.status === 'done') await reload()
      api.chatHistory(showId).then(c => { if (!stop) setChat(c) }).catch(() => {})
    }).catch(() => {})
    return () => { stop = true }
  }, [showId])

  // poll analysis until ready
  useEffect(() => {
    let stop = false, timer: number | undefined
    const poll = async () => {
      const a = await api.analysis(showId).catch(() => null)
      if (stop || !a) return
      setAnalysisStatus(a.status)
      if (a.status === 'ready') { setAnalysis(a); reload() }
      else if (a.status === 'running') timer = window.setTimeout(poll, 1500)
    }
    poll()
    return () => { stop = true; clearTimeout(timer) }
  }, [showId, reload])

  // instruments (drums, bass, vocals…): found in the background after the song analysis; follow until done
  const instStatus = analysis?.instruments_status ?? ''
  useEffect(() => {
    if (instStatus !== 'queued' && instStatus !== 'running') return
    let stop = false
    const t = window.setInterval(async () => {
      const a = await api.analysis(showId).catch(() => null)
      if (stop || !a || a.status !== 'ready') return
      if (a.instruments_status !== instStatus) { setAnalysis(a); reload() }
    }, 4000)
    return () => { stop = true; clearInterval(t) }
  }, [showId, instStatus, reload])
  const findInstruments = async () => {
    try { const r = await api.findInstruments(showId); setAnalysis(a => a && { ...a, instruments_status: r.instruments_status }) }
    catch (e: any) { setError(e.message) }
  }

  // When the real lights are playing this show, the editor follows them and the transport controls them.
  const lightsPlaying = live.status?.show_id === showId && (live.status.state === 'playing' || live.status.state === 'paused')
  const lightsMark = useRef({ pos: 0, at: 0, playing: false })
  useEffect(() => {
    if (!lightsPlaying || !live.status) return
    lightsMark.current = { pos: live.status.position, at: performance.now(), playing: live.status.state === 'playing' }
    if (live.status.state !== 'playing') setTime(live.status.position)
  }, [live.status, lightsPlaying])
  useEffect(() => {
    if (!lightsPlaying) return
    audio.current?.pause(); wantPlaying.current = false; setPlaying(false)
    let raf = 0
    const tick = () => {
      const m = lightsMark.current
      if (m.playing) setTime(m.pos + Math.min(0.6, (performance.now() - m.at) / 1000))
      raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [lightsPlaying])

  // playback clock (browser preview)
  const wantPlaying = useRef(false)          // the user pressed Play (used to recover from browser stalls)
  const safePlay = (a: HTMLAudioElement) => {
    a.play().catch(err => {
      // AbortError happens when a seek interrupts play(); 'seeked' will restart it
      if (err?.name !== 'AbortError') { wantPlaying.current = false; setPlaying(false); setError('Audio could not play: ' + err.message) }
    })
  }
  useEffect(() => {
    if (!playing) return
    let raf = 0
    const tick = () => {
      const a = audio.current
      if (a) {
        const { on, range: r } = loopRef.current
        if (on && r && (a.currentTime >= r.end || a.currentTime < r.start - 0.5)) a.currentTime = r.start
        // watchdog: if the browser stopped on its own (e.g. a stall after a seek), start again
        if (wantPlaying.current && a.paused && !a.seeking && !a.ended) safePlay(a)
        setTime(a.currentTime)
      }
      raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [playing])

  const togglePlay = useCallback(() => {
    const a = audio.current
    if (!a) return
    if (a.paused) {
      const { on, range: r } = loopRef.current
      if (on && r && (a.currentTime < r.start || a.currentTime >= r.end - 0.05)) a.currentTime = r.start
      playFrom.current = a.currentTime
      wantPlaying.current = true
      safePlay(a); setPlaying(true)
    } else { wantPlaying.current = false; a.pause(); setPlaying(false) }
  }, [])

  // Stop: pause and go back to the loop start, or to where Play was pressed
  const stop = useCallback(() => {
    const a = audio.current
    if (!a) return
    wantPlaying.current = false
    a.pause(); setPlaying(false)
    const { on, range: r } = loopRef.current
    a.currentTime = on && r ? r.start : playFrom.current
    setTime(a.currentTime)
  }, [])

  const toStart = () => {
    if (lightsPlaying) { seek(loop && range ? range.start : 0); return }
    const a = audio.current
    if (!a) return
    a.currentTime = loop && range ? range.start : 0
    playFrom.current = a.currentTime
    setTime(a.currentTime)
  }

  const toggleLoop = () => {
    if (!loop && !range && analysis) {
      // nothing selected: loop the section under the playhead
      const s = analysis.sections.find(x => time >= x.start && time < x.end)
      if (s) setRange({ start: s.start, end: s.end })
    }
    setLoop(l => !l)
  }

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      // Ignore shortcuts only while typing. Checkboxes, sliders and buttons keep focus after a click,
      // and Space used to toggle them instead of playing.
      const el = e.target as HTMLElement
      const NOT_TEXT = ['checkbox', 'radio', 'range', 'button', 'submit', 'color', 'file']
      const typing = el.tagName === 'TEXTAREA' || el.tagName === 'SELECT' || el.isContentEditable
        || (el.tagName === 'INPUT' && !NOT_TEXT.includes((el as HTMLInputElement).type))
      if (typing) return
      if (e.code === 'Space') {
        e.preventDefault()
        if (el !== document.body) el.blur?.()          // so the focused control doesn't also react on key-up
        playPause()
      }
      if (e.key === 'Escape') { setRange(null); setLoop(false) }
      if (e.key === 'l' || e.key === 'L') toggleLoop()
      if (e.key === 'Home') toStart()
      if (!e.ctrlKey && !e.metaKey && !e.altKey) {
        if (e.key === '-' || e.key === '_') setZoom(zoom / 1.5)
        if (e.key === '=' || e.key === '+') setZoom(zoom * 1.5)
        if (e.key === '0') setZoom(fitZoom)
      }
      if ((e.key === 'Delete' || e.key === 'Backspace') && selected) { e.preventDefault(); removeEffect(selected) }
      else if ((e.key === 'Delete' || e.key === 'Backspace') && selLabel) { e.preventDefault(); removeLabel(selLabel) }
      if ((e.ctrlKey || e.metaKey) && e.key === 'z') { e.preventDefault(); undo() }
      if ((e.ctrlKey || e.metaKey) && e.key === 'c' && selected && show) {
        clipboard.current = show.effects.find(x => x.id === selected) ?? null
      }
      if ((e.ctrlKey || e.metaKey) && e.key === 'v' && clipboard.current && show) {
        e.preventDefault()
        const src = clipboard.current, len = src.end - src.start
        const at = range && time >= range.start && time <= range.end ? range.start : time
        const fx = { ...src, id: uid('fx_'), start: at, end: Math.min(show.duration, at + len) }
        commit({ ...show, effects: [...show.effects, fx] }); setSelected(fx.id)
      }
      if ((e.ctrlKey || e.metaKey) && e.key === 'd' && selected && show) {
        e.preventDefault()
        const src = show.effects.find(x => x.id === selected)
        if (src) duplicate(src)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  const seek = (t: number) => {
    const c = Math.max(0, Math.min(t, show?.duration ?? t))
    // jumping outside the loop region means "go there": stop looping (keep the highlight)
    if (loop && range && (c < range.start - 0.05 || c > range.end + 0.05)) setLoop(false)
    if (lightsPlaying) {
      api.action('seek', c).catch(e => setError(e.message))
      lightsMark.current = { ...lightsMark.current, pos: c, at: performance.now() }
    } else if (audio.current) {
      audio.current.currentTime = c
    }
    setTime(c)
  }
  // transport works on the real lights while they are playing this show, otherwise on the preview
  const playPause = () => {
    if (lightsPlaying) api.action(live.status?.state === 'playing' ? 'pause' : 'resume').catch(e => setError(e.message))
    else togglePlay()
  }
  const stopAll = () => { if (lightsPlaying) api.action('stop').catch(e => setError(e.message)); else stop() }
  const isPlaying = lightsPlaying ? live.status?.state === 'playing' : playing

  // ---- editing (optimistic, debounced save) ----
  const commit = (next: Show) => {
    setShow(next)
    setSaving('saving')
    clearTimeout(saveTimer.current)
    saveTimer.current = window.setTimeout(async () => {
      try {
        const saved = await api.saveShow(next)
        setShow(cur => (cur ? { ...cur, updated: saved.updated } : cur))
        setSaving('saved')
        await loadFrames()
      } catch (e: any) { setSaving('error'); setError(e.message) }
    }, 350)
  }
  const updateEffect = (e: Effect) => show && commit({ ...show, effects: show.effects.map(x => (x.id === e.id ? e : x)) })
  const removeEffect = (id: string) => { if (show) { commit({ ...show, effects: show.effects.filter(x => x.id !== id) }); setSelected(null) } }
  const addEffect = (propId: string, t: number) => {
    if (!show) return
    const bar = analysis ? (60 / analysis.tempo) * 4 : 2
    // inside a highlighted range: fill the range; otherwise 2 bars
    const inRange = range && t >= range.start - 0.05 && t <= range.end
    const start = inRange ? range!.start : t
    const end = inRange ? range!.end : Math.min(show.duration, t + bar * 2)
    const prop = setup.props.find(p => p.id === propId)
    const fx: Effect = { id: uid('fx_'), type: prop?.kind === 'relay' ? 'solid' : 'pulse', targets: [propId], start, end,
      layer: 0, blend: 'max', params: prop?.kind === 'relay' ? {} : { trigger: 'beat' }, note: '' }
    commit({ ...show, effects: [...show.effects, fx] })
    setSelected(fx.id); setTab('effect')
  }
  const duplicate = (e: Effect) => {
    if (!show) return
    const len = e.end - e.start
    const fx = { ...e, id: uid('fx_'), start: e.end, end: Math.min(show.duration, e.end + len) }
    commit({ ...show, effects: [...show.effects, fx] }); setSelected(fx.id)
  }
  // ---- track labels (the user's names for parts of the song) ----
  const addLabel = (t: number) => {
    if (!show) return
    const bar = analysis ? (60 / analysis.tempo) * 4 : 2
    const inRange = range && t >= range.start - 0.05 && t <= range.end
    const start = inRange ? range!.start : t
    const end = inRange ? range!.end : Math.min(show.duration, t + bar * 2)
    const l: TrackLabel = { id: uid('lbl_'), start, end, text: '' }
    commit({ ...show, labels: [...(show.labels ?? []), l] })
    setSelLabel(l.id); setEditLabel(l.id); setSelected(null)
  }
  const removeLabel = (id: string) => {
    if (!show) return
    commit({ ...show, labels: (show.labels ?? []).filter(x => x.id !== id) })
    setSelLabel(null)
  }
  const changeLabel = (l: TrackLabel) => {
    if (!show) return
    if (!l.text.trim()) { removeLabel(l.id); return }      // an empty name removes the label
    commit({ ...show, labels: (show.labels ?? []).map(x => (x.id === l.id ? { ...l, text: l.text.trim() } : x)) })
  }

  const undo = async () => {
    try { clearTimeout(saveTimer.current); setShow(await api.undo(showId)); await loadFrames() }
    catch (e: any) { setError(e.message) }
  }

  // ---- AI / auto design ----
  // expected AI cost; refreshed after each AI run (estimates use your past runs once there are some)
  const aiConfigured = !!system?.ai.configured
  const refreshEstimate = useCallback(() => {
    if (aiConfigured && analysis) api.aiEstimate(showId).then(setEstimate).catch(() => setEstimate(null))
  }, [showId, aiConfigured, !!analysis, system?.ai.model])
  useEffect(refreshEstimate, [refreshEstimate])
  const refsKey = (show?.references ?? []).join(',')
  useEffect(() => { if (saving === 'saved') refreshEstimate() }, [refsKey, saving === 'saved'])   // inspiration makes the prompt longer

  const runJob = async (start: () => Promise<Job>, onDone?: (j: Job) => void) => {
    setError('')
    try {
      clearTimeout(saveTimer.current)
      const j = await start()
      const fin = await waitJob(j.id, setJob)
      if (fin.status === 'done') { await reload(); onDone?.(fin) }
      else setError(fin.error)
      refreshEstimate()
      return fin
    } catch (e: any) { setError(e.message) }
  }
  const partOnly = !!range && onlyRange
  const design = (mode: 'rules' | 'ai') => {
    const what = partOnly ? `the effects in the highlighted part (${fmtTime(range!.start)}–${fmtTime(range!.end)})` : 'the current effects'
    if (show && show.effects.length && !keepExisting && !confirm(`Replace ${what}? (You can undo.)`)) return
    runJob(() => api.autodesign(showId, { mode, prompt, palette, keep_existing: keepExisting,
      selection: partOnly ? [range!.start, range!.end] : undefined }))
  }
  // pick a whole song of a mix: highlight it and go there
  const selectSong = (s: { start: number; end: number }) => { setRange({ start: s.start, end: s.end }); seek(s.start) }
  const songs = analysis?.songs ?? []
  const sendChat = async (msg: string) => {
    if (!msg.trim()) return
    setChat(c => [...c, { role: 'user', text: msg }])
    setChatInput('')
    const fin = await runJob(() => api.chat(showId, msg, range ? [range.start, range.end] : undefined))
    try { setChat(await api.chatHistory(showId)) }      // the server keeps the conversation
    catch {
      if (fin) setChat(c => [...c, fin.status === 'done'
        ? { role: 'ai', text: fin.result?.summary ?? 'Done.', cost: fin.result?.usage?.text }
        : { role: 'error', text: fin.error }])
    }
  }

  const playOnLights = async () => {
    wantPlaying.current = false
    audio.current?.pause(); setPlaying(false)
    try { await api.play({ show_id: showId }); if (time > 1) await api.action('seek', time) } catch (e: any) { setError(e.message) }
  }
  const stopLights = () => api.action('stop').catch(e => setError(e.message))

  // The timeline only re-renders when its data changes (not every frame while playing), so give it
  // callbacks that never change identity but always call the latest handlers.
  const latest = useRef({ seek, updateEffect, addEffect, setRange, setZoom, changeLabel, addLabel })
  latest.current = { seek, updateEffect, addEffect, setRange, setZoom, changeLabel, addLabel }
  const tl = useMemo(() => ({
    onSeek: (t: number) => latest.current.seek(t),
    onChange: (fx: Effect) => latest.current.updateEffect(fx),
    onAdd: (pid: string, t: number) => latest.current.addEffect(pid, t),
    onRange: (r: Range | null) => latest.current.setRange(r),
    onZoom: (z: number) => latest.current.setZoom(z),
    onSelect: (id: string | null) => { setSelected(id); if (id) { setTab('effect'); setSelLabel(null) } },
    labelChange: (l: TrackLabel) => latest.current.changeLabel(l),
    labelAdd: (t: number) => latest.current.addLabel(t),
    labelSelect: (id: string | null) => { setSelLabel(id); if (id) setSelected(null) },
  }), [])
  const labelProps = useMemo(() => ({
    selected: selLabel, editing: editLabel, onEdit: setEditLabel,
    onChange: tl.labelChange, onAdd: tl.labelAdd, onSelect: tl.labelSelect,
  }), [selLabel, editLabel, tl])

  if (!show) return <div className="page"><button onClick={onBack}>← Shows</button> {error || 'Loading…'}</div>
  const selEffect = show.effects.find(e => e.id === selected) ?? null
  const aiReady = system?.ai.configured
  const curSection = analysis?.sections.find(s => time >= s.start && time < s.end)

  return (
    <div className="editor">
      <div className="toolbar">
        <button onClick={onBack}>← Shows</button>
        <input className="title-input" value={show.name} onChange={e => commit({ ...show, name: e.target.value })} />
        {setups && setups.setups.length > 1 && (
          <label className="show-setup" title="The light setup this show is made for">💡
            <select value={setups.setups.some(x => x.id === showSetupId) ? showSetupId : setups.active}
              onChange={e => commit({ ...show, setup_id: e.target.value })}>
              {setups.setups.map(x => <option key={x.id} value={x.id}>{x.name}</option>)}
            </select>
          </label>
        )}
        <div className="transport">
          <button onClick={toStart} title="Go to start (Home)">⏮</button>
          <button className="primary play" onClick={playPause} title="Play / pause (Space)">{isPlaying ? '❚❚ Pause' : '▶ Play'}</button>
          <button onClick={stopAll} title="Stop and go back to where you started">■ Stop</button>
          <button className={loop ? 'on' : ''} onClick={toggleLoop}
            title={range ? 'Repeat the selected range (L)' : 'Repeat the current section (L). Drag across the timeline to choose a range.'}>🔁 Loop</button>
        </div>
        <span className="time">{fmtTimeFine(time)} / {fmtTime(show.duration)}</span>
        {songs.length > 1 && (
          <span className="song-chips" title="Songs in this mix: click to highlight one">
            {songs.map(sg => {
              const on = !!range && Math.abs(range.start - sg.start) < 0.05 && Math.abs(range.end - sg.end) < 0.05
              const here = time >= sg.start && time < sg.end
              return <button key={sg.index} className={'tiny' + (on ? ' on' : '') + (here ? ' here' : '')}
                onClick={() => selectSong(sg)} title={`Song ${sg.index + 1}: ${fmtTime(sg.start)}–${fmtTime(sg.end)}, ${Math.round(sg.tempo)} BPM`}>♪{sg.index + 1}</button>
            })}
          </span>
        )}
        {range && <span className="range-chip">{fmtTimeFine(range.start)}–{fmtTimeFine(range.end)}
          <button className="tiny" title="Name this part of the song (the AI is told about labels)" onClick={() => addLabel(range.start)}>🏷 Label</button>
          <button className="tiny" title="Clear selection (Esc)" onClick={() => { setRange(null); setLoop(false) }}>✕</button></span>}
        {curSection && <span className="badge">{curSection.label}</span>}
        <span className="spacer" />
        <span className="zoom" title="Time scale. Ctrl+scroll on the timeline zooms at the mouse; keys - / + / 0 (fit)">
          <button className="tiny" onClick={() => setZoom(zoom / 1.5)} disabled={zoom <= minZoom + 1e-6}>−</button>
          <input type="range" min={0} max={1000} value={Math.round(1000 * Math.log(zoom / minZoom) / Math.log(MAX_ZOOM / minZoom))}
            onChange={ev => setZoom(minZoom * Math.pow(MAX_ZOOM / minZoom, +ev.target.value / 1000))} />
          <button className="tiny" onClick={() => setZoom(zoom * 1.5)} disabled={zoom >= MAX_ZOOM}>+</button>
          <button className="tiny" onClick={() => setZoom(fitZoom)}>Fit</button>
          <span className="dim">{fmtSpan(viewW / zoom)}</span>
        </span>
        <label className="chk"><input type="checkbox" checked={snap} onChange={e => setSnap(e.target.checked)} />Snap</label>
        <label className="chk" title="Beat and bar lines across the lanes"><input type="checkbox" checked={grid} onChange={e => setGrid(e.target.checked)} />Grid</label>
        {analysis?.instruments && <label className="chk" title="Rows showing when drums, bass, vocals… play, and their hits. Snap also catches kick, snare, bass and vocal hits while they show.">
          <input type="checkbox" checked={showInst} onChange={e => { setShowInst(e.target.checked); localStorage.setItem('tl-instruments', e.target.checked ? '1' : '0') }} />Instruments</label>}
        <button onClick={undo} title="Ctrl+Z">↶ Undo</button>
        {lightsPlaying
          ? <button className="on" onClick={stopLights} title="Stop the real lights and audio">■ Stop lights</button>
          : <button onClick={playOnLights} title="Play through this computer's audio output and the real lights">💡 Play on lights</button>}
        <span className={'save ' + saving}>{saving === 'saving' ? 'Saving…' : saving === 'error' ? 'Save failed' : 'Saved'}</span>
      </div>
      <Overview analysis={analysis} duration={show.duration} time={time} range={range} loop={loop} onSeek={seek} />
      {error && <div className="error-bar" onClick={() => setError('')}>{error} ✕</div>}
      <audio ref={audio} src={`/api/shows/${showId}/audio`} preload="auto"
        onSeeked={() => { const a = audio.current; if (a && wantPlaying.current && a.paused) safePlay(a) }}
        onPause={() => { if (!wantPlaying.current) setPlaying(false) }}
        onEnded={() => {
          const { on, range: r } = loopRef.current
          if (on && r && audio.current) { audio.current.currentTime = r.start; safePlay(audio.current) }
          else { wantPlaying.current = false; setPlaying(false) }
        }} />
      {lightsPlaying && <div className="banner">💡 The real lights are playing this show — play, pause, stop and skipping now control the lights.</div>}

      <div className="editor-main">
        <div className="editor-left">
          <div className="preview-box">
            <Preview setup={setup} frame={frameAt(frames, time)} height="34vh" showNames={showNames} />
            <label className="chk preview-names" title="Show each light's name on the preview">
              <input type="checkbox" checked={showNames}
                onChange={ev => { setShowNames(ev.target.checked); localStorage.setItem('preview-names', ev.target.checked ? '1' : '0') }} />
              Light names
            </label>
          </div>
          {analysisStatus && analysisStatus !== 'ready' && (
            <div className="banner">{analysisStatus === 'running' ? 'Analyzing song (beats, sections, energy)…' : `Analysis: ${analysisStatus}`}
              {analysisStatus.startsWith('error') && <button onClick={() => api.reanalyze(showId).then(() => setAnalysisStatus('running'))}>Retry</button>}
            </div>
          )}
          {analysis && (instStatus === 'queued' || instStatus === 'running') && (
            <div className="banner inst-status">🥁 {instStatus === 'running' ? 'Finding the instruments (drums, bass, vocals, piano, guitar)… about a minute.' : 'Waiting to find the instruments (one song at a time)…'} You can keep working.</div>
          )}
          {analysis && instStatus.startsWith('error') && (
            <div className="banner inst-status">Couldn't find the instruments: {instStatus.slice(7)} <button onClick={findInstruments}>Retry</button></div>
          )}
          {analysis && instStatus === 'missing' && (
            <div className="banner inst-status">This song hasn't been split into instruments yet. <button onClick={findInstruments}>🥁 Find instruments</button></div>
          )}
          <Timeline setup={setup} show={show} analysis={analysis} clock={clock} zoom={zoom} snap={snap} follow={!!isPlaying} showInstruments={showInst}
            onZoom={tl.onZoom} onViewport={setViewW} label={labelProps}
            selected={selected} onSeek={tl.onSeek} onSelect={tl.onSelect}
            onChange={tl.onChange} onAdd={tl.onAdd} range={range} onRange={tl.onRange} loop={loop} grid={grid} />
          <p className="hint pad">Drag across the ruler, the waveform or empty lane space (or Shift+drag anywhere) to highlight a part: the AI chat changes only that part · 🔁 / L loops it · Esc clears · double-click a section to select it · double-click a lane to add an effect (fills the range if inside it) · Ctrl+C/V copy/paste · Ctrl+D duplicate · Space = play</p>
        </div>

        <aside className="sidebar">
          <div className="tabs">
            <button className={tab === 'design' ? 'on' : ''} onClick={() => setTab('design')}>Auto-design</button>
            <button className={tab === 'chat' ? 'on' : ''} onClick={() => setTab('chat')}>AI chat</button>
            <button className={tab === 'effect' ? 'on' : ''} onClick={() => setTab('effect')}>Effect</button>
          </div>

          {tab === 'design' && (
            <div className="panel">
              <label>Palette</label>
              <div className="palettes">
                {system && Object.entries(system.palettes).map(([name, cols]) => (
                  <button key={name} className="palette-btn" title={name} onClick={() => setPalette(cols)}>
                    {cols.map((c, i) => <span key={i} style={{ background: c }} />)}<em>{name.replace('_', ' ')}</em>
                  </button>
                ))}
              </div>
              <div className="colors">
                {palette.map((c, i) => (
                  <span key={i} className="swatch-edit">
                    <input type="color" value={c} onChange={e => setPalette(p => p.map((x, j) => (j === i ? e.target.value : x)))} />
                    <button className="x" onClick={() => setPalette(p => p.filter((_, j) => j !== i))}>×</button>
                  </span>
                ))}
                <button onClick={() => setPalette(p => [...p, '#ffffff'])}>+</button>
              </div>
              <label>Style (for AI)</label>
              <textarea rows={3} placeholder="e.g. classy warm white with red accents, build up to a huge last chorus"
                value={prompt} onChange={e => setPrompt(e.target.value)} />
              <Inspiration chosen={show.references ?? []} disabled={busy}
                onChange={ids => commit({ ...show, references: ids })} />
              {range && <label className="chk only-range"><input type="checkbox" checked={onlyRange} onChange={e => setOnlyRange(e.target.checked)} />
                Only the highlighted part ({fmtTime(range.start)}–{fmtTime(range.end)}): the rest stays as it is</label>}
              <label className="chk"><input type="checkbox" checked={keepExisting} onChange={e => setKeepExisting(e.target.checked)} />Keep existing effects</label>
              <div className="row actions">
                <button className="primary" disabled={busy || !analysis || !aiReady} onClick={() => design('ai')}
                  title={aiReady ? '' : 'Add an OpenAI key in .env or on the Setup page'}>✨ AI design</button>
                <button disabled={busy || !analysis} onClick={() => design('rules')}>⚡ Quick design (no AI)</button>
              </div>
              {aiReady && estimate && <CostLine e={estimate.design} model={estimate.model} what="AI design" />}
              {!aiReady && <p className="hint">AI needs an OpenAI key: put it in <code>.env</code> or on the Setup page. Quick design works offline.</p>}
              {analysis && (
                <div className="song-info">
                  {(analysis.songs?.length ?? 0) > 1
                    ? <b>Mix of {analysis.songs!.length} songs</b> : <b>{Math.round(analysis.tempo)} BPM</b>} · {analysis.sections.length} sections · {analysis.accents.length} accents
                  <ul>{analysis.sections.map(s => {
                    const song = analysis.songs?.find(x => x.index === s.song)
                    const first = (analysis.songs?.length ?? 0) > 1 && song && Math.abs(song.start - s.start) < 0.01
                    return [
                      first && <li key={'song' + song.index} className="song-head" onClick={() => selectSong(song)} title="Highlight this song">♪ Song {song.index + 1} · {Math.round(song.tempo)} BPM · {fmtTime(song.end - song.start)}</li>,
                      <li key={s.index} onClick={() => seek(s.start)}>
                        <span className={'lvl ' + s.level} />{fmtTime(s.start)} {s.label} <span className="dim">{s.group} · {s.bars} bars</span>
                      </li>]
                  })}</ul>
                </div>
              )}
              <JobLog job={job} />
            </div>
          )}

          {tab === 'chat' && (
            <div className="panel chat">
              <div className="chat-log">
                {chat.length === 0 && <p className="hint">Ask for changes in plain words. The AI knows the song structure, where every light is on your house, your current effects and your labels. Drag across the timeline first (Shift+drag over effects) to change just that part, or name a label (“make the sleigh bells twinkle”). Add labels by double-clicking the Labels row on the timeline.</p>}
                {chat.map((m, i) => <div key={i} className={'msg ' + m.role}>{m.text}{m.cost && <div className="cost-used">{m.cost}</div>}</div>)}
                {busy && job && <div className="msg ai dim">{job.kind === 'design' ? 'Designing the show… ' : ''}{job.log[job.log.length - 1] ?? 'Thinking…'}</div>}
              </div>
              {chat.length > 0 && !busy && <button className="small clear-chat" onClick={async () => {
                if (confirm('Clear this conversation? (The show itself stays as it is.)')) setChat(await api.clearChat(showId))
              }}>Clear conversation</button>}
              <div className="chips">{QUICK_PROMPTS.map(q => <button key={q} disabled={busy || !aiReady} onClick={() => sendChat(q)}>{q}</button>)}</div>
              {(show.labels?.length ?? 0) > 0 && (
                <div className="label-chips" title="Click a label to highlight that part, so a message changes just that part. You can also just mention a label by name.">
                  <span className="dim">Your labels:</span>
                  {[...show.labels!].sort((a, b) => a.start - b.start).map(l => (
                    <button key={l.id} className="tag-chip" style={{ background: labelColor(l.text) }}
                      onClick={() => { setRange({ start: l.start, end: l.end }); seek(l.start) }}>{l.text}</button>
                  ))}
                </div>
              )}
              {range && <div className="range-note">Only the highlighted part can change: {fmtTimeFine(range.start)}–{fmtTimeFine(range.end)}</div>}
              <form onSubmit={e => { e.preventDefault(); sendChat(chatInput) }} className="chat-input">
                <input value={chatInput} disabled={busy || !aiReady} onChange={e => setChatInput(e.target.value)}
                  placeholder={aiReady ? 'e.g. make the bridge purple and slow' : 'Add an OpenAI key to use chat'} />
                <button className="primary" disabled={busy || !aiReady}>Send</button>
              </form>
              {aiReady && estimate && <CostLine e={estimate.chat} model={estimate.model} what="each message" />}
            </div>
          )}

          {tab === 'effect' && (
            <div className="panel">
              {selEffect ? (
                <Inspector effect={selEffect} instruments={analysis?.instruments} setup={setup} catalog={catalog} palette={show.palette}
                  onChange={updateEffect} onDelete={() => removeEffect(selEffect.id)} onDuplicate={() => duplicate(selEffect)} />
              ) : <p className="hint">Select an effect on the timeline, or double-click a lane to add one.</p>}
            </div>
          )}
        </aside>
      </div>
    </div>
  )
}

/** "12 s on screen" / "3:20 on screen" */
function fmtSpan(s: number): string {
  if (s < 60) return `${s < 10 ? s.toFixed(1) : Math.round(s)} s on screen`
  const m = Math.floor(s / 60), r = Math.round(s % 60)
  return `${m}:${String(r).padStart(2, '0')} on screen`
}

function CostLine({ e, model, what }: { e: CostEstimate; model: string; what: string }) {
  return (
    <div className="cost-line" title={`Estimated from ${e.basis}. Prices for ${model} can be changed in Settings.`}>
      💲 {what}: {fmtEstimate(e)} <span className="dim">· {e.basis}</span>
    </div>
  )
}

function JobLog({ job }: { job: Job | null }) {
  if (!job) return null
  return (
    <div className={'job ' + job.status}>
      {job.log.slice(-8).map((l, i) => <div key={i}>{l}</div>)}
      {job.status === 'running' && <div className="dim">Working…</div>}
      {job.status === 'done' && <div className="ok">✓ {job.result?.summary}</div>}
      {job.status === 'done' && job.result?.usage && <div className="cost-used">{job.result.usage.text}</div>}
      {job.status === 'error' && <div className="err">{job.error}</div>}
    </div>
  )
}

function fmtTimeFine(t: number): string {
  if (!isFinite(t)) return '0:00.0'
  const m = Math.floor(t / 60), s = t - m * 60
  return `${m}:${s.toFixed(1).padStart(4, '0')}`
}
