// Types mirror server/lightshow/models.py

export type PropKind = 'rgb' | 'pixels' | 'dimmer' | 'relay'

export interface Controller {
  id: string; name: string; type: 'vixen_serial'; port: string; baud: number; channels: number
  header: string; footer: string; max_fps: number; enabled: boolean
}

export interface Prop {
  id: string; name: string; kind: PropKind; controller: string; start_channel: number
  pixel_count: number; color_order: string; gamma: number; color: string; invert: boolean
  shape: 'line' | 'bulb' | 'arc'; x: number; y: number; x2: number; y2: number; size: number
  preview_nodes: number
  points: number[][]
  colors: string[]
}

export interface Setup {
  controllers: Controller[]; props: Prop[]; fps: number; relay_min_ms: number; relay_threshold: number
  master_brightness: number; idle_mode: 'off' | 'hold' | 'on'; lights_on_from: string; lights_on_until: string; audio_device: string; audio_offset_ms: number
  preview_background: string; preview_aspect: number
}

export interface Effect {
  id: string; type: string; targets: string[]; start: number; end: number; layer: number
  blend: 'max' | 'over' | 'add'; params: Record<string, any>; note: string
}

/** The user's name for a stretch of the song; the AI is told about these. */
export interface TrackLabel { id: string; start: number; end: number; text: string }

export interface Show {
  id: string; name: string; song_file: string; duration: number; palette: string[]
  effects: Effect[]; created: number; updated: number
  labels?: TrackLabel[]
  setup_id?: string
  references?: string[]
}

export interface Reference { id: string; name: string; source: string; status: 'working' | 'ready' | 'error'; error: string; created: number }
export interface RefSection {
  index: number; label: string; level: string; start: number; end: number; lit_share: number; dark_moments: number
  switching: string; on_the_beat: number; movement: string; colours: string[]; description?: string; frames?: string[]
}
export interface RefProfile { tempo: number; duration: number; overall: string; tips: string[]; described: boolean; sections: RefSection[] }

/** Same text -> same colour, so repeated labels ("chorus kick") match. */
export function labelColor(text: string): string {
  let h = 0
  for (const ch of text.trim().toLowerCase()) h = (h * 31 + ch.charCodeAt(0)) >>> 0
  return `hsl(${h % 360} 55% 38%)`
}

export interface ShowSummary {
  id: string; name: string; duration: number; effects: number; updated: number; analysis: string; setup_id: string
}

export interface Section {
  index: number; start: number; end: number; energy: number; level: 'low' | 'medium' | 'high'
  label: string; group: string; bars: number; energy_change: number; song?: number
}

export interface Song { index: number; start: number; end: number; tempo: number }

export interface Analysis {
  status: string; duration: number; tempo: number; beats: number[]; downbeats: number[]
  onsets: number[]; accents: number[]; sections: Section[]; songs?: Song[]; envelope_rate: number
  energy: number[]; low: number[]; mid: number[]; high: number[]
  instruments?: Instruments
  instruments_status?: string    // ready | queued | running | error: … | missing | unavailable
}
/** Instruments found by splitting the song (drums, bass, vocals…). */
export interface Instruments {
  present: string[]; hits: Record<string, number[]>; phrases: Record<string, [number, number][]>
  envelope_rate: number; env: Record<string, number[]>
}

export interface Playlist { id: string; name: string; show_ids: string[]; loop: boolean; gap_seconds: number }
export interface AppVersion { build: string; requirements: string; accepts_updates: boolean }
export interface RemoteState {
  url: string; ok: boolean; error: string; shows: Record<string, number>
  version: AppVersion | null; my_version: AppVersion
}
export interface ScheduleEntry { id: string; playlist_id: string; days: number[]; start: string; end: string; enabled: boolean }
export interface ScheduleStatus {
  now: string; message: string
  active: { playlist: string; until: string } | null
  next: { playlist: string; at: string } | null
}

export interface PlayerStatus {
  state: 'idle' | 'playing' | 'paused' | 'test'; show_id: string | null; show_name: string; setup_id?: string
  request?: boolean; requests_waiting?: number; offset_ms?: number; idle_lit?: boolean
  position: number; duration: number; brightness: number; volume: number; blackout: boolean
  playlist: string; playlist_index: number; playlist_length: number; message: string
}

export interface SystemInfo {
  serial_ports: { device: string; description: string }[]
  audio_devices: string[]
  outputs: { id: string; name: string; port: string; status: string; error: string; frames_sent: number; max_fps: number }[]
  ai: { configured: boolean; model: string; base_url: string; prices: AIPrices | null; spent: { month: SpendTotal; all: SpendTotal } }
  palettes: Record<string, string[]>
}

export interface AIPrices { input: number; cached: number; output: number; source: 'default' | 'settings' }
export interface SpendTotal { runs: number; tokens: number; cost: number | null }
export interface CostEstimate { basis: string; tokens_low: number; tokens_high: number; cost_low: number | null; cost_high: number | null }
export interface AIEstimate { model: string; prices: AIPrices | null; design: CostEstimate; chat: CostEstimate }
export interface AIUsage { input: number; cached: number; output: number; calls: number; cost: number | null; model: string; text: string }

export interface Job { id: string; kind?: string; show_id?: string | null; status: 'running' | 'done' | 'error'; log: string[]; result: any; error: string }

export type Catalog = Record<string, { description: string; params: Record<string, string>; relays: string }>

async function req<T>(method: string, url: string, body?: any): Promise<T> {
  const init: RequestInit = { method }
  if (body instanceof FormData) init.body = body
  else if (body instanceof Blob) { init.body = body; init.headers = { 'Content-Type': 'application/zip' } }
  else if (body !== undefined) {
    init.body = JSON.stringify(body)
    init.headers = { 'Content-Type': 'application/json' }
  }
  const r = await fetch(url, init)
  if (!r.ok) {
    let msg = r.statusText
    try { msg = (await r.json()).detail ?? msg } catch { /* not json */ }
    throw new Error(typeof msg === 'string' ? msg : JSON.stringify(msg))
  }
  return r.json()
}

export interface SetupList { active: string; setups: { id: string; name: string; lights: number; shows: number }[] }

export const api = {
  setup: () => req<Setup>('GET', '/api/setup'),
  setups: () => req<SetupList>('GET', '/api/setups'),
  setupById: (id: string) => req<Setup>('GET', `/api/setups/${id}`),
  createSetup: (name: string, copy_from: string) =>
    req<SetupList & { created: string }>('POST', '/api/setups', { name, copy_from }),
  renameSetup: (id: string, name: string) => req<SetupList>('PATCH', `/api/setups/${id}`, { name }),
  deleteSetup: (id: string) => req<SetupList>('DELETE', `/api/setups/${id}`),
  activateSetup: (id: string) => req<SetupList & { setup: Setup }>('POST', `/api/setups/${id}/activate`),
  saveSetup: (s: Setup) => req<Setup>('PUT', '/api/setup', s),
  system: () => req<SystemInfo>('GET', '/api/system'),
  saveAI: (s: { openai_api_key?: string; openai_model?: string; openai_base_url?: string
    ai_price_input?: number | ''; ai_price_cached?: number | ''; ai_price_output?: number | '' }) => req('PUT', '/api/settings/ai', s),
  catalog: () => req<Catalog>('GET', '/api/effects/catalog'),
  uploadMedia: (f: File) => { const fd = new FormData(); fd.append('file', f); return req<{ file: string }>('POST', '/api/media', fd) },

  shows: () => req<ShowSummary[]>('GET', '/api/shows'),
  createShow: (f: File, name: string) => { const fd = new FormData(); fd.append('file', f); fd.append('name', name); return req<ShowSummary>('POST', '/api/shows', fd) },
  show: (id: string) => req<Show>('GET', `/api/shows/${id}`),
  saveShow: (s: Show) => req<Show>('PUT', `/api/shows/${s.id}`, s),
  deleteShow: (id: string) => req('DELETE', `/api/shows/${id}`),
  analysis: (id: string) => req<Analysis>('GET', `/api/shows/${id}/analysis`),
  reanalyze: (id: string) => req('POST', `/api/shows/${id}/reanalyze`),
  undo: (id: string) => req<Show>('POST', `/api/shows/${id}/undo`),
  autodesign: (id: string, body: { mode: 'rules' | 'ai'; prompt?: string; palette?: string[]; keep_existing?: boolean; selection?: [number, number] }) =>
    req<Job>('POST', `/api/shows/${id}/autodesign`, body),
  chat: (id: string, message: string, selection?: [number, number]) => req<Job>('POST', `/api/shows/${id}/chat`, { message, selection }),
  job: (id: string) => req<Job>('GET', `/api/jobs/${id}`),
  findInstruments: (id: string) => req<{ instruments_status: string }>('POST', `/api/shows/${id}/instruments`),
  showJob: (id: string) => req<Job | null>('GET', `/api/shows/${id}/job`),
  chatHistory: (id: string) => req<ChatMsg[]>('GET', `/api/shows/${id}/chat`),
  clearChat: (id: string) => req<ChatMsg[]>('DELETE', `/api/shows/${id}/chat`),
  references: () => req<Reference[]>('GET', '/api/references'),
  addReference: (url: string) => req<{ job: Job; reference: Reference }>('POST', '/api/references', { url }),
  uploadReference: (f: File) => { const fd = new FormData(); fd.append('file', f); return req<{ job: Job; reference: Reference }>('POST', '/api/references/upload', fd) },
  reference: (id: string) => req<RefProfile>('GET', `/api/references/${id}`),
  deleteReference: (id: string) => req<Reference[]>('DELETE', `/api/references/${id}`),
  aiEstimate: (id: string) => req<AIEstimate>('GET', `/api/shows/${id}/ai-estimate`),
  frames: async (id: string): Promise<Frames> => {
    const r = await fetch(`/api/shows/${id}/frames`)
    return parseFrames(await r.arrayBuffer())
  },

  playlists: () => req<Playlist[]>('GET', '/api/playlists'),
  savePlaylists: (p: Playlist[]) => req<Playlist[]>('PUT', '/api/playlists', p),
  remote: () => req<RemoteState>('GET', '/api/remote'),
  visitor: () => req<VisitorInfo>('GET', '/api/visitor'),
  saveVisitor: (v: VisitorSettings) => req<VisitorInfo>('PUT', '/api/visitor', v),
  visitorNewCode: () => req<VisitorInfo>('POST', '/api/visitor/new-code'),
  visitorClear: () => req<VisitorInfo>('POST', '/api/visitor/clear'),
  version: () => req<AppVersion>('GET', '/api/version'),
  updateRemote: () => req<RemoteState & { build: string; already: boolean }>('POST', '/api/remote/update'),
  saveRemote: (url: string) => req<RemoteState>('PUT', '/api/remote', { url }),
  sendToRemote: (show_ids: string[], setup = false) =>
    req<RemoteState & { sent: string[]; errors: string[] }>('POST', '/api/remote/send', { show_ids, setup }),
  importShow: (f: Blob) => req<ShowSummary>('POST', '/api/shows/import', f),
  exportUrl: (id: string) => `/api/shows/${id}/export`,
  schedule: () => req<{ entries: ScheduleEntry[]; status: ScheduleStatus }>('GET', '/api/schedule'),
  saveSchedule: (e: ScheduleEntry[]) => req<{ entries: ScheduleEntry[]; status: ScheduleStatus }>('PUT', '/api/schedule', e),

  player: () => req<PlayerStatus>('GET', '/api/player'),
  play: (body: { show_id?: string; playlist_id?: string }) => req<PlayerStatus>('POST', '/api/player/play', body),
  setOffset: (ms: number, save: boolean) => req<PlayerStatus>('POST', '/api/player/offset', { value: ms, save }),
  action: (a: string, value?: any) => req<PlayerStatus>('POST', `/api/player/${a}`, value === undefined ? {} : { value }),
  hwTest: (controller: string, channels: number[] | null) =>
    req<Record<string, number[]>>('POST', '/api/hardware/test', { controller, channels }),
  hwTestState: () => req<Record<string, number[]>>('GET', '/api/hardware/test'),
  test: (values: Record<string, number[]> | null) => req<PlayerStatus>('POST', '/api/player/test', values ? { values } : {}),
}

export interface Frames { fps: number; count: number; channels: number; data: Uint8Array }

function parseFrames(buf: ArrayBuffer): Frames {
  const dv = new DataView(buf)
  const fps = dv.getUint16(4, true)
  const count = dv.getUint32(6, true)
  const channels = dv.getUint32(10, true)
  return { fps, count, channels, data: new Uint8Array(buf, 14) }
}

export function frameAt(f: Frames | null, t: number): Uint8Array | null {
  if (!f || f.count === 0) return null
  const i = Math.min(f.count - 1, Math.max(0, Math.floor(t * f.fps)))
  return f.data.subarray(i * f.channels, (i + 1) * f.channels)
}

export function channelCount(p: Prop): number {
  return p.kind === 'rgb' ? 3 : p.kind === 'pixels' ? 3 * Math.max(1, p.pixel_count) : 1
}

export function propOffsets(setup: Setup): Record<string, number> {
  const out: Record<string, number> = {}
  let o = 0
  for (const p of setup.props) { out[p.id] = o; o += channelCount(p) }
  return out
}

export async function waitJob(id: string, onUpdate: (j: Job) => void): Promise<Job> {
  for (;;) {
    const j = await api.job(id)
    onUpdate(j)
    if (j.status !== 'running') return j
    await new Promise(r => setTimeout(r, 800))
  }
}

export function fmtTime(t: number): string {
  if (!isFinite(t)) return '0:00'
  const m = Math.floor(t / 60), s = Math.floor(t % 60)
  return `${m}:${s.toString().padStart(2, '0')}`
}

export function uid(prefix: string) { return prefix + Math.random().toString(16).slice(2, 10) }

/** "$0.012" / "$1.25"; null when the model's price is unknown. */
export function fmtMoney(d: number | null | undefined): string {
  if (d === null || d === undefined) return '?'
  return d < 0.1 ? `$${d.toFixed(3)}` : `$${d.toFixed(2)}`
}
export function fmtTokens(n: number): string {
  return n >= 1000 ? `${Math.round(n / 1000)}k` : String(n)
}
/** "≈ $0.03–$0.09 (12k–38k tokens)" */
export function fmtEstimate(e: CostEstimate): string {
  const tok = e.tokens_low === e.tokens_high ? fmtTokens(e.tokens_low) : `${fmtTokens(e.tokens_low)}–${fmtTokens(e.tokens_high)}`
  if (e.cost_low === null || e.cost_high === null) return `≈ ${tok} tokens`
  const cost = fmtMoney(e.cost_low) === fmtMoney(e.cost_high) ? fmtMoney(e.cost_low) : `${fmtMoney(e.cost_low)}–${fmtMoney(e.cost_high)}`
  return `≈ ${cost} (${tok} tokens)`
}

export interface VisitorSettings {
  enabled: boolean; title: string; station: string; message: string; code: string
  show_ids: string[]; when: 'showtimes' | 'always' | 'hours'; open_from: string; open_until: string; cooldown_minutes: number; max_waiting: number; public_url: string
}
export interface VisitorInfo {
  settings: VisitorSettings; open: boolean; closed_message: string; port: number
  tailscale_url: string; waiting: { name: string }[]
}

export interface ChatMsg { role: 'user' | 'ai' | 'error'; text: string; cost?: string; range?: [number, number] | null }
