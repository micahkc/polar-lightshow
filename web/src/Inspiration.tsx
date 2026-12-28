import { useCallback, useEffect, useRef, useState } from 'react'
import { api, fmtTime, type RefProfile, type Reference } from './api'

/**
 * Inspiration videos: videos of other light shows (YouTube link or a file). The server learns what
 * their lights do in each part of the song; ticked ones are given to the AI designer as a style guide.
 */
export function Inspiration({ chosen, onChange, disabled }: {
  chosen: string[]; onChange: (ids: string[]) => void; disabled: boolean
}) {
  const [refs, setRefs] = useState<Reference[]>([])
  const [url, setUrl] = useState('')
  const [progress, setProgress] = useState('')
  const [err, setErr] = useState('')
  const [open, setOpen] = useState<string | null>(null)
  const [profile, setProfile] = useState<RefProfile | null>(null)
  const working = useRef(false)

  const load = useCallback(() => api.references().then(setRefs).catch(() => {}), [])
  useEffect(() => { load() }, [load])
  useEffect(() => {
    if (!open) { setProfile(null); return }
    api.reference(open).then(setProfile).catch(() => setProfile(null))
  }, [open])

  const follow = async (start: Promise<{ job: { id: string }; reference: Reference }>) => {
    if (working.current) return
    working.current = true; setErr(''); setProgress('Starting…')
    try {
      const { job, reference } = await start
      load()
      for (;;) {
        await new Promise(r => setTimeout(r, 1200))
        const j = await api.job(job.id)
        setProgress(j.log[j.log.length - 1] || 'Working…')
        if (j.status === 'running') continue
        if (j.status === 'error') setErr(j.error)
        else { onChange([...chosen.filter(x => x !== reference.id), reference.id]); setUrl('') }
        break
      }
    } catch (e: any) { setErr(e.message) } finally { working.current = false; setProgress(''); load() }
  }
  const toggle = (id: string, on: boolean) => onChange(on ? [...chosen, id] : chosen.filter(x => x !== id))
  const remove = async (r: Reference) => {
    if (!confirm(`Remove the inspiration video “${r.name}”? This can't be undone.`)) return
    setRefs(await api.deleteReference(r.id))
    onChange(chosen.filter(x => x !== r.id))
    if (open === r.id) setOpen(null)
  }
  const busy = !!progress

  return (
    <div className="inspiration">
      <label>Inspiration videos</label>
      <p className="hint">A light show you like, to a similar song. The AI learns what it does in each part
        (intro, verses, choruses…) and lights your song the same way.</p>
      {refs.map(r => (
        <div key={r.id} className="ref-item">
          <div className="ref-row">
            <label className="chk" title={r.status === 'ready' ? 'Use for this show' : ''}>
              <input type="checkbox" disabled={disabled || r.status !== 'ready'} checked={chosen.includes(r.id)}
                onChange={e => toggle(r.id, e.target.checked)} />
              <span className="ref-name">{r.name}</span>
            </label>
            {r.status === 'working' && <span className="dim">analysing…</span>}
            {r.status === 'error' && <span className="warn-text" title={r.error}>failed</span>}
            {r.status === 'ready' && <button className="tiny" onClick={() => setOpen(open === r.id ? null : r.id)}>{open === r.id ? 'Hide' : 'What it learned'}</button>}
            <button className="tiny" title="Remove" onClick={() => remove(r)}>✕</button>
          </div>
          {open === r.id && profile && <RefDetails id={r.id} p={profile} />}
        </div>
      ))}
      <form className="ref-add" onSubmit={e => { e.preventDefault(); url.trim() && follow(api.addReference(url.trim())) }}>
        <input placeholder="Paste a YouTube link" value={url} onChange={e => setUrl(e.target.value)} disabled={busy} />
        <button className="primary" disabled={busy || !url.trim()}>Add</button>
        <label className={'button' + (busy ? ' disabled' : '')} title="Or use a video file">📁
          <input type="file" accept="video/*" hidden disabled={busy}
            onChange={e => { const f = e.target.files?.[0]; e.target.value = ''; if (f) follow(api.uploadReference(f)) }} /></label>
      </form>
      {progress && <p className="hint">⏳ {progress} <span className="dim">(a few minutes for a long video)</span></p>}
      {err && <p className="warn-text">{err}</p>}
    </div>
  )
}

function RefDetails({ id, p }: { id: string; p: RefProfile }) {
  return (
    <div className="ref-details">
      {p.overall && <p>{p.overall}</p>}
      {p.tips.length > 0 && <ul className="ref-tips">{p.tips.map((t, i) => <li key={i}>{t}</li>)}</ul>}
      <p className="dim">{Math.round(p.tempo)} BPM · {fmtTime(p.duration)}{!p.described && ' · measurements only (no AI description)'}</p>
      {p.sections.map(s => (
        <div key={s.index} className="ref-sec">
          {s.frames?.[0] && <img src={`/api/references/${id}/frames/${s.frames[0]}`} alt="" loading="lazy" />}
          <div>
            <b>{s.label}</b> <span className={'ref-lvl ' + s.level}>{s.level}</span> <span className="dim">{fmtTime(s.start)}–{fmtTime(s.end)}</span>
            {s.description && <div>{s.description}</div>}
            <div className="dim">{Math.round(s.lit_share * 100)}% lit · changes {s.switching}
              {s.on_the_beat >= 0.5 && ', on the beat'}{s.movement !== 'none' && ` · ${s.movement}`}
              {s.colours.length > 0 && ` · ${s.colours.join(', ')}`}</div>
          </div>
        </div>
      ))}
    </div>
  )
}
