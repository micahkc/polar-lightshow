import { useRef } from 'react'
import type { Analysis } from './api'
import type { Range } from './Timeline'

const SECTION_COLORS: Record<string, string> = {
  intro: '#22405f', verse: '#1d5a3b', chorus: '#8e1d2c', bridge: '#7a5b14', outro: '#22405f',
}

/** Whole-song navigator: sections, loop range and playhead. Click or drag to seek. */
export function Overview({ analysis, duration, time, range, loop, onSeek }: {
  analysis: Analysis | null; duration: number; time: number; range: Range | null; loop: boolean
  onSeek: (t: number) => void
}) {
  const el = useRef<HTMLDivElement>(null)
  const dragging = useRef(false)
  const d = Math.max(duration, 0.001)
  const pct = (t: number) => `${(t / d) * 100}%`
  const tAt = (x: number) => {
    const r = el.current!.getBoundingClientRect()
    return Math.max(0, Math.min(1, (x - r.left) / r.width)) * d
  }
  const songs = analysis?.songs ?? []

  return (
    <div className="overview" ref={el}
      onPointerDown={e => { dragging.current = true; e.currentTarget.setPointerCapture(e.pointerId); onSeek(tAt(e.clientX)) }}
      onPointerMove={e => { if (dragging.current) onSeek(tAt(e.clientX)) }}
      onPointerUp={() => { dragging.current = false }}>
      {analysis?.sections.map(s => (
        <div key={s.index} className="ov-section" title={`${s.label} (${s.level})`}
          style={{ left: pct(s.start), width: pct(s.end - s.start), background: SECTION_COLORS[s.label] ?? '#333' }} />
      ))}
      {songs.length > 1 && songs.slice(1).map(so => <div key={so.index} className="ov-song" style={{ left: pct(so.start) }} />)}
      {range && <div className={'ov-range' + (loop ? ' looping' : '')} style={{ left: pct(range.start), width: pct(range.end - range.start) }} />}
      <div className="ov-played" style={{ width: pct(time) }} />
      <div className="ov-head" style={{ left: pct(time) }} />
    </div>
  )
}
