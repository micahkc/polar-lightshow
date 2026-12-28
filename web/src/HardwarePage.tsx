import { useEffect, useMemo, useRef, useState } from 'react'
import { api, channelCount, type Setup, type SystemInfo } from './api'

/**
 * Hardware test for the Mega + Nano controller in WIRING.md: switch each relay and each
 * strip colour on and off directly, by controller channel. This bypasses the lights you drew
 * and their channel numbers, so it also tests channels no light uses yet.
 */

const MEGA = { channels: 37, header: '~!', baud: 115200 }

const RELAYS = Array.from({ length: 16 }, (_, i) => ({
  ch: i + 1,
  board: i < 8 ? 1 : 2,
  input: (i % 8) + 1,
  pin: (i < 8 ? 22 : 23) + 2 * (i % 8),
}))

const STRIPS: { n: number; board: 'Nano' | 'Mega'; pins: (string | number)[] }[] = [
  { n: 1, board: 'Nano', pins: ['D3', 'D5', 'D6'] },
  { n: 2, board: 'Nano', pins: ['D9', 'D10', 'D11'] },
  { n: 3, board: 'Mega', pins: [44, 45, 46] },
  { n: 4, board: 'Mega', pins: [2, 3, 4] },
  { n: 5, board: 'Mega', pins: [11, 12, 13] },
  { n: 6, board: 'Mega', pins: [8, 9, 10] },
  { n: 7, board: 'Mega', pins: [5, 6, 7] },
]
const stripCh = (n: number) => 17 + (n - 1) * 3      // first channel (R) of strip n

const STEP_ORDER = Array.from({ length: MEGA.channels }, (_, i) => i + 1)

export function HardwarePage({ setup, system, onSaved, refreshSystem }: {
  setup: Setup; system: SystemInfo | null; onSaved: (s: Setup) => void; refreshSystem: () => void
}) {
  const [cid, setCid] = useState(setup.controllers[0]?.id ?? '')
  const ctl = setup.controllers.find(c => c.id === cid)
  const [vals, setVals] = useState<number[]>(() => Array(MEGA.channels).fill(0))
  const [active, setActive] = useState(false)     // are we overriding the controller right now?
  const [level, setLevel] = useState(255)         // brightness used for strip colours
  const [step, setStep] = useState<{ i: number; every: number } | null>(null)
  const [msg, setMsg] = useState('')
  const output = system?.outputs.find(o => o.id === cid)

  useEffect(() => { const t = setInterval(refreshSystem, 2500); return () => clearInterval(t) }, [refreshSystem])

  // pick up a test that is already running (e.g. page reload)
  useEffect(() => {
    api.hwTestState().then(st => {
      if (st[cid]) { setVals(v => v.map((_, i) => st[cid][i] ?? 0)); setActive(true) }
    }).catch(() => {})
  }, [cid])

  // send changes right away, and repeat every 5 s (the server drops a test after 15 s of silence)
  const latest = useRef(vals)
  latest.current = vals
  useEffect(() => {
    if (!active || !cid) return
    const t = setTimeout(() => api.hwTest(cid, vals).catch(e => setMsg(e.message)), 30)
    return () => clearTimeout(t)
  }, [vals, active, cid])
  useEffect(() => {
    if (!active || !cid) return
    const t = setInterval(() => api.hwTest(cid, latest.current).catch(() => {}), 5000)
    return () => clearInterval(t)
  }, [active, cid])
  // leaving the page ends the test
  const cidRef = useRef(cid)
  cidRef.current = cid
  useEffect(() => () => { api.hwTest(cidRef.current, null).catch(() => {}) }, [])

  const change = (fn: (v: number[]) => number[]) => { setStep(null); setVals(v => fn([...v])); setActive(true) }
  const setCh = (ch: number, value: number) => change(v => { v[ch - 1] = value; return v })
  const stop = async () => {
    setStep(null); setActive(false)
    setVals(Array(MEGA.channels).fill(0))
    await api.hwTest(cid, null).catch(() => {})
  }

  // step through every channel, one at a time
  useEffect(() => {
    if (!step) return
    const ch = STEP_ORDER[step.i % STEP_ORDER.length]
    const v = Array(MEGA.channels).fill(0)
    v[ch - 1] = ch <= 16 ? 255 : level
    setVals(v); setActive(true)
    const t = setTimeout(() => setStep(s => (s ? { ...s, i: s.i + 1 } : s)), step.every * 1000)
    return () => clearTimeout(t)
  }, [step, level])
  const stepping = step ? STEP_ORDER[step.i % STEP_ORDER.length] : null

  // which of your lights use each channel on this controller
  const usedBy = useMemo(() => {
    const m: Record<number, string[]> = {}
    for (const p of setup.props) {
      if (p.controller !== cid) continue
      const n = channelCount(p)
      for (let k = 0; k < n; k++) {
        const ch = p.start_channel + k
        const part = p.kind === 'relay' || p.kind === 'dimmer' ? '' : ` ${(p.color_order || 'RGB')[k % 3] ?? ''}`
        ;(m[ch] ??= []).push(p.name + part)
      }
    }
    return m
  }, [setup, cid])

  const mismatch = ctl && (ctl.channels !== MEGA.channels || ctl.header !== MEGA.header || ctl.baud !== MEGA.baud)
  const fixSettings = async () => {
    if (!ctl) return
    try {
      const s = await api.saveSetup({
        ...setup, controllers: setup.controllers.map(c => c.id === cid ? { ...c, ...MEGA } : c),
      })
      onSaved(s); setMsg('Controller settings updated ✓')
    } catch (e: any) { setMsg('Error: ' + e.message) }
  }

  const relayBtn = (r: typeof RELAYS[number]) => {
    const on = vals[r.ch - 1] >= 128
    return (
      <button key={r.ch} className={'hw-relay' + (on ? ' on' : '') + (stepping === r.ch ? ' stepping' : '')}
        onClick={() => setCh(r.ch, on ? 0 : 255)}
        title={`Channel ${r.ch} · board ${r.board} IN${r.input} · Mega pin ${r.pin}`}>
        <span className="hw-big">{r.input}</span>
        <span className="hw-small">ch {r.ch} · pin {r.pin}</span>
        <span className="hw-used">{usedBy[r.ch]?.join(', ') || 'no light'}</span>
      </button>
    )
  }

  return (
    <div className="page hw">
      <div className="page-head">
        <h2>Hardware test</h2>
        <span className="spacer" />
        {msg && <span className="dim">{msg}</span>}
        {setup.controllers.length > 1 && (
          <select value={cid} onChange={e => { stop(); setCid(e.target.value) }}>
            {setup.controllers.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
        )}
      </div>

      <p className="hint">
        Switch each relay and strip colour directly, using the Mega + Nano wiring in WIRING.md. This works by
        controller channel, so it also tests channels none of your lights use yet. While a test is on, it replaces
        any show that's playing. Everything goes back to normal when you press <b>Stop test</b>, leave this page,
        or 15 s after the page closes.
      </p>

      <div className="hw-status">
        <span className={'dot ' + (output?.status === 'connected' ? 'ok' : 'bad')} />
        {ctl ? <>{ctl.name} on <b>{ctl.port || 'no port chosen'}</b> · {output?.status ?? 'not running'}
          {output?.error && <span className="err"> · {output.error}</span>}</> : 'No controller set up (Settings → Controllers)'}
        <span className="spacer" />
        {active ? <button className="primary" onClick={stop}>■ Stop test</button> : <span className="dim">not testing</span>}
      </div>
      {mismatch && (
        <div className="banner">
          ⚠ This controller is set to {ctl!.channels} channels, header “{ctl!.header}”, {ctl!.baud} baud. The Mega sketch
          expects {MEGA.channels} channels, header “{MEGA.header}”, {MEGA.baud} baud, so the lights won't respond correctly.
          <button onClick={fixSettings}>Use the Mega settings</button>
        </div>
      )}

      <div className="hw-bulk">
        <button onClick={() => change(v => v.map((x, i) => (i < 16 ? 255 : x)))}>All relays on</button>
        <button onClick={() => change(v => v.map((x, i) => (i < 16 ? 0 : x)))}>All relays off</button>
        <button onClick={() => change(v => v.map((x, i) => (i >= 16 ? level : x)))}>All strips white</button>
        <button onClick={() => change(v => v.map((x, i) => (i >= 16 ? 0 : x)))}>All strips off</button>
        <button onClick={() => change(v => v.map(() => 0))}>Everything off</button>
        <span className="spacer" />
        {step
          ? <button className="on" onClick={() => setStep(null)}>⏸ Stop stepping (ch {stepping})</button>
          : <button onClick={() => setStep({ i: 0, every: 1 })} title="Light every channel in turn, like test_frames.py">▶ Step through all channels</button>}
        <label className="dim">every <select value={step?.every ?? 1} onChange={e => setStep(s => s ? { ...s, every: +e.target.value } : { i: 0, every: +e.target.value })}>
          {[0.5, 1, 2, 3].map(x => <option key={x} value={x}>{x} s</option>)}
        </select></label>
      </div>

      <div className="hw-grid">
        {[1, 2].map(b => (
          <section key={b} className="card">
            <h3>Relay board {b} <span className="dim">· channels {b === 1 ? '1–8' : '9–16'} · Mega pins {b === 1 ? 'even 22–36' : 'odd 23–37'}</span></h3>
            <div className="hw-relays">{RELAYS.filter(r => r.board === b).map(relayBtn)}</div>
          </section>
        ))}

        <section className="card hw-strips-card">
          <h3>RGB strips <span className="dim">· channels 17–37</span>
            <label className="hw-level">brightness <input type="range" min={10} max={255} value={level}
              onChange={e => { const l = +e.target.value; setLevel(l); if (!step) setVals(v => v.map((x, i) => (i >= 16 && x > 0 ? l : x))) }} /></label>
          </h3>
          <div className="hw-strips">
            {STRIPS.map(s => {
              const c0 = stripCh(s.n)
              const rgb = [0, 1, 2].map(k => vals[c0 - 1 + k])
              const lit = rgb.some(x => x > 0)
              const swatch = `rgb(${rgb.map(x => Math.round(40 + x * 0.84)).join(',')})`
              return (
                <div key={s.n} className={'hw-strip' + (stepping && stepping >= c0 && stepping < c0 + 3 ? ' stepping' : '')}>
                  <div className="hw-strip-head">
                    <span className="hw-swatch" style={{ background: lit ? swatch : '#1b2a23' }} />
                    <b>Strip {s.n}</b> <span className="dim">{s.board} · ch {c0}–{c0 + 2}</span>
                  </div>
                  <div className="hw-rgb">
                    {['R', 'G', 'B'].map((col, k) => {
                      const ch = c0 + k
                      const on = vals[ch - 1] > 0
                      return (
                        <button key={col} className={`hw-c ${col}` + (on ? ' on' : '') + (stepping === ch ? ' stepping' : '')}
                          title={`${col} · channel ${ch} · ${s.board} pin ${s.pins[k]}`}
                          onClick={() => setCh(ch, on ? 0 : level)}>
                          {col}<span className="hw-small">pin {s.pins[k]}</span>
                        </button>
                      )
                    })}
                    <button className="tiny" onClick={() => change(v => { [0, 1, 2].forEach(k => { v[c0 - 1 + k] = lit ? 0 : level }); return v })}>
                      {lit ? 'off' : 'white'}
                    </button>
                  </div>
                  <span className="hw-used">{[0, 1, 2].flatMap(k => usedBy[c0 + k] ?? []).join(', ') || 'no light'}</span>
                </div>
              )
            })}
          </div>
        </section>
      </div>
      {Object.keys(usedBy).some(ch => +ch > MEGA.channels) && (
        <p className="warn">⚠ Some lights use channels above {MEGA.channels}; the Mega ignores those.</p>
      )}
    </div>
  )
}

