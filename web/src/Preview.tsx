import { useEffect, useRef, useState, type ReactNode } from 'react'
import { channelCount, propOffsets, type Prop, type Setup } from './api'

/** House preview: every light drawn along its path over the photo of the house.
 *  `overlay` renders on top at the same size (used by the Light Setup editor). */
export function Preview({ setup, frame, height, overlay, dimUnlit = false, showNames = false }: {
  setup: Setup
  showNames?: boolean          // write each light's name next to it
  frame: Uint8Array | null
  height?: number | string
  overlay?: (w: number, h: number) => ReactNode
  dimUnlit?: boolean
}) {
  const wrap = useRef<HTMLDivElement>(null)
  const canvas = useRef<HTMLCanvasElement>(null)
  const [size, setSize] = useState({ w: 800, h: 450 })
  const [bg, setBg] = useState<HTMLImageElement | null>(null)

  useEffect(() => {
    const el = wrap.current
    if (!el) return
    const ro = new ResizeObserver(() => {
      const r = el.getBoundingClientRect()
      const aspect = setup.preview_aspect || 16 / 9
      let w = r.width, h = w / aspect
      if (r.height > 0 && h > r.height) { h = r.height; w = h * aspect }
      setSize({ w: Math.max(100, w), h: Math.max(60, h) })
    })
    ro.observe(el)
    return () => ro.disconnect()
  }, [setup.preview_aspect])

  useEffect(() => {
    if (!setup.preview_background) { setBg(null); return }
    const img = new Image()
    img.onload = () => setBg(img)
    img.src = `/api/media/${setup.preview_background}`
  }, [setup.preview_background])

  useEffect(() => {
    const c = canvas.current
    if (!c) return
    const dpr = window.devicePixelRatio || 1
    c.width = size.w * dpr
    c.height = size.h * dpr
    const g = c.getContext('2d')!
    g.setTransform(dpr, 0, 0, dpr, 0, 0)
    draw(g, size.w, size.h, setup, frame, bg, dimUnlit)
    if (showNames) drawNames(g, size.w, size.h, setup)
  }, [size, setup, frame, bg, dimUnlit, showNames])

  return (
    <div ref={wrap} className="preview-wrap" style={{ height: height ?? 'auto' }}>
      <div style={{ position: 'relative', width: size.w, height: size.h }}>
        <canvas ref={canvas} style={{ width: size.w, height: size.h, display: 'block' }} />
        {overlay && <div style={{ position: 'absolute', inset: 0 }}>{overlay(size.w, size.h)}</div>}
      </div>
    </div>
  )
}

/** Points of a prop in pixels. */
export function propPoints(p: Prop, w: number, h: number): [number, number][] {
  const pts = p.points?.length ? p.points : [[p.x, p.y]]
  return pts.map(([x, y]) => [x * w, y * h])
}

/** Where bulbs are drawn: spread evenly along the path (or one per node for a single point). */
export function bulbPositions(p: Prop, w: number, h: number): [number, number][] {
  const pts = propPoints(p, w, h)
  if (pts.length === 1) return pts
  const seg = pts.slice(1).map((q, i) => Math.hypot(q[0] - pts[i][0], q[1] - pts[i][1]))
  const total = seg.reduce((a, b) => a + b, 0)
  let n = p.preview_nodes > 0 ? p.preview_nodes
    : p.kind === 'pixels' ? Math.max(1, p.pixel_count)
    : Math.max(2, Math.round(total / Math.max(10, w / 70)))
  n = Math.min(n, 600)
  const out: [number, number][] = []
  for (let k = 0; k < n; k++) {
    let d = n === 1 ? total / 2 : (k / (n - 1)) * total
    let i = 0
    while (i < seg.length - 1 && d > seg[i]) { d -= seg[i]; i++ }
    const f = seg[i] ? Math.min(1, d / seg[i]) : 0
    out.push([pts[i][0] + (pts[i + 1][0] - pts[i][0]) * f, pts[i][1] + (pts[i + 1][1] - pts[i][1]) * f])
  }
  return out
}

function propColors(p: Prop, frame: Uint8Array | null, off: number, n: number): [number, number, number][] {
  const out: [number, number, number][] = []
  if (!frame || off + channelCount(p) > frame.length) { for (let i = 0; i < n; i++) out.push([0, 0, 0]); return out }
  if (p.kind === 'rgb' || p.kind === 'pixels') {
    const order = (p.color_order || 'RGB').toUpperCase()
    const ri = order.indexOf('R'), gi = order.indexOf('G'), bi = order.indexOf('B')
    const px = p.kind === 'pixels' ? Math.max(1, p.pixel_count) : 1
    for (let i = 0; i < n; i++) {
      const k = Math.min(px - 1, Math.floor(i * px / n))
      const o = off + k * 3
      out.push([frame[o + ri] ?? 0, frame[o + gi] ?? 0, frame[o + bi] ?? 0])
    }
    return out
  }
  const lvl = (frame[off] ?? 0) / 255
  const palette = (p.colors?.length ?? 0) > 1 ? p.colors.map(hex) : [hex(p.color)]
  for (let i = 0; i < n; i++) {
    const [r, g, b] = palette[i % palette.length]   // multi-colour strings cycle bulb colours
    out.push([r * lvl, g * lvl, b * lvl])
  }
  return out
}

export function hex(h: string): [number, number, number] {
  const s = (h || '#ffffff').replace('#', '')
  return [parseInt(s.slice(0, 2), 16) || 0, parseInt(s.slice(2, 4), 16) || 0, parseInt(s.slice(4, 6), 16) || 0]
}

function draw(g: CanvasRenderingContext2D, w: number, h: number, setup: Setup, frame: Uint8Array | null,
  bg: HTMLImageElement | null, dimUnlit: boolean) {
  g.globalCompositeOperation = 'source-over'
  g.fillStyle = '#03080a'
  g.fillRect(0, 0, w, h)
  if (bg) {
    g.globalAlpha = 0.45
    g.drawImage(bg, 0, 0, w, h)
    g.globalAlpha = 1
  }
  const offs = propOffsets(setup)
  const base = Math.max(3, w / 220)
  for (const p of setup.props) {
    const pts = bulbPositions(p, w, h)
    const cols = propColors(p, frame, offs[p.id], pts.length)
    const r = base * (pts.length === 1 ? 2.2 : 1) * (p.size || 1)
    g.globalCompositeOperation = 'source-over'
    g.fillStyle = dimUnlit ? 'rgba(120,130,150,0.25)' : 'rgba(120,130,150,0.35)'
    for (const [x, y] of pts) { g.beginPath(); g.arc(x, y, r * 0.55, 0, Math.PI * 2); g.fill() }
    g.globalCompositeOperation = 'lighter'
    pts.forEach(([x, y], i) => {
      const [cr, cg, cb] = cols[i]
      const m = Math.max(cr, cg, cb)
      if (m < 4) return
      const glow = g.createRadialGradient(x, y, 0, x, y, r * 3.2)
      glow.addColorStop(0, `rgba(${cr},${cg},${cb},${0.9 * m / 255})`)
      glow.addColorStop(0.3, `rgba(${cr},${cg},${cb},${0.35 * m / 255})`)
      glow.addColorStop(1, 'rgba(0,0,0,0)')
      g.fillStyle = glow
      g.beginPath(); g.arc(x, y, r * 3.2, 0, Math.PI * 2); g.fill()
      g.fillStyle = `rgb(${Math.min(255, cr + 60 * m / 255)},${Math.min(255, cg + 60 * m / 255)},${Math.min(255, cb + 60 * m / 255)})`
      g.beginPath(); g.arc(x, y, r * 0.7, 0, Math.PI * 2); g.fill()
    })
  }
  g.globalCompositeOperation = 'source-over'
}

/** Light names over the preview: centred on each light, just above it, outlined so they read on any photo. */
function drawNames(g: CanvasRenderingContext2D, w: number, h: number, setup: Setup) {
  const font = Math.max(10, Math.min(14, w / 70))
  g.font = `600 ${font}px system-ui, sans-serif`
  g.textAlign = 'center'
  g.textBaseline = 'bottom'
  g.lineJoin = 'round'
  for (const p of setup.props) {
    const pts = propPoints(p, w, h)
    const x = pts.reduce((a, q) => a + q[0], 0) / pts.length
    const y = Math.min(...pts.map(q => q[1])) - Math.max(6, w / 160)
    g.lineWidth = 3
    g.strokeStyle = 'rgba(0,0,0,0.85)'
    g.strokeText(p.name, x, Math.max(font + 2, y))
    g.fillStyle = '#fff'
    g.fillText(p.name, x, Math.max(font + 2, y))
  }
}
