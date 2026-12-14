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
export type GridMode = 'on' | 'large' | 'off'
export const useGridMode = create<{ mode: GridMode; setMode: (m: GridMode) => void }>((set) => ({
  mode: (() => {
    try {
      const v = localStorage.getItem('td-grid')
      return v === 'large' || v === 'off' ? v : 'on'
    } catch { return 'on' }
  })(),
  setMode: (mode) => {
    try { localStorage.setItem('td-grid', mode) } catch { /* ignore */ }
    set({ mode })
  },
}))
