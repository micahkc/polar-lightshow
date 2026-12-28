import { useEffect, useState } from 'react'
import type { Catalog, Effect, Instruments, Setup } from './api'

const CHOICES: Record<string, string[]> = {
  trigger: ['beat', 'downbeat', 'half_beat', 'onset', 'accent', 'start'],
  pattern: ['all', 'alternate', 'sequence', 'bounce', 'random', 'half'],
  direction: ['forward', 'backward', 'bounce', 'center'],
  band: ['energy', 'low', 'mid', 'high'],
  mode: ['level', 'meter'],
  only_when: [],
}
const INST_HITS = ['kick', 'snare', 'hihat', 'bass', 'vocals', 'piano', 'guitar', 'melody']
const INST_PARTS = ['drums', 'bass', 'vocals', 'piano', 'guitar', 'melody']
/** Choices for this song: instrument triggers etc. only for the instruments it has. */
function choicesFor(k: string, ins?: Instruments): string[] | undefined {
  const base = CHOICES[k]
  if (!base) return undefined
  const hits = ins ? INST_HITS.filter(n => ins.hits[n]?.length) : []
  const parts = ins ? INST_PARTS.filter(n => ins.phrases[n]?.length) : []
  if (k === 'trigger') return [...base, ...hits]
  if (k === 'band') return [...base, ...parts]
  if (k === 'only_when') return parts
  return base
}
const BOOLS = new Set(['smooth', 'spread', 'reverse_fill'])

export function Inspector({ effect, setup, catalog, palette, onChange, onDelete, onDuplicate, instruments }: {
  effect: Effect; setup: Setup; catalog: Catalog; palette: string[]; instruments?: Instruments
  onChange: (e: Effect) => void; onDelete: () => void; onDuplicate: () => void
}) {
  const spec = catalog[effect.type]
  const [json, setJson] = useState('')
  const [jsonErr, setJsonErr] = useState('')
  useEffect(() => { setJson(JSON.stringify(effect.params, null, 1)); setJsonErr('') }, [effect])

  const set = (patch: Partial<Effect>) => onChange({ ...effect, ...patch })
  const setParam = (k: string, v: any) => {
    const p = { ...effect.params }
    if (v === undefined || v === '') delete p[k]; else p[k] = v
    set({ params: p })
  }
  const colors: string[] = Array.isArray(effect.params.colors) ? effect.params.colors
    : effect.params.color ? [effect.params.color] : []

  return (
    <div className="inspector">
      <div className="row">
        <label>Effect</label>
        <select value={effect.type} onChange={e => set({ type: e.target.value })}>
          {Object.keys(catalog).map(k => <option key={k}>{k}</option>)}
        </select>
      </div>
      {spec && <p className="hint">{spec.description}{spec.relays ? <> · Relays: {spec.relays}</> : null}</p>}
      {effect.note && <p className="note">“{effect.note}”</p>}
      <div className="row two">
        <div><label>Start (s)</label><input type="number" step="0.01" value={effect.start}
          onChange={e => set({ start: +e.target.value })} /></div>
        <div><label>End (s)</label><input type="number" step="0.01" value={effect.end}
          onChange={e => set({ end: +e.target.value })} /></div>
      </div>
      <div className="row two">
        <div><label>Layer</label><input type="number" value={effect.layer} onChange={e => set({ layer: +e.target.value })} /></div>
        <div><label>Blend</label>
          <select value={effect.blend} onChange={e => set({ blend: e.target.value as Effect['blend'] })}>
            <option value="max">max (brightest wins)</option><option value="over">over (replace)</option><option value="add">add</option>
          </select></div>
      </div>
      <label>Lights</label>
      <div className="targets">
        {setup.props.map(p => (
          <label key={p.id} className="chk">
            <input type="checkbox" checked={effect.targets.includes(p.id)} onChange={e => {
              const t = e.target.checked ? [...effect.targets, p.id] : effect.targets.filter(x => x !== p.id)
              // keep setup order so chases run in a sensible direction
              set({ targets: setup.props.map(x => x.id).filter(id => t.includes(id)) })
            }} />{p.name}
          </label>
        ))}
      </div>

      <label>Colors {colors.length === 0 && <span className="dim">(using show palette)</span>}</label>
      <div className="colors">
        {colors.map((c, i) => (
          <span key={i} className="swatch-edit">
            <input type="color" value={c} onChange={e => { const n = [...colors]; n[i] = e.target.value; set({ params: { ...withoutColor(effect.params), colors: n } }) }} />
            <button className="x" onClick={() => { const n = colors.filter((_, j) => j !== i); set({ params: { ...withoutColor(effect.params), ...(n.length ? { colors: n } : {}) } }) }}>×</button>
          </span>
        ))}
        <button onClick={() => set({ params: { ...withoutColor(effect.params), colors: [...colors, palette[colors.length % palette.length] ?? '#ffffff'] } })}>+ color</button>
      </div>

      {spec && Object.entries(spec.params).filter(([k]) => k !== 'colors' && !(k === 'only_when' && !choicesFor(k, instruments)?.length)).map(([k, doc]) => {
        const v = effect.params[k]
        const choices = choicesFor(k, instruments)
        const curve = v !== null && typeof v === 'object'
        return (
          <div className="row" key={k}>
            <label title={doc}>{k.replace('_', ' ')} <span className="dim">{doc}</span></label>
            {curve ? <span className="dim">value curve (edit in JSON below)</span>
              : choices ? (
                <select value={v ?? ''} onChange={e => setParam(k, e.target.value || undefined)}>
                  <option value="">{k === 'only_when' ? '(always)' : '(default)'}</option>
                  {choices.map(c => <option key={c}>{c}</option>)}
                  {v && !choices.includes(v) && <option>{v}</option>}
                </select>
              ) : BOOLS.has(k) ? (
                <input type="checkbox" checked={!!v} onChange={e => setParam(k, e.target.checked)} />
              ) : (
                <input type="number" step="0.05" value={v ?? ''} placeholder="default"
                  onChange={e => setParam(k, e.target.value === '' ? undefined : +e.target.value)} />
              )}
          </div>
        )
      })}

      <details>
        <summary>Advanced (JSON params, value curves)</summary>
        <textarea rows={6} value={json} onChange={e => setJson(e.target.value)} />
        {jsonErr && <div className="err">{jsonErr}</div>}
        <button onClick={() => { try { set({ params: JSON.parse(json) }); setJsonErr('') } catch (e: any) { setJsonErr(e.message) } }}>Apply JSON</button>
        <p className="hint">Curves: {'{"from":0,"to":1}'} or {'{"points":[[0,0],[0.5,1],[1,0]]}'}</p>
      </details>

      <div className="row actions">
        <button onClick={onDuplicate}>Duplicate</button>
        <button className="danger" onClick={onDelete}>Delete</button>
      </div>
    </div>
  )
}

function withoutColor(p: Record<string, any>) {
  const { color: _c, colors: _cs, ...rest } = p
  return rest
}
