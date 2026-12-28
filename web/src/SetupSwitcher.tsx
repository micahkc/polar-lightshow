import { useEffect, useState } from 'react'
import { api, type Setup, type SetupList } from './api'

/** Pick which light setup is in use; copy, rename or delete setups. */
export function SetupSwitcher({ busy, onSwitched }: { busy: boolean; onSwitched: (s: Setup) => void }) {
  const [list, setList] = useState<SetupList | null>(null)
  const [mode, setMode] = useState<'copy' | 'rename' | null>(null)
  const [name, setName] = useState('')
  const [err, setErr] = useState('')
  const [working, setWorking] = useState(false)
  useEffect(() => { api.setups().then(setList).catch(e => setErr(e.message)) }, [])
  if (!list) return err ? <span className="warn-text">{err}</span> : null
  const active = list.setups.find(s => s.id === list.active)

  const run = async (fn: () => Promise<SetupList & { setup?: Setup }>) => {
    setWorking(true); setErr('')
    try {
      const r = await fn()
      setList(r)
      if (r.setup) onSwitched(r.setup)
      setMode(null)
    } catch (e: any) { setErr(e.message) } finally { setWorking(false) }
  }
  const switchTo = (id: string) => run(() => api.activateSetup(id))
  const submit = () => {
    if (!name.trim()) return
    if (mode === 'rename') run(() => api.renameSetup(list.active, name))
    else run(async () => {                         // copy the one in use, then switch to the copy
      const c = await api.createSetup(name, list.active)
      return api.activateSetup(c.created)
    })
  }
  const remove = (id: string) => {
    const s = list.setups.find(x => x.id === id)
    if (s && confirm(`Delete the light setup “${s.name}”? This can't be undone.`)) run(() => api.deleteSetup(id))
  }
  const off = busy || working

  return (
    <div className="setup-switcher">
      <label title="The setup you are editing here. New shows are made for it; each show keeps its own setup (choose it in the show editor).">Editing
        <select value={list.active} disabled={off} onChange={e => switchTo(e.target.value)}
          title={busy ? 'Wait until your changes are saved' : 'Switch to another light setup'}>
          {list.setups.map(s => <option key={s.id} value={s.id}>{s.name} ({s.lights} lights{s.shows ? `, ${s.shows} show${s.shows > 1 ? 's' : ''}` : ''})</option>)}
        </select>
      </label>
      {mode
        ? <form onSubmit={e => { e.preventDefault(); submit() }} className="setup-name">
            <input autoFocus value={name} onChange={e => setName(e.target.value)} placeholder="Name"
              onKeyDown={e => e.key === 'Escape' && setMode(null)} />
            <button className="primary" disabled={off || !name.trim()}>{mode === 'copy' ? 'Make copy' : 'Rename'}</button>
            <button type="button" onClick={() => setMode(null)}>Cancel</button>
          </form>
        : <>
            <button disabled={off} title="Make a new setup starting from this one"
              onClick={() => { setName(`${active?.name ?? 'Setup'} copy`); setMode('copy') }}>⧉ Copy</button>
            <button disabled={off} onClick={() => { setName(active?.name ?? ''); setMode('rename') }}>✎ Rename</button>
            {list.setups.length > 1 && (
              <select value="" disabled={off} onChange={e => e.target.value && remove(e.target.value)} title="Delete a setup that isn't in use">
                <option value="">🗑 Delete…</option>
                {list.setups.filter(s => s.id !== list.active).map(s => <option key={s.id} value={s.id}>{s.name}</option>)}
              </select>
            )}
          </>}
      {err && <span className="warn-text">{err}</span>}
    </div>
  )
}
