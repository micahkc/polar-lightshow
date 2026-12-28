import { memo, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useClock, type Clock } from './clock'
import { labelColor, type Analysis, type Effect, type Setup, type Show, type TrackLabel } from './api'

export const LABEL_W = 130
const LANE_ROW = 22
const GRID_TOP = 27 + 23 + 23 + 49   // ruler + sections + labels + waveform rows (incl. 1px borders)
const INST_ROW = 18

/** Instrument rows (when the song was split into instruments): when each plays, and its hits. */
const INST_ROWS: { part: string; label: string; color: string; hits: { name: string; color: string; h: number }[] }[] = [
  { part: 'drums', label: 'Drums', color: '#ef5350', hits: [
    { name: 'kick', color: '#ff6b6b', h: 1 }, { name: 'snare', color: '#ffffff', h: 0.65 }, { name: 'hihat', color: '#f4c542', h: 0.3 }] },
  { part: 'bass', label: 'Bass', color: '#ff8a50', hits: [{ name: 'bass', color: '#ffb38a', h: 0.8 }] },
  { part: 'vocals', label: 'Vocals', color: '#64b5f6', hits: [{ name: 'vocals', color: '#bbdefb', h: 0.8 }] },
  { part: 'piano', label: 'Piano', color: '#ce93d8', hits: [{ name: 'piano', color: '#f3d5f8', h: 0.8 }] },
  { part: 'guitar', label: 'Guitar', color: '#81c784', hits: [{ name: 'guitar', color: '#c8e6c9', h: 0.8 }] },
  { part: 'melody', label: 'Other melody', color: '#ffd54f', hits: [{ name: 'melody', color: '#fff3c4', h: 0.8 }] },
]

const SECTION_COLORS: Record<string, string> = {
  intro: '#22405f', verse: '#1d5a3b', chorus: '#8e1d2c', bridge: '#7a5b14', outro: '#22405f',
}
const FX_COLORS: Record<string, string> = {
  solid: '#5c6bc0', fade: '#7e57c2', pulse: '#ef5350', color_step: '#ab47bc', chase: '#26a69a',
  rainbow: '#ec407a', twinkle: '#42a5f5', strobe: '#ffca28', audio: '#66bb6a', wipe: '#29b6f6', flicker: '#ff7043',
}

export interface Range { start: number; end: number }

/** Re-renders only when its data changes; the playhead follows the clock on its own. */
export const Timeline = memo(TimelineView)

function TimelineView({ setup, show, analysis, clock, zoom, snap, selected, onSeek, onSelect, onChange, onAdd, follow, range, onRange, loop, grid, onZoom, onViewport, label, showInstruments = true }: {
  setup: Setup; show: Show; analysis: Analysis | null; clock: Clock; zoom: number; snap: boolean
  selected: string | null; follow: boolean; range: Range | null; loop: boolean; grid: boolean
  onSeek: (t: number) => void; onSelect: (id: string | null) => void
  onChange: (e: Effect) => void; onAdd: (propId: string, t: number) => void
  onRange: (r: Range | null) => void
  onZoom?: (z: number) => void                 // Ctrl/⌘ + wheel asks for a new zoom (px per second)
  onViewport?: (trackWidthPx: number) => void  // visible track width, so the editor can "fit" the song
  showInstruments?: boolean                    // rows for drums / bass / vocals… (if the song has them)
  label: {                                     // the user's named parts of the song
    selected: string | null; editing: string | null
    onSelect: (id: string | null) => void; onEdit: (id: string | null) => void
    onChange: (l: TrackLabel) => void; onAdd: (t: number) => void
  }
}) {
  const scroller = useRef<HTMLDivElement>(null)

  // ---- zoom: keep a point in place (the mouse for Ctrl+wheel, else the playhead or the middle)
  const zoomAnchor = useRef<{ t: number; x: number } | null>(null)
  const prevZoom = useRef(zoom)
  useLayoutEffect(() => {
    const s = scroller.current
    const old = prevZoom.current
    prevZoom.current = zoom
    if (!s || old === zoom) return
    let a = zoomAnchor.current
    zoomAnchor.current = null
    const time = clock.get()
    if (!a) {
      const playX = LABEL_W + time * old - s.scrollLeft
      a = playX >= LABEL_W && playX <= s.clientWidth
        ? { t: time, x: playX }
        : { t: (s.scrollLeft + (s.clientWidth - LABEL_W) / 2) / old, x: LABEL_W + (s.clientWidth - LABEL_W) / 2 }
    }
    s.scrollLeft = Math.max(0, LABEL_W + a.t * zoom - a.x)
  }, [zoom])
  const zoomRef = useRef({ zoom, onZoom })
  zoomRef.current = { zoom, onZoom }
  useEffect(() => {
    const s = scroller.current
    if (!s) return
    const onWheel = (e: WheelEvent) => {
      const { zoom: z, onZoom: cb } = zoomRef.current
      if (!(e.ctrlKey || e.metaKey) || !cb) return
      e.preventDefault()                       // don't zoom the whole page
      const r = s.getBoundingClientRect()
      const x = Math.max(LABEL_W, e.clientX - r.left)
      zoomAnchor.current = { t: (x + s.scrollLeft - LABEL_W) / z, x }
      cb(z * Math.exp(-e.deltaY * 0.0025))
    }
    s.addEventListener('wheel', onWheel, { passive: false })
    return () => s.removeEventListener('wheel', onWheel)
  }, [])
  useEffect(() => {
    const s = scroller.current
    if (!s || !onViewport) return
    const ro = new ResizeObserver(() => onViewport(s.clientWidth - LABEL_W))
    ro.observe(s)
    return () => ro.disconnect()
  }, [onViewport])
  const wave = useRef<HTMLCanvasElement>(null)
  const [draft, setDraft] = useState<Effect | null>(null)
  const dragRef = useRef<{ mode: 'move' | 'l' | 'r'; x0: number; orig: Effect; moved: boolean } | null>(null)
  // range (loop region) dragging on the ruler / waveform
  const rangeDrag = useRef<{ mode: 'new' | 'start' | 'end'; x0: number; t0: number; moved: boolean; lane: boolean } | null>(null)
  const duration = show.duration || analysis?.duration || 60
  const width = duration * zoom

  // ---- labels: drag to move, drag an edge to resize, double-click to rename
  const [labelDraft, setLabelDraft] = useState<TrackLabel | null>(null)
  const labelDrag = useRef<{ mode: 'move' | 'l' | 'r'; x0: number; orig: TrackLabel; moved: boolean } | null>(null)
  const labels = (show.labels ?? []).map(l => (labelDraft && l.id === labelDraft.id ? labelDraft : l))
  const startLabelDrag = (e: React.PointerEvent, l: TrackLabel) => {
    if (label.editing === l.id) return
    e.stopPropagation()
    label.onSelect(l.id)
    const el = e.currentTarget as HTMLElement
    const r = el.getBoundingClientRect()
    const edge = Math.min(8, r.width / 4)
    const mode = e.clientX - r.left < edge ? 'l' : r.right - e.clientX < edge ? 'r' : 'move'
    labelDrag.current = { mode, x0: e.clientX, orig: l, moved: false }
    el.setPointerCapture(e.pointerId)
  }
  const moveLabelDrag = (e: React.PointerEvent) => {
    const d = labelDrag.current
    if (!d) return
    if (Math.abs(e.clientX - d.x0) > 2) d.moved = true
    if (!d.moved) return
    const dt = (e.clientX - d.x0) / zoom
    const o = d.orig
    let { start, end } = o
    if (d.mode === 'move') {
      const len = o.end - o.start
      start = Math.max(0, Math.min(duration - len, snapT(o.start + dt)))
      end = start + len
    } else if (d.mode === 'l') start = Math.min(snapT(o.start + dt), o.end - 0.1)
    else end = Math.max(snapT(o.end + dt), o.start + 0.1)
    setLabelDraft({ ...o, start: Math.max(0, start), end: Math.min(duration, end) })
  }
  const endLabelDrag = () => {
    const d = labelDrag.current
    labelDrag.current = null
    if (d?.moved && labelDraft) label.onChange(labelDraft)
    setLabelDraft(null)
  }

  const ins = analysis?.instruments
  const instRows = useMemo(() => (showInstruments && ins ? INST_ROWS.filter(r => ins.phrases[r.part]?.length || r.hits.some(h => ins.hits[h.name]?.length)) : []),
    [ins, showInstruments])
  const gridTop = GRID_TOP + instRows.length * (INST_ROW + 1)
  // snap to beats, and with the instrument rows showing also to kick / snare / bass / vocal hits
  const beats = useMemo(() => {
    const b = analysis?.beats ?? []
    if (!instRows.length || !ins) return b
    const extra = ['kick', 'snare', 'bass', 'vocals'].flatMap(n => ins.hits[n] ?? [])
    return [...b, ...extra].sort((x, y) => x - y)
  }, [analysis, instRows, ins])
  const snapT = (t: number) => {
    if (!snap || !beats.length) return Math.max(0, Math.min(duration, t))
    let best = t, bd = Infinity
    // binary search nearest beat
    let lo = 0, hi = beats.length - 1
    while (lo < hi) { const m = (lo + hi) >> 1; if (beats[m] < t) lo = m + 1; else hi = m }
    for (const i of [lo - 1, lo]) if (i >= 0 && i < beats.length && Math.abs(beats[i] - t) < bd) { bd = Math.abs(beats[i] - t); best = beats[i] }
    if (Math.abs(0 - t) < bd) best = 0
    if (Math.abs(duration - t) < Math.abs(best - t)) best = duration
    return best
  }

  // effects with the in-progress drag applied
  const effects = useMemo(() => show.effects.map(e => (draft && e.id === draft.id ? draft : e)), [show.effects, draft])

  // lane layout: each prop gets one row per layer used
  const gridCanvas = useRef<HTMLCanvasElement>(null)
  const lanes = useMemo(() => setup.props.map(p => {
    const fx = effects.filter(e => e.targets.includes(p.id))
    const layers = [...new Set(fx.map(e => e.layer))].sort((a, b) => a - b)
    return { prop: p, fx, layers: layers.length ? layers : [0] }
  }), [setup.props, effects])

  const lanesHeight = lanes.reduce((a, l) => a + l.layers.length * LANE_ROW + 4 + 1, 0)

  // beat grid across the lanes: bar lines strong, beat lines faint.
  // Only the visible part is drawn (a canvas as wide as the whole song is too big for the GPU,
  // and the browser then repainted it on every frame while playing). Redrawn on scroll and zoom.
  useEffect(() => {
    const c = gridCanvas.current
    const s = scroller.current
    if (!c || !s || !analysis || !grid) return
    let raf = 0
    const draw = () => {
      raf = 0
      const viewW = Math.max(1, s.clientWidth - LABEL_W)
      const x0 = s.scrollLeft                          // track pixels hidden to the left
      c.style.left = `${LABEL_W + x0}px`
      c.style.width = `${viewW}px`
      if (c.width !== viewW) c.width = viewW
      if (c.height !== Math.max(1, lanesHeight)) c.height = Math.max(1, lanesHeight)
      const g = c.getContext('2d')!
      g.clearRect(0, 0, c.width, c.height)
      const t0 = x0 / zoom, t1 = (x0 + viewW) / zoom
      const line = (arr: number[]) => {
        for (const b of arr) if (b >= t0 && b <= t1) g.fillRect(Math.round(b * zoom - x0), 0, 1, c.height)
      }
      if (zoom * (60 / (analysis.tempo || 120)) > 7) { g.fillStyle = 'rgba(255,255,255,0.05)'; line(analysis.beats) }
      g.fillStyle = 'rgba(255,255,255,0.13)'; line(analysis.downbeats)
      g.fillStyle = 'rgba(244,197,66,0.35)'; line(analysis.sections.map(x => x.start))
    }
    const schedule = () => { if (!raf) raf = requestAnimationFrame(draw) }
    draw()
    s.addEventListener('scroll', schedule, { passive: true })
    const ro = new ResizeObserver(schedule)
    ro.observe(s)
    return () => { s.removeEventListener('scroll', schedule); ro.disconnect(); if (raf) cancelAnimationFrame(raf) }
  }, [analysis, zoom, width, lanesHeight, grid])

  // waveform / energy + beat grid
  useEffect(() => {
    const c = wave.current
    if (!c || !analysis) return
    const h = 48
    c.width = Math.min(30000, Math.ceil(width))
    c.height = h
    const g = c.getContext('2d')!
    const sx = c.width / width
    g.clearRect(0, 0, c.width, h)
    const env = analysis.energy, low = analysis.low, rate = analysis.envelope_rate
    const path = (arr: number[], color: string) => {
      g.beginPath(); g.moveTo(0, h)
      for (let i = 0; i < arr.length; i++) g.lineTo((i / rate) * zoom * sx, h - arr[i] * (h - 4))
      g.lineTo(width * sx, h); g.closePath(); g.fillStyle = color; g.fill()
    }
    path(env, 'rgba(160,220,190,0.40)')
    path(low.map(v => v * 0.6), 'rgba(255,80,100,0.40)')
    const pxPerBeat = zoom * (60 / (analysis.tempo || 120))
    if (pxPerBeat > 6) {
      g.fillStyle = 'rgba(255,255,255,0.18)'
      for (const b of analysis.beats) g.fillRect(b * zoom * sx, h - 10, 1, 10)
    }
    g.fillStyle = 'rgba(255,255,255,0.5)'
    for (const b of analysis.downbeats) g.fillRect(b * zoom * sx, h - 16, 1, 16)
    g.fillStyle = 'rgba(244,197,66,0.95)'
    for (const a of analysis.accents) g.fillRect(a * zoom * sx - 1, 0, 2, 6)
  }, [analysis, zoom, width])

  // keep the playhead in view while playing (listens to the clock directly: no re-render per frame)
  useEffect(() => {
    if (!follow) return
    const keep = () => {
      const s = scroller.current
      if (!s) return
      const x = LABEL_W + clock.get() * zoom
      if (x > s.scrollLeft + s.clientWidth - 80 || x < s.scrollLeft + LABEL_W) s.scrollLeft = x - LABEL_W - 120
    }
    keep()
    return clock.subscribe(keep)
  }, [clock, zoom, follow])

  const tAt = (clientX: number) => {
    const s = scroller.current!
    const r = s.getBoundingClientRect()
    return (clientX - r.left + s.scrollLeft - LABEL_W) / zoom
  }

  const rangeDown = (e: React.PointerEvent) => {
    if (e.button !== 0) return
    const lane = (e.currentTarget as HTMLElement).dataset.lane === '1'
    if (lane && e.target !== e.currentTarget && !e.shiftKey) return   // on an effect: that's moving the effect
    const t = tAt(e.clientX)
    const edge = 7 / zoom
    let mode: 'new' | 'start' | 'end' = 'new'
    if (range && Math.abs(t - range.start) < edge) mode = 'start'
    else if (range && Math.abs(t - range.end) < edge) mode = 'end'
    rangeDrag.current = { mode, x0: e.clientX, t0: t, moved: false, lane }
    ;(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId)
  }
  const rangeMove = (e: React.PointerEvent) => {
    const d = rangeDrag.current
    if (!d) return
    if (Math.abs(e.clientX - d.x0) > 3) d.moved = true
    if (!d.moved) return
    const t = snapT(tAt(e.clientX))
    if (d.mode === 'new') {
      const a = snapT(d.t0)
      if (Math.abs(t - a) > 0.05) onRange({ start: Math.min(a, t), end: Math.max(a, t) })
    } else if (range) {
      const r = d.mode === 'start' ? { start: t, end: range.end } : { start: range.start, end: t }
      onRange({ start: Math.min(r.start, r.end), end: Math.max(r.start, r.end) })
    }
  }
  const rangeUp = () => {
    const d = rangeDrag.current
    rangeDrag.current = null
    if (d && !d.moved) {             // plain click = move the playhead (and, on a lane, deselect the effect)
      if (d.lane) onSelect(null)
      onSeek(d.t0)
    }
  }

  // ruler ticks: pick a spacing that leaves ~70px between labels
  const tickStep = [1, 2, 5, 10, 15, 30, 60, 120, 300].find(s => s * zoom >= 70) ?? 600
  const ticks = useMemo(() => {
    const out: number[] = []
    for (let t = 0; t <= duration; t += tickStep) out.push(t)
    return out
  }, [duration, tickStep])

  const startDrag = (e: React.PointerEvent, fx: Effect) => {
    if (e.shiftKey) return                 // Shift-drag over effects highlights a range instead (the lane handles it)
    e.stopPropagation()
    onSelect(fx.id)
    const el = e.currentTarget as HTMLElement
    const r = el.getBoundingClientRect()
    const edge = Math.min(8, r.width / 4)
    const mode = e.clientX - r.left < edge ? 'l' : r.right - e.clientX < edge ? 'r' : 'move'
    dragRef.current = { mode, x0: e.clientX, orig: fx, moved: false }
    el.setPointerCapture(e.pointerId)
  }
  const moveDrag = (e: React.PointerEvent) => {
    const d = dragRef.current
    if (!d) return
    const dt = (e.clientX - d.x0) / zoom
    if (Math.abs(e.clientX - d.x0) > 2) d.moved = true
    if (!d.moved) return
    const o = d.orig
    let { start, end } = o
    if (d.mode === 'move') {
      const len = o.end - o.start
      start = snapT(o.start + dt)
      start = Math.max(0, Math.min(duration - len, start))
      end = start + len
    } else if (d.mode === 'l') start = Math.min(snapT(o.start + dt), o.end - 0.1)
    else end = Math.max(snapT(o.end + dt), o.start + 0.1)
    setDraft({ ...o, start: round(start), end: round(end) })
  }
  const endDrag = () => {
    const d = dragRef.current
    dragRef.current = null
    if (d?.moved && draft) onChange(draft)
    setDraft(null)
  }

  const secs = analysis?.sections ?? []
  return (
    <div className="timeline" ref={scroller}>
      <div style={{ width: width + LABEL_W, position: 'relative' }}>
        {/* time ruler: click = seek, drag = select a range to loop */}
        <div className="tl-row ruler" style={{ height: 26 }}>
          <div className="tl-label ruler-label">{range ? `${fmt(range.start)}–${fmt(range.end)}` : 'Drag to select'}</div>
          <div className="tl-track" onPointerDown={rangeDown} onPointerMove={rangeMove} onPointerUp={rangeUp}
            title="Click to move the playhead · drag to select a range (then press loop)">
            {ticks.map(t => (
              <div key={t} className="tick" style={{ left: t * zoom }}><span>{fmtTick(t)}</span></div>
            ))}
            {range && <div className={'ruler-range' + (loop ? ' looping' : '')} style={{ left: range.start * zoom, width: (range.end - range.start) * zoom }} />}
            <Playhead clock={clock} zoom={zoom} className="playhead-head" offset={0} />
          </div>
        </div>
        {/* sections */}
        <div className="tl-row" style={{ height: 22 }}>
          <div className="tl-label">Sections</div>
          <div className="tl-track" onClick={e => onSeek(tAt(e.clientX))}>
            {secs.map(s => (
              <div key={s.index} className="tl-section" title={`${s.label} · ${s.level} energy · group ${s.group}\nDouble-click to select this section`}
                onDoubleClick={e => { e.stopPropagation(); onRange({ start: s.start, end: s.end }) }}
                style={{ left: s.start * zoom, width: (s.end - s.start) * zoom, background: SECTION_COLORS[s.label] ?? '#444' }}>
                {s.label} <span className="dim">{s.group}</span>
              </div>
            ))}
          </div>
        </div>
        {/* labels: the user's names for parts of the song (the AI uses them) */}
        <div className="tl-row" style={{ height: 22 }}>
          <div className="tl-label" title="Your names for parts of the song. The AI is told about them, so you can say e.g. 'make the sleigh bells twinkle'.">Labels</div>
          <div className="tl-track tl-labels" title="Double-click to add a label (fills the highlighted range if you click inside it)"
            onClick={e => { if (e.target === e.currentTarget) { label.onSelect(null); onSeek(tAt(e.clientX)) } }}
            onDoubleClick={e => { if (e.target === e.currentTarget) label.onAdd(snapT(tAt(e.clientX))) }}>
            {labels.map(l => (
              <div key={l.id} className={'tl-tag' + (l.id === label.selected ? ' sel' : '')}
                title={`${l.text || 'untitled'} · ${l.start.toFixed(1)}–${l.end.toFixed(1)}s\nDrag to move, drag an edge to resize, double-click to rename, Delete to remove`}
                style={{ left: l.start * zoom, width: Math.max(4, (l.end - l.start) * zoom), background: labelColor(l.text || '?') }}
                onPointerDown={e => startLabelDrag(e, l)} onPointerMove={moveLabelDrag} onPointerUp={endLabelDrag}
                onDoubleClick={e => { e.stopPropagation(); label.onEdit(l.id) }}>
                {label.editing === l.id
                  ? <LabelInput initial={l.text} onDone={text => { label.onEdit(null); if (text !== null) label.onChange({ ...l, text }); else if (!l.text.trim()) label.onChange(l) }} />
                  : (l.text || <i>untitled</i>)}
              </div>
            ))}
          </div>
        </div>
        {/* waveform */}
        <div className="tl-row" style={{ height: 48 }}>
          <div className="tl-label">{!analysis ? 'Analyzing…' : (analysis.songs?.length ?? 0) > 1 ? `${analysis.songs!.length} songs` : `${Math.round(analysis.tempo)} BPM`}</div>
          <div className="tl-track" onPointerDown={rangeDown} onPointerMove={rangeMove} onPointerUp={rangeUp}>
            <canvas ref={wave} style={{ width, height: 48, display: 'block' }} />
          </div>
        </div>
        {instRows.map(r => (
          <div key={r.part} className="tl-row inst-row" style={{ height: INST_ROW }}>
            <div className="tl-label inst-label" title={instTitle(r.part)}><span className="inst-dot" style={{ background: r.color }} />{r.label}</div>
            <div className="tl-track" onPointerDown={rangeDown} onPointerMove={rangeMove} onPointerUp={rangeUp}>
              <InstrumentCanvas row={r} ins={ins!} zoom={zoom} width={width} />
            </div>
          </div>
        ))}
        {/* lanes */}
        {lanes.map(({ prop, fx, layers }) => (
          <div key={prop.id} className="tl-row lane" style={{ height: layers.length * LANE_ROW + 4 }}>
            <div className="tl-label" title={`${prop.kind} · ch ${prop.start_channel}`}>
              <span className={`kind-dot k-${prop.kind}`} />{prop.name}
            </div>
            {/* empty space: click = seek, drag = highlight a time range (for the AI, loop, design) */}
            <div className="tl-track" data-lane="1"
              onPointerDown={rangeDown} onPointerMove={rangeMove} onPointerUp={rangeUp}
              onDoubleClick={e => { if (e.target === e.currentTarget) onAdd(prop.id, snapT(tAt(e.clientX))) }}>
              {fx.map(f => (
                <div key={f.id} className={'tl-fx' + (f.id === selected ? ' sel' : '')}
                  title={`${f.type} ${f.start.toFixed(2)}–${f.end.toFixed(2)}s${f.note ? '\n' + f.note : ''}`}
                  style={{
                    left: f.start * zoom, width: Math.max(3, (f.end - f.start) * zoom),
                    top: 2 + layers.indexOf(f.layer) * LANE_ROW, height: LANE_ROW - 3,
                    background: fxBackground(f),
                  }}
                  onPointerDown={e => startDrag(e, f)} onPointerMove={moveDrag} onPointerUp={endDrag}>
                  {(f.end - f.start) * zoom > 40 ? f.type.replace('_', ' ') : ''}
                </div>
              ))}
            </div>
          </div>
        ))}
        {(analysis?.songs?.length ?? 0) > 1 && analysis!.songs!.map(so => (
          <div key={so.index} className="song-line" style={{ left: LABEL_W + so.start * zoom }}>
            <span>Song {so.index + 1} · {Math.round(so.tempo)} BPM</span>
          </div>
        ))}
        {grid && analysis && <canvas ref={gridCanvas} className="beat-grid"
          style={{ top: gridTop, height: lanesHeight }} />}
        {range && <div className={'range-overlay' + (loop ? ' looping' : '')}
          style={{ left: LABEL_W + range.start * zoom, width: (range.end - range.start) * zoom }} />}
        <Playhead clock={clock} zoom={zoom} className="playhead" offset={LABEL_W} />
      </div>
    </div>
  )
}

/** The moving line: the only part of the timeline that updates every frame.
 *  Moved with a transform so the browser doesn't have to lay out the timeline again. */
function Playhead({ clock, zoom, className, offset }: { clock: Clock; zoom: number; className: string; offset: number }) {
  const t = useClock(clock)
  return <div className={className} style={{ left: 0, transform: `translateX(${offset + t * zoom}px)` }} />
}

/** Inline rename box. Enter or clicking away saves; Esc cancels (onDone(null)). */
function LabelInput({ initial, onDone }: { initial: string; onDone: (text: string | null) => void }) {
  const done = useRef(false)
  const finish = (v: string | null) => { if (!done.current) { done.current = true; onDone(v) } }
  return (
    <input className="tl-tag-input" autoFocus defaultValue={initial} placeholder="e.g. sleigh bells"
      onPointerDown={e => e.stopPropagation()} onDoubleClick={e => e.stopPropagation()}
      onKeyDown={e => {
        e.stopPropagation()
        if (e.key === 'Enter') finish((e.target as HTMLInputElement).value)
        if (e.key === 'Escape') finish(null)
      }}
      onBlur={e => finish(e.target.value)} />
  )
}

function fxBackground(f: Effect): string {
  const base = FX_COLORS[f.type] ?? '#888'
  const cols: string[] = Array.isArray(f.params.colors) ? f.params.colors : f.params.color ? [f.params.color] : []
  if (!cols.length) return base
  const stops = cols.slice(0, 6).map((c, i, a) => `${c}cc ${(i / a.length) * 100}% ${((i + 1) / a.length) * 100}%`)
  return `linear-gradient(90deg, ${base} 0 6px, ${stops.join(', ')})`
}

const round = (v: number) => Math.round(v * 1000) / 1000

function fmt(t: number) {
  const m = Math.floor(t / 60), s = t - m * 60
  return `${m}:${s.toFixed(1).padStart(4, '0')}`
}
function fmtTick(t: number) {
  const m = Math.floor(t / 60), s = Math.round(t % 60)
  return `${m}:${String(s).padStart(2, '0')}`
}

function instTitle(part: string): string {
  return part === 'drums'
    ? 'Drums: shaded while they play. Tall red ticks = kick, white = snare, short gold = hi-hat / bells.\nEffects can flash on them: trigger = kick / snare / hihat.'
    : `${part[0].toUpperCase() + part.slice(1)}: shaded while it plays, ticks = each note.\nEffects can flash on them (trigger = ${part}) or light only while it plays (only when = ${part}).`
}

function InstrumentCanvas({ row, ins, zoom, width }: {
  row: typeof INST_ROWS[number]; ins: NonNullable<Analysis['instruments']>; zoom: number; width: number
}) {
  const ref = useRef<HTMLCanvasElement>(null)
  useEffect(() => {
    const c = ref.current
    if (!c) return
    const h = INST_ROW
    c.width = Math.min(30000, Math.ceil(width))
    c.height = h
    const g = c.getContext('2d')!
    const sx = c.width / Math.max(width, 1)
    g.clearRect(0, 0, c.width, h)
    g.fillStyle = row.color + '38'
    for (const [s, e] of ins.phrases[row.part] ?? []) g.fillRect(s * zoom * sx, 0, Math.max(1, (e - s) * zoom * sx), h)
    for (const hit of row.hits) {
      g.fillStyle = hit.color
      const hh = Math.max(3, Math.round(hit.h * (h - 2)))
      for (const t of ins.hits[hit.name] ?? []) g.fillRect(Math.round(t * zoom * sx), h - hh, zoom > 60 ? 2 : 1, hh)
    }
  }, [row, ins, zoom, width])
  return <canvas ref={ref} style={{ width, height: INST_ROW, display: 'block' }} />
}
