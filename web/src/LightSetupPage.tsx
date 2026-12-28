import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api, channelCount, uid, type Prop, type Setup } from './api'
import { useLive } from './live'
import { bulbPositions, Preview, propPoints } from './Preview'
import { SetupSwitcher } from './SetupSwitcher'

/**
 * Light Setup: draw your lights on a photo of the house, number their channels, reorder, test.
 *
 * Drawing: choose "+ RGB LED" or "+ Basic light", then click (or click-and-drag) to place nodes.
 * Right-click (or Esc) sets the light. Click one of its nodes later to edit it again.
 * While editing: click empty space to add a node at the end, click the line to insert a node,
 * drag nodes to move them, Delete removes the selected node. With a light selected (not editing),
 * drag its line to move the whole light, Delete removes the whole light.
 */
export function LightSetupPage({ setup, onSaved }: { setup: Setup; onSaved: (s: Setup) => void }) {
  const [draft, setDraft] = useState<Setup>(setup)
  const [selId, setSelId] = useState<string | null>(null)
  const [editing, setEditing] = useState(false)
  const [selNode, setSelNode] = useState<number | null>(null)
  const [cursor, setCursor] = useState<[number, number] | null>(null)
  const [saveState, setSaveState] = useState<'saved' | 'saving' | 'error'>('saved')
  const [testing, setTesting] = useState(false)
  const [testVals, setTestVals] = useState<Record<string, number[]>>({})
  const [dragRow, setDragRow] = useState<number | null>(null)
  const drag = useRef<{ kind: 'node' | 'move'; id: string; node: number; x0: number; y0: number; orig: number[][] } | null>(null)
  const saveTimer = useRef<number | undefined>(undefined)
  const live = useLive(true)

  const sel = draft.props.find(p => p.id === selId) ?? null

  // ---- undo / redo (a drag or a burst of typing is one step) ----
  const undoStack = useRef<Setup[]>([])
  const redoStack = useRef<Setup[]>([])
  const lastEdit = useRef(0)
  const [, setHistTick] = useState(0)

  // ---- autosave ----
  const persist = useCallback((next: Setup) => {
    setSaveState('saving')
    clearTimeout(saveTimer.current)
    saveTimer.current = window.setTimeout(async () => {
      try { onSaved(await api.saveSetup(next)); setSaveState('saved') } catch { setSaveState('error') }
    }, 500)
  }, [onSaved])
  const update = useCallback((fn: (s: Setup) => Setup) => {
    setDraft(prev => {
      const next = fn(prev)
      const now = Date.now()
      if (now - lastEdit.current > 700) {   // first change after a pause starts a new undo step
        undoStack.current = [...undoStack.current.slice(-99), prev]
        redoStack.current = []
        setHistTick(t => t + 1)
      }
      lastEdit.current = now
      persist(next)
      return next
    })
  }, [persist])
  const undo = useCallback(() => {
    const prev = undoStack.current.pop()
    if (!prev) return
    setDraft(cur => { redoStack.current.push(cur); return prev })
    lastEdit.current = 0
    persist(prev); setHistTick(t => t + 1)
    setEditing(false); setSelNode(null)
  }, [persist])
  const redo = useCallback(() => {
    const next = redoStack.current.pop()
    if (!next) return
    setDraft(cur => { undoStack.current.push(cur); return next })
    lastEdit.current = 0
    persist(next); setHistTick(t => t + 1)
  }, [persist])
  const switched = useCallback((s: Setup) => {     // another setup was put in use
    clearTimeout(saveTimer.current)
    undoStack.current = []; redoStack.current = []; setHistTick(t => t + 1)
    setSelId(null); setEditing(false); setSelNode(null)
    setDraft(s); onSaved(s)
  }, [onSaved])
  const setProp = useCallback((id: string, fn: (p: Prop) => Prop) =>
    update(s => ({ ...s, props: s.props.map(p => (p.id === id ? fn(p) : p)) })), [update])
  const removeProp = useCallback((id: string) => {
    update(s => ({ ...s, props: s.props.filter(p => p.id !== id) }))
    setSelId(null); setEditing(false); setSelNode(null)
  }, [update])

  const finishEditing = useCallback(() => {
    if (sel && sel.points.length === 0) removeProp(sel.id)
    setEditing(false); setSelNode(null)
  }, [sel, removeProp])

  // ---- keyboard ----
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement).tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return
      if ((e.ctrlKey || e.metaKey) && (e.key === 'z' || e.key === 'Z')) { e.preventDefault(); if (e.shiftKey) redo(); else undo(); return }
      if ((e.ctrlKey || e.metaKey) && e.key === 'y') { e.preventDefault(); redo(); return }
      if (e.key === 'Escape') finishEditing()
      if ((e.key === 'Delete' || e.key === 'Backspace') && sel) {
        e.preventDefault()
        if (editing && selNode !== null) {
          if (sel.points.length <= 1) { removeProp(sel.id); return }
          setProp(sel.id, p => ({ ...p, points: p.points.filter((_, i) => i !== selNode) }))
          setSelNode(Math.max(0, selNode - 1))
        } else if (confirm(`Delete "${sel.name}"?`)) removeProp(sel.id)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [sel, editing, selNode, finishEditing, removeProp, setProp, undo, redo])

  // ---- adding lights ----
  const nextChannel = (s: Setup, ctl: string) => {
    const ends = s.props.filter(p => p.controller === ctl).map(p => p.start_channel + channelCount(p))
    return ends.length ? Math.max(...ends) : 1
  }
  const addLight = (kind: 'rgb' | 'relay') => {
    const ctl = draft.controllers[0]?.id ?? ''
    const n = draft.props.filter(p => p.kind === kind).length + 1
    const p: Prop = {
      id: uid('prop_'), name: kind === 'rgb' ? `RGB LED ${n}` : `Light ${n}`, kind, controller: ctl,
      start_channel: nextChannel(draft, ctl), pixel_count: 1, color_order: 'RGB', gamma: kind === 'rgb' ? 2.2 : 1,
      color: kind === 'rgb' ? '#ffffff' : '#ffd9a0', invert: false, shape: 'line', x: 0, y: 0, x2: 0, y2: 0, size: 1,
      preview_nodes: 0, points: [], colors: [],
    }
    update(s => ({ ...s, props: [...s.props, p] }))
    setSelId(p.id); setEditing(true); setSelNode(null)
  }

  const autoNumber = () => update(s => {
    const next: Record<string, number> = {}
    return { ...s, props: s.props.map(p => {
      const ch = next[p.controller] ?? 1
      next[p.controller] = ch + channelCount(p)
      return { ...p, start_channel: ch }
    }) }
  })

  const moveRow = (from: number, to: number) => update(s => {
    const ps = [...s.props]
    const [it] = ps.splice(from, 1)
    ps.splice(to, 0, it)
    return { ...s, props: ps }
  })

  // ---- overlay pointer handling ----
  const toNorm = (e: React.PointerEvent | React.MouseEvent, svg: SVGSVGElement): [number, number] => {
    const r = svg.getBoundingClientRect()
    return [clamp((e.clientX - r.left) / r.width), clamp((e.clientY - r.top) / r.height)]
  }
  const startDrag = (e: React.PointerEvent, d: NonNullable<typeof drag.current>) => {
    drag.current = d
    const el = e.currentTarget as SVGElement
    ;(el.ownerSVGElement ?? (el as SVGSVGElement)).setPointerCapture?.(e.pointerId)
  }

  const onBgDown = (e: React.PointerEvent<SVGRectElement>) => {
    if (e.button !== 0) return
    lastEdit.current = 0   // each click/drag on the picture is its own undo step
    const svg = e.currentTarget.ownerSVGElement!
    const [x, y] = toNorm(e, svg)
    if (editing && sel) {
      const idx = sel.points.length
      setProp(sel.id, p => ({ ...p, points: [...p.points, [x, y]] }))
      setSelNode(idx)
      startDrag(e, { kind: 'node', id: sel.id, node: idx, x0: x, y0: y, orig: [...sel.points, [x, y]] })
    } else {
      setSelId(null); setEditing(false); setSelNode(null)
    }
  }
  const onNodeDown = (e: React.PointerEvent, p: Prop, i: number) => {
    if (e.button !== 0) return
    lastEdit.current = 0   // each click/drag on the picture is its own undo step
    e.stopPropagation()
    const svg = (e.currentTarget as SVGElement).ownerSVGElement!
    const [x, y] = toNorm(e, svg)
    if (selId !== p.id && editing) finishEditing()
    setSelId(p.id); setEditing(true); setSelNode(i)
    startDrag(e, { kind: 'node', id: p.id, node: i, x0: x, y0: y, orig: p.points })
  }
  const onLineDown = (e: React.PointerEvent, p: Prop, seg: number) => {
    if (e.button !== 0) return
    lastEdit.current = 0   // each click/drag on the picture is its own undo step
    e.stopPropagation()
    const svg = (e.currentTarget as SVGElement).ownerSVGElement!
    const [x, y] = toNorm(e, svg)
    if (editing && selId === p.id && !e.shiftKey) {
      // insert a node in this segment and drag it
      const pts = [...p.points.slice(0, seg + 1), [x, y], ...p.points.slice(seg + 1)]
      setProp(p.id, q => ({ ...q, points: pts }))
      setSelNode(seg + 1)
      startDrag(e, { kind: 'node', id: p.id, node: seg + 1, x0: x, y0: y, orig: pts })
    } else {
      if (editing && selId !== p.id) finishEditing()
      setSelId(p.id); setSelNode(null)
      if (selId !== p.id) setEditing(false)
      startDrag(e, { kind: 'move', id: p.id, node: -1, x0: x, y0: y, orig: p.points })
    }
  }
  const onMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const [x, y] = toNorm(e, e.currentTarget)
    setCursor([x, y])
    const d = drag.current
    if (!d) return
    if (d.kind === 'node') {
      setProp(d.id, p => ({ ...p, points: d.orig.map((q, i) => (i === d.node ? [x, y] : q)) }))
    } else {
      const dx = x - d.x0, dy = y - d.y0
      if (Math.abs(dx) + Math.abs(dy) < 0.002) return
      setProp(d.id, p => ({ ...p, points: d.orig.map(([qx, qy]) => [clamp(qx + dx), clamp(qy + dy)]) }))
    }
  }
  const onUp = () => { drag.current = null }
  const onContext = (e: React.MouseEvent) => { e.preventDefault(); finishEditing() }

  // ---- test mode ----
  useEffect(() => {
    if (!testing) return
    const t = setTimeout(() => api.test(testVals).catch(() => {}), 40)
    return () => clearTimeout(t)
  }, [testing, testVals])
  useEffect(() => () => { api.test(null).catch(() => {}) }, [])   // leave test mode when leaving the page
  const toggleTest = async (on: boolean) => { setTesting(on); if (!on) await api.test(null) }
  const allTest = (v: number) => {
    const o: Record<string, number[]> = {}
    for (const p of draft.props) o[p.id] = Array(channelCount(p)).fill(v)
    setTestVals(o); setTesting(true)
  }

  const conflicts = useMemo(() => channelConflicts(draft), [draft])
  const displaySetup = useMemo(() => (testing || !selId ? draft : {
    ...draft, props: draft.props.map(p => (p.kind === 'relay' && p.id !== selId
      ? { ...p, color: dimHex(p.color), colors: (p.colors ?? []).map(dimHex) } : p)),
  }), [draft, selId, testing])
  const total = draft.props.reduce((a, p) => a + channelCount(p), 0)
  const liveFrame = testing && live.frame && live.frame.length === total ? live.frame : null
  // While editing (not testing) show every bulb lit: basic lights in their bulb colour, RGB LEDs white.
  // With a light selected, the others dim so the selected one stands out.
  const litFrame = useMemo(() => {
    const f = new Uint8Array(total)
    let o = 0
    for (const p of draft.props) {
      const v = selId && p.id !== selId ? 90 : 255
      const n = channelCount(p)
      f.fill(p.kind === 'relay' ? 255 : v, o, o + n)   // relays can't dim, so they stay full
      o += n
    }
    return f
  }, [draft.props, total, selId])

  const uploadBg = async (f: File) => {
    const { file } = await api.uploadMedia(f)
    const img = new Image()
    img.onload = () => update(d => ({ ...d, preview_background: file, preview_aspect: img.width / img.height }))
    img.src = `/api/media/${file}`
  }

  const overlay = (w: number, h: number) => (
    <svg className={'layout-svg' + (editing ? ' editing' : '')} width={w} height={h}
      onPointerMove={onMove} onPointerUp={onUp} onPointerLeave={() => setCursor(null)} onContextMenu={onContext}>
      <rect x={0} y={0} width={w} height={h} fill="transparent" onPointerDown={onBgDown} />
      {draft.props.map(p => {
        const pts = propPoints(p, w, h)
        const isSel = p.id === selId
        const isEdit = isSel && editing
        const path = pts.map(q => q.join(',')).join(' ')
        return (
          <g key={p.id} className={'light' + (isSel ? ' sel' : '') + (isEdit ? ' edit' : '')}>
            {pts.length > 1 && <polyline points={path} className="light-line" />}
            {pts.length > 1 && pts.slice(1).map((q, i) => (
              <line key={i} x1={pts[i][0]} y1={pts[i][1]} x2={q[0]} y2={q[1]} className="light-hit"
                onPointerDown={e => onLineDown(e, p, i)} />
            ))}
            {pts.map(([x, y], i) => (
              <circle key={i} cx={x} cy={y} r={isEdit ? 7 : pts.length === 1 ? 9 : 4.5}
                className={'node' + (isEdit && selNode === i ? ' on' : '') + (pts.length === 1 ? ' single' : '')}
                onPointerDown={e => onNodeDown(e, p, i)} />
            ))}
            {(isSel || !editing) && pts.length > 0 && (() => {
              // label at the middle of the path (single lights: beside the bulb)
              const bp = bulbPositions(p, w, h)
              const [lx, ly] = bp[Math.floor(bp.length / 2)]
              return <text x={lx + (pts.length === 1 ? 12 : 0)} y={ly - 10} textAnchor={pts.length === 1 ? 'start' : 'middle'}
                className="light-label">{p.name}</text>
            })()}
            {isEdit && cursor && pts.length > 0 && !drag.current && (
              <line x1={pts[pts.length - 1][0]} y1={pts[pts.length - 1][1]} x2={cursor[0] * w} y2={cursor[1] * h} className="rubber" />
            )}
          </g>
        )
      })}
    </svg>
  )

  return (
    <div className="light-setup">
      <div className="ls-main">
        <div className="ls-toolbar">
          <h2>Light Setup</h2>
          <SetupSwitcher busy={saveState === 'saving'} onSwitched={switched} />
          <span className="spacer" />
          <button className="primary" onClick={() => addLight('rgb')}>+ RGB LED (3 ch)</button>
          <button className="primary" onClick={() => addLight('relay')}>+ Basic light (on/off)</button>
          <button onClick={undo} disabled={!undoStack.current.length} title="Undo (Ctrl+Z)">↶ Undo</button>
          <button onClick={redo} disabled={!redoStack.current.length} title="Redo (Ctrl+Y / Ctrl+Shift+Z)">↷ Redo</button>
          <label className="button">{draft.preview_background ? 'Change house photo' : 'Upload house photo'}
            <input type="file" accept="image/*" hidden onChange={e => e.target.files?.[0] && uploadBg(e.target.files[0])} /></label>
          <span className={'save ' + saveState}>{saveState === 'saving' ? 'Saving…' : saveState === 'error' ? 'Save failed' : 'Saved'}</span>
        </div>
        <div className={'ls-help' + (editing ? ' active' : '')}>
          {editing && sel
            ? <><b>Drawing “{sel.name}”.</b> Click (or click-and-drag) to add nodes · click the line to insert a node · drag nodes to move · Delete removes the selected node · <b>right-click when done</b></>
            : sel
              ? <><b>{sel.name}</b> selected. Drag its line to move it · click a node to edit its shape · Delete removes the light.</>
              : <>Add a light, then click on the photo to place its nodes. One node = a single light/flood; several nodes = a strip or string along that path. Click any node to edit a light.</>}
        </div>
        <div className="ls-canvas">
          <Preview setup={displaySetup} frame={testing ? liveFrame : litFrame} overlay={overlay} height="100%" />
        </div>
      </div>

      <aside className="ls-panel">
        <div className="ls-panel-head">
          <h3>Lights &amp; channels</h3>
          <span className="spacer" />
          <button className="small" onClick={autoNumber} title="Number channels in list order, with no gaps">Auto-number</button>
        </div>
        <div className="ls-test">
          <label className="chk"><input type="checkbox" checked={testing} onChange={e => toggleTest(e.target.checked)} />Test mode (control the real lights)</label>
          {testing && <><button className="small" onClick={() => allTest(255)}>All on</button><button className="small" onClick={() => allTest(0)}>All off</button></>}
        </div>
        {conflicts.map((c, i) => <p key={i} className="warn">⚠ {c}</p>)}
        {draft.props.length === 0 && <p className="hint">No lights yet. Use “+ RGB LED” or “+ Basic light” above.</p>}
        <div className="ls-list">
          {draft.props.map((p, i) => (
            <div key={p.id} className={'ls-row' + (p.id === selId ? ' sel' : '') + (dragRow === i ? ' dragging' : '')}
              onClick={() => { if (p.id !== selId) { if (editing) finishEditing(); setSelId(p.id); setEditing(false) } }}
              onDragOver={e => { e.preventDefault() }}
              onDrop={e => { e.preventDefault(); if (dragRow !== null && dragRow !== i) moveRow(dragRow, i); setDragRow(null) }}>
              <div className="ls-row-main">
                <span className="grip" draggable onDragStart={() => setDragRow(i)} onDragEnd={() => setDragRow(null)} title="Drag to reorder">⠿</span>
                <span className={'type-chip ' + p.kind} style={p.kind !== 'rgb' ? { background: chipBg(p) } : undefined}
                  title={p.kind === 'rgb' ? 'RGB LED' : 'Basic light'} />
                <input className="name" value={p.name} onChange={e => setProp(p.id, q => ({ ...q, name: e.target.value }))} />
                <span className="ch-label">ch</span>
                <input className="ch" type="number" min={1} value={p.start_channel}
                  onChange={e => setProp(p.id, q => ({ ...q, start_channel: Math.max(1, +e.target.value || 1) }))} />
                {channelCount(p) > 1 && <span className="dim ch-range">–{p.start_channel + channelCount(p) - 1}</span>}
                {testing && <TestControl prop={p} value={testVals[p.id]} onChange={v => setTestVals(t => ({ ...t, [p.id]: v }))} />}
              </div>
              {p.id === selId && (
                <div className="ls-row-detail" onClick={e => e.stopPropagation()}>
                  <div className="grid2">
                    <label>Type
                      <select value={p.kind} onChange={e => setProp(p.id, q => ({ ...q, kind: e.target.value as Prop['kind'] }))}>
                        <option value="rgb">RGB LED (3 channels)</option>
                        <option value="relay">Basic light (on/off, fixed colour)</option>
                        {p.kind === 'pixels' && <option value="pixels">Addressable pixels</option>}
                        {p.kind === 'dimmer' && <option value="dimmer">Dimmable light</option>}
                      </select></label>
                    {draft.controllers.length > 1 && <label>Controller
                      <select value={p.controller} onChange={e => setProp(p.id, q => ({ ...q, controller: e.target.value }))}>
                        {draft.controllers.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
                      </select></label>}
                    {p.kind === 'relay' && <label>Bulb colours
                      <select value={(p.colors?.length ?? 0) > 1 ? 'multi' : 'single'} onChange={e => setProp(p.id, q => ({
                        ...q, colors: e.target.value === 'multi' ? [...MULTI_DEFAULT] : [] }))}>
                        <option value="single">Single colour</option>
                        <option value="multi">Multi-colour</option>
                      </select></label>}
                    {p.kind === 'relay' && (p.colors?.length ?? 0) <= 1 && <label>Bulb colour
                      <input type="color" value={p.color} onChange={e => setProp(p.id, q => ({ ...q, color: e.target.value }))} /></label>}
                    {p.kind === 'rgb' && <label>Colour order
                      <select value={p.color_order} onChange={e => setProp(p.id, q => ({ ...q, color_order: e.target.value }))}>
                        {['RGB', 'GRB', 'BRG', 'RBG', 'GBR', 'BGR'].map(o => <option key={o}>{o}</option>)}
                      </select></label>}
                    <label>Bulbs drawn <span className="dim">(0 = auto)</span>
                      <input type="number" min={0} value={p.preview_nodes} onChange={e => setProp(p.id, q => ({ ...q, preview_nodes: Math.max(0, +e.target.value) }))} /></label>
                    <label>Bulb size
                      <input type="range" min={0.3} max={4} step={0.1} value={p.size} onChange={e => setProp(p.id, q => ({ ...q, size: +e.target.value }))} /></label>
                    {p.kind === 'relay' && <label className="chk"><input type="checkbox" checked={p.invert} onChange={e => setProp(p.id, q => ({ ...q, invert: e.target.checked }))} />Invert (active-low relay)</label>}
                  </div>
                  {p.kind === 'relay' && (p.colors?.length ?? 0) > 1 && (
                    <div className="multi-colors">
                      <span className="dim">Bulbs repeat in this order:</span>
                      <div className="colors">
                        {p.colors.map((c, ci) => (
                          <span key={ci} className="swatch-edit">
                            <input type="color" value={c} onChange={e => setProp(p.id, q => ({ ...q, colors: q.colors.map((x, j) => (j === ci ? e.target.value : x)) }))} />
                            <button className="x" onClick={() => setProp(p.id, q => ({ ...q, colors: q.colors.length > 2 ? q.colors.filter((_, j) => j !== ci) : q.colors }))}>×</button>
                          </span>
                        ))}
                        <button className="small" onClick={() => setProp(p.id, q => ({ ...q, colors: [...q.colors, '#ffffff'] }))}>+</button>
                      </div>
                      <div className="row">
                        {Object.entries(MULTI_PRESETS).map(([name, cols]) => (
                          <button key={name} className="small palette-btn" onClick={() => setProp(p.id, q => ({ ...q, colors: [...cols] }))}>
                            {cols.map((c, k) => <span key={k} style={{ background: c }} />)}<em>{name}</em></button>
                        ))}
                      </div>
                    </div>
                  )}
                  <div className="row actions">
                    <button className={editing ? 'on' : ''} onClick={() => (editing ? finishEditing() : (setEditing(true), setSelNode(null)))}>
                      {editing ? '✓ Done editing' : '✎ Edit shape'}</button>
                    <button onClick={() => setProp(p.id, q => ({ ...q, points: [] }))} title="Clear and redraw">Redraw</button>
                    <span className="spacer" />
                    <button className="danger" onClick={() => { if (confirm(`Delete "${p.name}"?`)) removeProp(p.id) }}>Delete light</button>
                  </div>
                  <p className="hint">{p.points.length} node{p.points.length === 1 ? '' : 's'} · {bulbCountHint(p)}</p>
                </div>
              )}
            </div>
          ))}
        </div>
        <p className="hint">Drag ⠿ to reorder. Order is how chases travel, so list lights in the order they sit on the house. RGB LEDs use 3 channels (R, G, B); basic lights use 1.</p>
      </aside>
    </div>
  )
}

const clamp = (v: number) => Math.min(1, Math.max(0, v))

function bulbCountHint(p: Prop) {
  if (p.points.length <= 1) return 'single light'
  return `${bulbPositions(p, 1000, 600).length} bulbs drawn in preview`
}

function channelConflicts(s: Setup): string[] {
  const out: string[] = []
  for (const c of s.controllers) {
    const owner: Record<number, string> = {}
    for (const p of s.props.filter(p => p.controller === c.id)) {
      for (let k = 0; k < channelCount(p); k++) {
        const ch = p.start_channel + k
        if (ch > c.channels) { out.push(`${p.name}: channel ${ch} is beyond ${c.name}'s ${c.channels} channels (change it in Settings)`); break }
        if (owner[ch]) { out.push(`Channel ${ch} is used by both ${owner[ch]} and ${p.name}`); break }
        owner[ch] = p.name
      }
    }
  }
  for (const p of s.props) if (!s.controllers.some(c => c.id === p.controller)) out.push(`${p.name} has no controller (add one in Settings)`)
  return out
}

function TestControl({ prop, value, onChange }: { prop: Prop; value?: number[]; onChange: (v: number[]) => void }) {
  const n = channelCount(prop)
  const v = value ?? Array(n).fill(0)
  if (prop.kind === 'relay' || prop.kind === 'dimmer') {
    return <button className={'tiny ' + (v[0] ? 'on' : '')} onClick={e => { e.stopPropagation(); onChange([v[0] ? 0 : 255]) }}>{v[0] ? 'ON' : 'off'}</button>
  }
  const order = prop.color_order.toUpperCase()
  const rgb = [v[order.indexOf('R')] ?? 0, v[order.indexOf('G')] ?? 0, v[order.indexOf('B')] ?? 0]
  const hexv = '#' + rgb.map(x => x.toString(16).padStart(2, '0')).join('')
  return <input type="color" value={hexv} onClick={e => e.stopPropagation()} onChange={e => {
    const h = e.target.value
    const c = [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16))
    const px = [0, 0, 0]; for (let k = 0; k < 3; k++) px[k] = c['RGB'.indexOf(order[k])]
    onChange(Array.from({ length: n }, (_, i) => px[i % 3]))
  }} />
}

function dimHex(h: string) {
  const s = (h || '#ffffff').replace('#', '')
  return '#' + [0, 2, 4].map(i => Math.round((parseInt(s.slice(i, i + 2), 16) || 0) * 0.35).toString(16).padStart(2, '0')).join('')
}

const MULTI_PRESETS: Record<string, string[]> = {
  'classic C9': ['#ff2a2a', '#2aff5a', '#3a6bff', '#ff9a1a', '#ffe14a'],
  'red/green': ['#ff2a2a', '#2aff5a'],
  'red/white': ['#ff2a2a', '#fff4e0'],
  'candy': ['#ff2a2a', '#fff4e0', '#2aff5a'],
}
const MULTI_DEFAULT = MULTI_PRESETS['classic C9']

function chipBg(p: Prop) {
  const cs = p.colors ?? []
  if (cs.length < 2) return p.color
  return `conic-gradient(${cs.map((c, i) => `${c} ${(i / cs.length) * 100}% ${((i + 1) / cs.length) * 100}%`).join(', ')})`
}
