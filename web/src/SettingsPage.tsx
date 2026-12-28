import { useEffect, useState } from 'react'
import { VisitorsSection } from './VisitorsSection'
import { api, fmtMoney, fmtTokens, uid, type Controller, type RemoteState, type Setup, type SystemInfo } from './api'

const BAUDS = [9600, 19200, 38400, 57600, 115200, 230400, 250000, 500000, 1000000]

/** Hardware + audio + AI settings. Lights themselves are on the Light Setup page. */
export function SettingsPage({ setup, system, onSaved, refreshSystem }: {
  setup: Setup; system: SystemInfo | null; onSaved: (s: Setup) => void; refreshSystem: () => void
}) {
  const [draft, setDraft] = useState<Setup>(setup)
  const [msg, setMsg] = useState('')
  const [ai, setAi] = useState({ key: '', model: '', base: '' })
  const [price, setPrice] = useState<{ input: string; cached: string; output: string } | null>(null)
  const prices = system?.ai.prices
  const spent = system?.ai.spent
  const dirty = JSON.stringify(draft) !== JSON.stringify(setup)
  const [remote, setRemote] = useState<RemoteState | null>(null)
  const [remoteUrl, setRemoteUrl] = useState('')
  const [remoteBusy, setRemoteBusy] = useState('')
  useEffect(() => { api.remote().then(r => { setRemote(r); setRemoteUrl(r.url) }).catch(() => {}) }, [])
  const saveRemote = async () => {
    setRemoteBusy('Checking…')
    try { const r = await api.saveRemote(remoteUrl); setRemote(r); setRemoteUrl(r.url) } finally { setRemoteBusy('') }
  }
  const outdated = !!(remote?.ok && remote.version && remote.version.build !== remote.my_version.build)
  const updateApp = async () => {
    if (!confirm('Send this version of the app to the show computer? It restarts (about 10 seconds): a show that is playing stops, and a showtime in progress starts again by itself.')) return
    setRemoteBusy('Updating the show computer… (sending, then waiting for it to restart)')
    try {
      const r = await api.updateRemote(); setRemote(r)
      setRemoteBusy(r.already ? 'Already up to date ✓' : 'Show computer updated ✓')
    } catch (e: any) { setRemoteBusy(e.message) }
  }
  const sendSetup = async () => {
    if (!confirm('Replace the show computer\'s lights and channels with this computer\'s? (It keeps its own COM port and audio output.)')) return
    setRemoteBusy('Sending…')
    try { const r = await api.sendToRemote([], true); setRemote(r); setRemoteBusy(r.errors.length ? r.errors.join(' · ') : 'Light setup sent ✓') }
    catch (e: any) { setRemoteBusy(e.message) }
  }

  useEffect(() => setDraft(setup), [setup])
  useEffect(() => { const t = setInterval(refreshSystem, 2500); return () => clearInterval(t) }, [refreshSystem])

  const save = async () => {
    try { const s = await api.saveSetup(draft); onSaved(s); setMsg('Saved ✓'); setTimeout(() => setMsg(''), 2000) }
    catch (e: any) { setMsg('Error: ' + e.message) }
  }
  const setCtl = (c: Controller) => setDraft(d => ({ ...d, controllers: d.controllers.map(x => (x.id === c.id ? c : x)) }))
  const outputs = system?.outputs ?? []

  return (
    <div className="page setup">
      <div className="page-head">
        <h2>Settings</h2>
        <span className="spacer" />
        {msg && <span className="dim">{msg}</span>}
        <button className="primary" disabled={!dirty} onClick={save}>{dirty ? 'Save changes' : 'Saved'}</button>
      </div>

      <section className="card">
        <h3>Controllers</h3>
        <p className="hint">Vixen-compatible “Generic Serial”: each frame is [header] + one byte per channel + [footer]. Match these to your Arduino sketch.</p>
        {draft.controllers.map(c => {
          const st = outputs.find(o => o.id === c.id)
          return (
            <div className="ctl" key={c.id}>
              <div className="grid">
                <div><label>Name</label><input value={c.name} onChange={e => setCtl({ ...c, name: e.target.value })} /></div>
                <div><label>Port</label>
                  <input list={`ports-${c.id}`} value={c.port} placeholder="COM3 or /dev/ttyACM0" onChange={e => setCtl({ ...c, port: e.target.value })} />
                  <datalist id={`ports-${c.id}`}>{system?.serial_ports.map(p => <option key={p.device} value={p.device}>{p.description}</option>)}</datalist>
                </div>
                <div><label>Baud rate</label>
                  <input list="bauds" type="number" value={c.baud} onChange={e => setCtl({ ...c, baud: +e.target.value })} />
                  <datalist id="bauds">{BAUDS.map(b => <option key={b} value={b} />)}</datalist>
                </div>
                <div><label>Channels</label><input type="number" min={1} max={4096} value={c.channels} onChange={e => setCtl({ ...c, channels: +e.target.value })} /></div>
                <div><label>Header</label><input value={c.header} placeholder="e.g. ~!  or  \xFF" onChange={e => setCtl({ ...c, header: e.target.value })} /></div>
                <div><label>Footer</label><input value={c.footer} placeholder="(none)" onChange={e => setCtl({ ...c, footer: e.target.value })} /></div>
                <div><label>Max FPS</label><input type="number" min={1} max={100} value={c.max_fps} onChange={e => setCtl({ ...c, max_fps: +e.target.value })} /></div>
                <div><label>&nbsp;</label><label className="chk"><input type="checkbox" checked={c.enabled} onChange={e => setCtl({ ...c, enabled: e.target.checked })} />Enabled</label></div>
              </div>
              <div className="ctl-status">
                <span className={'dot ' + (st?.status ?? 'off')} />
                {st ? <>{st.status}{st.error && <span className="dim"> · {st.error}</span>}{st.status === 'connected' && <span className="dim"> · up to {st.max_fps} fps</span>}</> : dirty ? 'save to connect' : 'disabled'}
                {!system?.serial_ports.length && <span className="dim"> · no serial ports detected — is the Arduino plugged in?</span>}
                <span className="spacer" />
                <button className="danger small" onClick={() => setDraft(d => ({ ...d, controllers: d.controllers.filter(x => x.id !== c.id) }))}>Remove</button>
              </div>
            </div>
          )
        })}
        <button onClick={() => setDraft(d => ({ ...d, controllers: [...d.controllers, { id: uid('ctl_'), name: 'Controller', type: 'vixen_serial', port: '', baud: 115200, channels: 16, header: '', footer: '', max_fps: 40, enabled: true }] }))}>+ Add controller</button>
      </section>

      <section className="card">
        <h3>Audio &amp; timing</h3>
        <div className="grid">
          <div><label>Audio output</label>
            <select value={draft.audio_device} onChange={e => setDraft(d => ({ ...d, audio_device: e.target.value }))}>
              <option value="">System default</option>
              {system?.audio_devices.map(a => <option key={a}>{a}</option>)}
            </select>
            <p className="hint">FM transmitter on the headphone jack? Pick “Headphones” (or the USB sound card).</p></div>
          <div><label>Lights offset (ms)</label><input type="number" step={10} value={draft.audio_offset_ms} onChange={e => setDraft(d => ({ ...d, audio_offset_ms: +e.target.value }))} />
            <p className="hint">If lights run ahead of the radio, increase. If behind, decrease.</p></div>
          <div><label>Frame rate</label><input type="number" min={10} max={60} value={draft.fps} onChange={e => setDraft(d => ({ ...d, fps: +e.target.value }))} /></div>
          <div><label>Relay minimum hold (ms)</label><input type="number" min={0} step={10} value={draft.relay_min_ms} onChange={e => setDraft(d => ({ ...d, relay_min_ms: +e.target.value }))} />
            <p className="hint">Protects mechanical relays from chattering.</p></div>
          <div><label>When no show is playing</label>
            <select value={draft.idle_mode === 'on' ? 'on' : 'off'} onChange={e => setDraft(d => ({ ...d, idle_mode: e.target.value as 'on' | 'off' }))}>
              <option value="off">Lights off</option>
              <option value="on">All lights on</option>
            </select>
            <p className="hint">“All off” on the Remote still turns them off.</p></div>
          {draft.idle_mode === 'on' && <div><label>Lights on between</label>
            <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
              <input type="time" value={draft.lights_on_from ?? ''} onChange={e => setDraft(d => ({ ...d, lights_on_from: e.target.value }))} />
              <span>and</span>
              <input type="time" value={draft.lights_on_until ?? ''} onChange={e => setDraft(d => ({ ...d, lights_on_until: e.target.value }))} />
            </div>
            <p className="hint">Outside these hours the lights stay off. Leave both empty for all day.</p></div>}
          <div><label>Default brightness</label><input type="range" min={0} max={1} step={0.05} value={draft.master_brightness} onChange={e => setDraft(d => ({ ...d, master_brightness: +e.target.value }))} /></div>
        </div>
      </section>

      <section className="card">
        <h3>Show computer</h3>
        <p className="hint">
          If another computer runs the show (the one with the Arduino and speakers), enter its address here. Then
          each show on the Shows page gets a <b>📤 Send</b> button that copies it there, song and all.
          Leave empty on the show computer itself.
        </p>
        <div className="row">
          <input style={{ minWidth: 260 }} value={remoteUrl} placeholder="e.g. 192.168.0.50 or showpc:8000"
            onChange={e => setRemoteUrl(e.target.value)} onKeyDown={e => e.key === 'Enter' && saveRemote()} />
          <button onClick={saveRemote} disabled={!!remoteBusy && remoteBusy.endsWith('…')}>Save &amp; test</button>
          {remote?.url && remote.ok && <button onClick={sendSetup}>Send light setup</button>}
          {remote?.url && remote.ok && (
            <button className={outdated ? 'primary' : ''} onClick={updateApp} disabled={remoteBusy.includes('…')}
              title="Send this computer's version of the app (not your shows) to the show computer">
              ⟳ Update show computer app</button>
          )}
          <span className="dim">
            {remoteBusy || (remote?.url ? (remote.ok ? <>✓ connected · {Object.keys(remote.shows).length} shows there</> : <span className="err">{remote.error}</span>) : 'not set')}
          </span>
        </div>
        <div className="dim" style={{ marginTop: 6 }}>
          App version here: <code>{remote?.my_version.build ?? '…'}</code>
          {remote?.ok && (remote.version
            ? <> · show computer: <code>{remote.version.build}</code> {outdated ? <b className="warn-text">(out of date)</b> : '✓ same'}</>
            : <> · show computer: <b className="warn-text">older app, copy a new bundle to it once</b></>)}
        </div>
      </section>

      <VisitorsSection />

      <section className="card">
        <h3>AI designer</h3>
        <p className="hint">Status: {system?.ai.configured ? `✓ configured (${system.ai.model})` : 'not configured'}. Easiest: put <code>OPENAI_API_KEY=…</code> in the <code>.env</code> file and restart. Or enter it here (stored in data/settings.json on this computer).</p>
        <div className="grid">
          <div><label>OpenAI API key</label><input type="password" value={ai.key} placeholder={system?.ai.configured ? '•••••• (set)' : 'sk-…'} onChange={e => setAi({ ...ai, key: e.target.value })} /></div>
          <div><label>Model</label><input value={ai.model} placeholder={system?.ai.model} onChange={e => setAi({ ...ai, model: e.target.value })} /></div>
          <div><label>Base URL (optional)</label><input value={ai.base} placeholder="https://api.openai.com/v1" onChange={e => setAi({ ...ai, base: e.target.value })} /></div>
          <div><label>&nbsp;</label><button onClick={async () => {
            await api.saveAI({ openai_api_key: ai.key || undefined, openai_model: ai.model || undefined, openai_base_url: ai.base || undefined })
            setAi({ key: '', model: '', base: '' }); refreshSystem(); setMsg('AI settings saved ✓')
          }}>Save AI settings</button></div>
        </div>

        <h4>Cost</h4>
        {spent && <p>Spent this month: <b>{fmtMoney(spent.month.cost)}</b> ({spent.month.runs} AI runs, {fmtTokens(spent.month.tokens)} tokens) · all time: {fmtMoney(spent.all.cost)} ({spent.all.runs} runs)</p>}
        <p className="hint">
          {prices
            ? <>Prices for {system?.ai.model} ({prices.source === 'settings' ? 'yours' : 'built-in, may be out of date'}): ${prices.input} per 1M input tokens, ${prices.cached} cached, ${prices.output} output. </>
            : <>No built-in prices for {system?.ai.model}: enter them to see costs (token counts are shown either way). </>}
          Check current prices on OpenAI's pricing page. Costs shown in the app are estimates; your OpenAI bill is what counts.
        </p>
        {price === null
          ? <button onClick={() => setPrice({ input: String(prices?.input ?? ''), cached: String(prices?.cached ?? ''), output: String(prices?.output ?? '') })}>Edit prices</button>
          : <div className="grid">
              <div><label>Input $ / 1M tokens</label><input type="number" min="0" step="0.01" value={price.input} onChange={e => setPrice({ ...price, input: e.target.value })} /></div>
              <div><label>Cached input $ / 1M</label><input type="number" min="0" step="0.01" value={price.cached} onChange={e => setPrice({ ...price, cached: e.target.value })} /></div>
              <div><label>Output $ / 1M tokens</label><input type="number" min="0" step="0.01" value={price.output} onChange={e => setPrice({ ...price, output: e.target.value })} /></div>
              <div><label>&nbsp;</label><span className="row">
                <button onClick={async () => {
                  try {
                    await api.saveAI({ ai_price_input: price.input === '' ? '' : +price.input, ai_price_cached: price.cached === '' ? '' : +price.cached,
                      ai_price_output: price.output === '' ? '' : +price.output })
                    setPrice(null); refreshSystem(); setMsg('Prices saved ✓')
                  } catch (e: any) { setMsg('Error: ' + e.message) }
                }}>Save prices</button>
                <button onClick={async () => {
                  await api.saveAI({ ai_price_input: '', ai_price_cached: '', ai_price_output: '' })
                  setPrice(null); refreshSystem(); setMsg('Using built-in prices')
                }}>Use built-in</button>
              </span></div>
            </div>}
      </section>
    </div>
  )
}
