import { useEffect, useState } from 'react'
import QRCode from 'qrcode'
import { api, type ShowSummary, type VisitorInfo, type VisitorSettings } from './api'

/** Settings → Visitors: people at the house pick a song on their phone (QR code on a sign). */
export function VisitorsSection() {
  const [info, setInfo] = useState<VisitorInfo | null>(null)
  const [draft, setDraft] = useState<VisitorSettings | null>(null)
  const [shows, setShows] = useState<ShowSummary[]>([])
  const [qr, setQr] = useState('')
  const [msg, setMsg] = useState('')

  const load = () => api.visitor().then(i => { setInfo(i); setDraft(d => d ?? i.settings) }).catch(e => setMsg(e.message))
  useEffect(() => { load(); api.shows().then(setShows).catch(() => {}) }, [])
  useEffect(() => { const t = setInterval(() => api.visitor().then(setInfo).catch(() => {}), 5000); return () => clearInterval(t) }, [])

  const saved = info?.settings
  const link = saved?.public_url ? `${saved.public_url}/?k=${saved.code}` : ''
  const localLink = info?.port && saved ? `http://${location.hostname}:${info.port}/?k=${saved.code}` : ''
  useEffect(() => {
    if (!link) { setQr(''); return }
    QRCode.toDataURL(link, { margin: 1, width: 600, errorCorrectionLevel: 'M' }).then(setQr).catch(() => setQr(''))
  }, [link])

  if (!draft || !info) return <section className="card"><h3>Visitors</h3><p className="dim">{msg || 'Loading…'}</p></section>
  const dirty = JSON.stringify(draft) !== JSON.stringify(info.settings)
  const set = (p: Partial<VisitorSettings>) => setDraft({ ...draft, ...p })
  const save = async () => {
    try { const i = await api.saveVisitor(draft); setInfo(i); setDraft(i.settings); flash('Saved ✓') }
    catch (e: any) { setMsg('Error: ' + e.message) }
  }
  const flash = (m: string) => { setMsg(m); setTimeout(() => setMsg(''), 2500) }
  const toggleShow = (id: string, on: boolean) => {
    const all = draft.show_ids.length ? draft.show_ids : shows.map(s => s.id)
    const next = on ? [...all, id] : all.filter(x => x !== id)
    set({ show_ids: next.length === shows.length ? [] : next })
  }
  const picked = (id: string) => !draft.show_ids.length || draft.show_ids.includes(id)

  const printSign = () => {
    const w = window.open('', '_blank')
    if (!w || !saved) return
    const esc = (t: string) => t.replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]!))
    w.document.write(`<!DOCTYPE html><html><head><meta charset="utf-8"><title>Sign</title><style>
      body{font-family:system-ui,sans-serif;text-align:center;margin:0;padding:40px}
      h1{font-size:56px;margin:0 0 10px} h2{font-size:34px;margin:0 0 24px;font-weight:600}
      img{width:70vmin;max-width:520px} .fm{font-size:44px;font-weight:800;margin-top:20px}
      p{font-size:22px;color:#444}</style></head><body>
      <h1>★ ${esc(saved.title)} ★</h1><h2>Scan to pick the next song!</h2>
      <img src="${qr}" alt="QR code">
      ${saved.station ? `<div class="fm">📻 Tune to ${esc(saved.station)}</div>` : ''}
      <p>Please stay in your car. Merry Christmas!</p>
      <script>setTimeout(()=>print(),300)<\/script></body></html>`)
    w.document.close()
  }

  return (
    <section className="card visitors">
      <h3>Visitors: song requests</h3>
      <p className="hint">
        People who pull up to the house scan a QR code on a sign and pick a song on their phone. It starts right away,
        cutting off whatever is playing (the newest pick wins); a showtime's playlist carries on afterwards.
        They only get this one simple page, never the editor or settings.
      </p>

      <label className="chk big"><input type="checkbox" checked={draft.enabled} onChange={e => set({ enabled: e.target.checked })} />Let visitors pick songs</label>
      <p className={info.open ? 'ok' : 'dim'}>{info.open ? '● Open: visitors can pick songs now' : `○ Closed: visitors see “${info.closed_message}”`}</p>

      <div className="grid">
        <div><label>Title on the page</label><input value={draft.title} onChange={e => set({ title: e.target.value })} /></div>
        <div><label>Radio station</label><input value={draft.station} placeholder="88.1 FM" onChange={e => set({ station: e.target.value })} /></div>
        <div><label>When</label>
          <select value={draft.when} onChange={e => set({ when: e.target.value as VisitorSettings['when'] })}>
            <option value="showtimes">Only during showtimes</option>
            <option value="hours">Between set times</option>
            <option value="always">Anytime</option>
          </select></div>
        {draft.when === 'hours' && <div><label>Open between</label>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            <input type="time" value={draft.open_from ?? '17:30'} onChange={e => set({ open_from: e.target.value })} />
            <span>and</span>
            <input type="time" value={draft.open_until ?? '23:00'} onChange={e => set({ open_until: e.target.value })} />
          </div></div>}
        <div><label>Wait between picks (min, 0 = none)</label><input type="number" min={0} max={240} value={draft.cooldown_minutes} onChange={e => set({ cooldown_minutes: +e.target.value })} /></div>
      </div>
      <div><label>Extra message (optional)</label><input value={draft.message} placeholder="e.g. Donations for the food bank in the box by the mailbox" onChange={e => set({ message: e.target.value })} /></div>

      <h4>Songs visitors can pick</h4>
      <div className="vis-shows">
        {shows.map(s => <label key={s.id} className="chk"><input type="checkbox" checked={picked(s.id)} onChange={e => toggleShow(s.id, e.target.checked)} />{s.name}</label>)}
      </div>

      <h4>Sign</h4>
      <div className="grid">
        <div><label>Public address (Tailscale Funnel)</label>
          <input value={draft.public_url} placeholder="https://….ts.net" onChange={e => set({ public_url: e.target.value })} />
          {info.tailscale_url && draft.public_url !== info.tailscale_url &&
            <button className="small" onClick={() => set({ public_url: info.tailscale_url })}>Use {info.tailscale_url}</button>}
        </div>
        <div><label>Code in the QR code</label>
          <span className="row"><code className="vis-code">{saved?.code}</code>
            <button className="small" onClick={async () => {
              if (!confirm('Make a new code? Signs printed with the old QR code stop working.')) return
              const i = await api.visitorNewCode(); setInfo(i); setDraft(d => d && { ...d, code: i.settings.code })
            }}>New code</button></span>
        </div>
      </div>
      <p className="hint">The code stops people who aren't at the house (someone who got the link from a friend) from playing songs. Make a new one if it gets passed around.</p>

      <div className="row">
        <button className="primary" disabled={!dirty} onClick={save}>{dirty ? 'Save visitor settings' : 'Saved'}</button>
        {msg && <span className="dim">{msg}</span>}
      </div>

      {qr && !dirty && <div className="vis-qr">
        <img src={qr} alt="QR code for visitors" />
        <div>
          <p><a href={link} target="_blank" rel="noreferrer">{link}</a></p>
          <button onClick={printSign}>🖨 Print sign</button>
        </div>
      </div>}
      {!link && <p className="hint">Enter the public address to get the QR code for the sign.</p>}
      {localLink && <p className="hint">Try it on the home Wi-Fi: <a href={localLink} target="_blank" rel="noreferrer">{localLink}</a></p>}

      {info.waiting.length > 0 && <>
        <h4>Waiting ({info.waiting.length})</h4>
        <ol className="vis-wait">{info.waiting.map((w, i) => <li key={i}>{w.name}</li>)}</ol>
        <button className="small" onClick={async () => setInfo(await api.visitorClear())}>Clear waiting requests</button>
      </>}
    </section>
  )
}
