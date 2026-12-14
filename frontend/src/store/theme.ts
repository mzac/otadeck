import { create } from 'zustand'

/** What the user picked. "system" follows the device (prefers-color-scheme) live. */
export type ThemeMode = 'dark' | 'light' | 'system'
type Theme = 'dark' | 'light'

const query = () => window.matchMedia?.('(prefers-color-scheme: light)')
const systemTheme = (): Theme => (query()?.matches ? 'light' : 'dark')

function read(): ThemeMode {
  try {
    const t = localStorage.getItem('td-theme')
    if (t === 'dark' || t === 'light' || t === 'system') return t
  } catch { /* storage blocked */ }
  return 'system'
}

const resolve = (mode: ThemeMode): Theme => (mode === 'system' ? systemTheme() : mode)

function apply(theme: Theme) {
  document.documentElement.classList.toggle('light', theme === 'light')
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content', theme === 'light' ? '#ffffff' : '#0f1117')
}

const initialMode = read()
const initial = resolve(initialMode)
apply(initial)

interface ThemeState {
  mode: ThemeMode
  /** The theme actually shown. */
  theme: Theme
  setMode: (mode: ThemeMode) => void
  /** Header button: flip the shown theme (becomes an explicit choice). */
  toggle: () => void
}

export const useTheme = create<ThemeState>((set, get) => ({
  mode: initialMode,
  theme: initial,
  setMode: (mode) => {
    const theme = resolve(mode)
    apply(theme)
    try { localStorage.setItem('td-theme', mode) } catch { /* ignore */ }
    set({ mode, theme })
  },
  toggle: () => get().setMode(get().theme === 'dark' ? 'light' : 'dark'),
}))

// Match device: follow the OS live.
query()?.addEventListener?.('change', () => {
  const { mode } = useTheme.getState()
  if (mode !== 'system') return
  const theme = systemTheme()
  apply(theme)
  useTheme.setState({ theme })
})

/** Retro TV look on player tiles. Per device, off by default. */
export const useRetro = create<{ retro: boolean; setRetro: (on: boolean) => void }>((set) => ({
  retro: (() => { try { return localStorage.getItem('td-retro') === '1' } catch { return false } })(),
  setRetro: (on) => {
    try { localStorage.setItem('td-retro', on ? '1' : '0') } catch { /* ignore */ }
    set({ retro: on })
  },
}))

/** "What's on now" channel grid when nothing is playing. Per device, on by default. */
export type GridMode = 'on' | 'both' | 'large' | 'off'
export const useGridMode = create<{ mode: GridMode; setMode: (m: GridMode) => void }>((set) => ({
  mode: (() => {
    try {
      const v = localStorage.getItem('td-grid')
      return v === 'both' || v === 'large' || v === 'off' ? v : 'on'
    } catch { return 'on' }
  })(),
  setMode: (mode) => {
    try { localStorage.setItem('td-grid', mode) } catch { /* ignore */ }
    set({ mode })
  },
}))

/** "What's on now" card size on large screens (1 = compact … 4 = extra large). Per device. */
export const CARD_SIZES = [
  { value: 1, label: 'Compact', zoom: 1 },
  { value: 2, label: 'Comfortable', zoom: 1.15 },
  { value: 3, label: 'Large', zoom: 1.3 },
  { value: 4, label: 'Extra large', zoom: 1.5 },
] as const
export const useCardSize = create<{ size: number; setSize: (n: number) => void }>((set) => ({
  size: (() => {
    try {
      const n = Number(localStorage.getItem('td-card-size'))
      return n >= 1 && n <= 4 ? n : 1
    } catch { return 1 }
  })(),
  setSize: (size) => {
    try { localStorage.setItem('td-card-size', String(size)) } catch { /* ignore */ }
    set({ size })
  },
}))

/** Retro TV effect settings (Settings → Appearance → Customize effects). Sliders are 0–100, 0 = off. */
export interface RetroValues {
  screen43: boolean
  scan: number
  mask: number
  glow: number
  curve: number
  snow: number
  flicker: number
  vhold: number
  hhold: number
  vhs: number
  burst: boolean
  osd: boolean
  warmup: boolean
  color: 'normal' | 'warm' | 'washed' | 'bw'
  /** Camera and signal effects (WebGL, only drawn when the "Camera and signal effects" box is ticked). */
  fringe: number
  comet: number
  bloom: number
  ghost: number
  chroma: number
}
export type RetroSlider = 'scan' | 'mask' | 'glow' | 'curve' | 'snow' | 'flicker' | 'vhold' | 'hhold' | 'vhs'
export type CameraSlider = 'fringe' | 'comet' | 'bloom' | 'ghost' | 'chroma'
export type PresetId = 'classic' | 'trinitron' | 'worn' | 'vhs' | 'bw' | 'camera' | 'custom'

const base: RetroValues = {
  screen43: true, scan: 0, mask: 0, glow: 0, curve: 0, snow: 0, flicker: 0, vhold: 0, hhold: 0, vhs: 0,
  burst: true, osd: true, warmup: true, color: 'normal',
  fringe: 0, comet: 0, bloom: 0, ghost: 0, chroma: 0,
}
export const FX_PRESETS: { id: Exclude<PresetId, 'custom'>; label: string; values: RetroValues }[] = [
  { id: 'classic', label: 'Classic', values: { ...base, scan: 50, curve: 60, snow: 30 } },
  { id: 'trinitron', label: 'Clean 80s Trinitron', values: { ...base, scan: 30, mask: 40, glow: 40, curve: 20 } },
  { id: 'worn', label: 'Worn 70s set', values: { ...base, scan: 40, mask: 20, glow: 60, curve: 80, snow: 50, flicker: 40, vhold: 30, hhold: 20, osd: false, color: 'warm', fringe: 30, comet: 30 } },
  { id: 'vhs', label: 'VHS night', values: { ...base, scan: 20, glow: 50, curve: 40, snow: 30, flicker: 10, vhold: 10, vhs: 60, color: 'washed' } },
  { id: 'bw', label: '60s black & white set', values: { ...base, scan: 50, glow: 40, curve: 90, snow: 40, flicker: 30, vhold: 20, osd: false, color: 'bw' } },
  { id: 'camera', label: '70s studio camera', values: { ...base, scan: 20, glow: 40, curve: 30, fringe: 60, comet: 60, bloom: 50, chroma: 30 } },
]
const CLASSIC = FX_PRESETS[0].values

const num = (v: unknown, d: number) => (typeof v === 'number' && isFinite(v) ? Math.min(100, Math.max(0, Math.round(v / 10) * 10)) : d)
const bool = (v: unknown, d: boolean) => (typeof v === 'boolean' ? v : d)

/** Read a stored value defensively: anything missing or odd falls back to Classic. */
function sanitize(raw: unknown): { preset: PresetId; values: RetroValues } {
  const r = (raw ?? {}) as { preset?: string; values?: Record<string, unknown> }
  const v = r.values ?? {}
  const c = CLASSIC
  const values: RetroValues = {
    screen43: bool(v.screen43, c.screen43), scan: num(v.scan, c.scan), mask: num(v.mask, c.mask), glow: num(v.glow, c.glow),
    curve: num(v.curve, c.curve), snow: num(v.snow, c.snow), flicker: num(v.flicker, c.flicker), vhold: num(v.vhold, c.vhold),
    hhold: num(v.hhold, c.hhold), vhs: num(v.vhs, c.vhs), burst: bool(v.burst, c.burst), osd: bool(v.osd, c.osd),
    warmup: bool(v.warmup, c.warmup), color: v.color === 'warm' || v.color === 'washed' || v.color === 'bw' ? v.color : 'normal',
    fringe: num(v.fringe, c.fringe), comet: num(v.comet, c.comet), bloom: num(v.bloom, c.bloom), ghost: num(v.ghost, c.ghost),
    chroma: num(v.chroma, c.chroma),
  }
  const known = FX_PRESETS.some((p) => p.id === r.preset)
  return { preset: known ? (r.preset as PresetId) : 'custom', values }
}

function readFx() {
  try {
    const raw = localStorage.getItem('td-retro-fx')
    if (raw) return sanitize(JSON.parse(raw))
  } catch { /* storage blocked or bad JSON */ }
  return { preset: 'classic' as PresetId, values: { ...CLASSIC } }
}

interface FxState {
  preset: PresetId
  values: RetroValues
  setPreset: (id: Exclude<PresetId, 'custom'>) => void
  /** Any manual change switches the preset to Custom and keeps the values. */
  set: <K extends keyof RetroValues>(key: K, value: RetroValues[K]) => void
}
const saveFx = (preset: PresetId, values: RetroValues) => {
  try { localStorage.setItem('td-retro-fx', JSON.stringify({ preset, values })) } catch { /* ignore */ }
}
export const useRetroFx = create<FxState>((set, get) => ({
  ...readFx(),
  setPreset: (id) => {
    const values = { ...FX_PRESETS.find((p) => p.id === id)!.values }
    saveFx(id, values)
    set({ preset: id, values })
  },
  set: (key, value) => {
    const values = { ...get().values, [key]: value }
    saveFx('custom', values)
    set({ preset: 'custom', values })
  },
}))

/** "Camera and signal effects" (WebGL): opt-in per device. `failed` is set when a tile or the preview could not use WebGL. */
export const useRetroGl = create<{ on: boolean; failed: boolean; setOn: (on: boolean) => void; setFailed: () => void }>((set) => ({
  on: (() => { try { return localStorage.getItem('td-retro-gl') === '1' } catch { return false } })(),
  failed: false,
  setOn: (on) => {
    try { localStorage.setItem('td-retro-gl', on ? '1' : '0') } catch { /* ignore */ }
    set({ on })
  },
  setFailed: () => set({ failed: true }),
}))

// Another tab of this browser changed the Retro TV settings: follow it.
window.addEventListener('storage', (e) => {
  if (e.key === 'td-retro-gl') useRetroGl.setState({ on: e.newValue === '1' })
  if (e.key === 'td-retro') useRetro.setState({ retro: e.newValue === '1' })
  if (e.key === 'td-retro-fx') useRetroFx.setState(readFx())
})

/** TV knobs in fullscreen and "TV trouble" (Settings → Appearance → Retro TV). Per device, off by default. */
export type TroubleLevel = 'off' | 'sometimes' | 'often'
const lsGet = (k: string) => { try { return localStorage.getItem(k) } catch { return null } }
const lsSet = (k: string, v: string) => { try { localStorage.setItem(k, v) } catch { /* ignore */ } }
interface TvToysState {
  knobs: boolean
  trouble: TroubleLevel
  sounds: boolean
  /** "TVs fixed: N", kept on the device just for fun. */
  fixed: number
  /** The set's own picture knobs (0-100, 50 = as broadcast) and its Color / B&W switch. Device-wide, like a real TV. */
  color: number
  hue: number
  mono: boolean
  setPicture: (p: Partial<{ color: number; hue: number; mono: boolean }>) => void
  setKnobs: (on: boolean) => void
  setTrouble: (t: TroubleLevel) => void
  setSounds: (on: boolean) => void
  addFixed: () => void
}
const readKnob = (k: string): number => {
  const n = parseInt(lsGet(k) ?? '', 10)
  return Number.isFinite(n) ? Math.min(100, Math.max(0, n)) : 50
}
/** CSS filter for the set's COLOR / HUE knobs and Color / B&W switch ('none' when untouched). */
export function pictureFilter(p: { color: number; hue: number; mono: boolean }): string {
  if (p.mono) return 'grayscale(1)'
  const parts: string[] = []
  if (p.color !== 50) parts.push(`saturate(${(p.color / 50).toFixed(2)})`)
  if (p.hue !== 50) parts.push(`hue-rotate(${Math.round((p.hue - 50) * 1.2)}deg)`)
  return parts.join(' ') || 'none'
}
const readTrouble = (): TroubleLevel => {
  const v = lsGet('td-retro-trouble')
  return v === 'sometimes' || v === 'often' ? v : 'off'
}
export const useTvToys = create<TvToysState>((set, get) => ({
  knobs: lsGet('td-retro-knobs') === '1',
  trouble: readTrouble(),
  sounds: lsGet('td-retro-sounds') !== '0',
  fixed: Math.max(0, parseInt(lsGet('td-tv-fixed') ?? '0', 10) || 0),
  setKnobs: (knobs) => { lsSet('td-retro-knobs', knobs ? '1' : '0'); set({ knobs }) },
  setTrouble: (trouble) => { lsSet('td-retro-trouble', trouble); set({ trouble }) },
  setSounds: (sounds) => { lsSet('td-retro-sounds', sounds ? '1' : '0'); set({ sounds }) },
  color: readKnob('td-tv-color'),
  hue: readKnob('td-tv-hue'),
  mono: lsGet('td-tv-mono') === '1',
  setPicture: (p) => {
    if (p.color !== undefined) lsSet('td-tv-color', String(p.color))
    if (p.hue !== undefined) lsSet('td-tv-hue', String(p.hue))
    if (p.mono !== undefined) lsSet('td-tv-mono', p.mono ? '1' : '0')
    set(p)
  },
  addFixed: () => { const fixed = get().fixed + 1; lsSet('td-tv-fixed', String(fixed)); set({ fixed }) },
}))
window.addEventListener('storage', (e) => {
  if (e.key === 'td-retro-knobs') useTvToys.setState({ knobs: e.newValue === '1' })
  if (e.key === 'td-retro-trouble') useTvToys.setState({ trouble: readTrouble() })
  if (e.key === 'td-retro-sounds') useTvToys.setState({ sounds: e.newValue !== '0' })
})
