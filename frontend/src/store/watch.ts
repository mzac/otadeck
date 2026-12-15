import { create } from 'zustand'
import { createJSONStorage, persist, StateStorage } from 'zustand/middleware'
import { Quality } from '../api'
import { guestTileLimit } from '../lib/tileLimit'
import { maxTiles } from '../lib/tileCount'
import { CaptionStyle, DEFAULT_CAPTION_STYLE, sanitizeCaptionStyle } from '../lib/captionStyle'

export const MAX_RECENT = 6

const withRecent = (recent: string[], channel: string) =>
  [channel, ...recent.filter((c) => c !== channel)].slice(0, MAX_RECENT)

/** Closed captions: never, always, or only on tiles you can't hear. */
export type CaptionMode = 'off' | 'on' | 'muted'

export interface Tile {
  /** Stable key so React keeps a tile's <video> when others are removed. */
  key: string
  channel: string
  /** This tile's own quality; unset follows the device preference (Settings → Playback). */
  quality?: Quality
  /** This tile's volume 0-100 (starts at the device's last-used volume). */
  volume?: number
}

interface WatchState {
  tiles: Tile[]
  /** Which tile's audio is playing. */
  audioKey: string | null
  /** Browsers block autoplay with sound — false until the user taps unmute. */
  soundOn: boolean
  /** "Hear all": every tile is audible (needs 2+ tiles; session only). */
  hearAll: boolean
  /** Last-used volume 0-100 on this device: new tiles start here. */
  volume: number
  quality: Quality | null
  /** Show only favourite channels (Watch list and Guide). */
  favoritesOnly: boolean
  captions: CaptionMode
  captionStyle: CaptionStyle
  /** Preferred audio language (ISO 639-1, e.g. 'fr'); '' = the broadcast's default track. */
  audioLang: string
  /** Recently tuned channel numbers, most recent first (max 6; remembered on this device). */
  recent: string[]
  /** Tune the selected tile (or open the first one). */
  tune: (channel: string) => void
  /** Open the channel in a new tile; returns false when the grid is full. */
  add: (channel: string) => boolean
  remove: (key: string) => void
  /** Forget a channel in Recently watched. */
  removeRecent: (channel: string) => void
  /** Replace the whole Recently watched list (Clear all, and its Undo). */
  setRecent: (recent: string[]) => void
  removeAll: () => void
  focus: (key: string) => void
  setSoundOn: (on: boolean) => void
  setHearAll: (on: boolean) => void
  /** Set one tile's volume (0-100); also remembered as the device's last-used volume. */
  setTileVolume: (key: string, v: number) => void
  setQuality: (q: Quality | null) => void
  /** Change one tile's quality (its stream restarts; other tiles are untouched). null = follow the default. */
  setTileQuality: (key: string, q: Quality | null) => void
  /** Move a tile to a 0-based position. */
  moveTile: (key: string, to: number) => void
  /** Swap two tiles' positions (drag and drop). */
  swapTiles: (a: string, b: string) => void
  setFavoritesOnly: (on: boolean) => void
  setCaptions: (c: CaptionMode) => void
  setCaptionStyle: (patch: Partial<CaptionStyle>) => void
  resetCaptionStyle: () => void
  setAudioLang: (lang: string) => void
}

const newKey = () => Math.random().toString(36).slice(2, 10)

/** Where things are remembered:
 *  - open tiles → sessionStorage: a reload brings them back, but a new tab or
 *    tomorrow's visit starts empty instead of silently grabbing tuners;
 *  - device preferences (quality, captions mode, favourites filter, recently
 *    watched) → localStorage: kept for good. Account-level ones (favourites)
 *    live on the server: see "Preferences" in docs/architecture.md.
 *  Every access is guarded — storage can be blocked (private mode etc.). */
const SESSION_KEYS = ['tiles', 'audioKey', 'hearAll'] as const

function safe<T>(fn: () => T, fallback: T): T {
  try { return fn() } catch { return fallback }
}

const splitStorage: StateStorage = {
  getItem: (name) => {
    const prefs = safe(() => JSON.parse(localStorage.getItem(name) ?? 'null'), null)
    const session = safe(() => JSON.parse(sessionStorage.getItem(name) ?? 'null'), null)
    if (!prefs && !session) return null
    const state = { ...(prefs?.state ?? {}) }
    // Tiles saved permanently by older versions are ignored: fresh visit = empty.
    for (const k of SESSION_KEYS) delete state[k]
    Object.assign(state, session?.state ?? {})
    return JSON.stringify({ state, version: prefs?.version ?? session?.version ?? 0 })
  },
  setItem: (name, value) => {
    const { state, version } = JSON.parse(value)
    const session: Record<string, unknown> = {}
    const prefs: Record<string, unknown> = { ...state }
    for (const k of SESSION_KEYS) {
      session[k] = state[k]
      delete prefs[k]
    }
    safe(() => sessionStorage.setItem(name, JSON.stringify({ state: session, version })), undefined)
    safe(() => localStorage.setItem(name, JSON.stringify({ state: prefs, version })), undefined)
  },
  removeItem: (name) => {
    safe(() => sessionStorage.removeItem(name), undefined)
    safe(() => localStorage.removeItem(name), undefined)
  },
}

export const useWatch = create<WatchState>()(
  persist(
    (set, get) => ({
      tiles: [],
      audioKey: null,
      soundOn: false,
      hearAll: false,
      volume: 100,
      quality: null,
      favoritesOnly: false,
      captions: 'off',
      captionStyle: DEFAULT_CAPTION_STYLE,
      audioLang: '',
      recent: [],

      tune: (channel) => {
        const { tiles, audioKey } = get()
        // Already on screen → just select that tile (no duplicate stream).
        const existing = tiles.find((t) => t.channel === channel)
        if (existing) {
          set({ audioKey: existing.key, recent: withRecent(get().recent, channel) })
          return
        }
        const target = tiles.find((t) => t.key === audioKey) ?? tiles[0]
        if (!target) {
          get().add(channel)
          return
        }
        if (target.channel === channel) {
          set({ recent: withRecent(get().recent, channel) })
          return
        }
        // New key → the old player unmounts (stops its stream) and a new one starts.
        const key = newKey()
        set({
          tiles: tiles.map((t, i) => (t.key === target.key ? { key, channel, volume: get().volume, ...(i >= 4 ? { quality: 'low' as const } : {}) } : t)),
          audioKey: key,
          recent: withRecent(get().recent, channel),
        })
      },

      add: (channel) => {
        const { tiles } = get()
        // The same channel twice would only waste a tuner and server CPU.
        const existing = tiles.find((t) => t.channel === channel)
        if (existing) {
          set({ audioKey: existing.key, recent: withRecent(get().recent, channel) })
          return false
        }
        if (tiles.length >= maxTiles()) return false
        const gl = guestTileLimit()
        if (gl !== null && tiles.length >= gl) return false
        const key = newKey()
        set({ tiles: [...tiles, { key, channel, volume: get().volume, ...(tiles.length >= 4 ? { quality: 'low' as const } : {}) }], audioKey: key, recent: withRecent(get().recent, channel) })
        return true
      },

      remove: (key) => {
        const tiles = get().tiles.filter((t) => t.key !== key)
        const audioKey = get().audioKey === key ? tiles[0]?.key ?? null : get().audioKey
        set({ tiles, audioKey })
      },

      removeRecent: (channel) => set({ recent: get().recent.filter((c) => c !== channel) }),

      setRecent: (recent) => set({ recent }),

      removeAll: () => set({ tiles: [], audioKey: null, hearAll: false }),

      focus: (key) => set({ audioKey: key }),
      setSoundOn: (soundOn) => set({ soundOn }),
      setHearAll: (hearAll) => set({ hearAll }),
      setTileVolume: (key, v) => {
        const volume = Math.max(0, Math.min(100, Math.round(v)))
        set({ tiles: get().tiles.map((t) => (t.key === key ? { ...t, volume } : t)), volume })
      },
      setQuality: (quality) => set({ quality }),
      setTileQuality: (key, q) =>
        set({ tiles: get().tiles.map((t) => (t.key === key ? { key: t.key, channel: t.channel, volume: t.volume, ...(q ? { quality: q } : {}) } : t)) }),
      moveTile: (key, to) => {
        const tiles = [...get().tiles]
        const from = tiles.findIndex((t) => t.key === key)
        if (from < 0) return
        const [t] = tiles.splice(from, 1)
        tiles.splice(Math.max(0, Math.min(tiles.length, to)), 0, t)
        set({ tiles })
      },
      swapTiles: (a, b) => {
        const tiles = [...get().tiles]
        const i = tiles.findIndex((t) => t.key === a)
        const j = tiles.findIndex((t) => t.key === b)
        if (i < 0 || j < 0 || i === j) return
        ;[tiles[i], tiles[j]] = [tiles[j], tiles[i]]
        set({ tiles })
      },
      setFavoritesOnly: (favoritesOnly) => set({ favoritesOnly }),
      setCaptions: (captions) => set({ captions }),
      setCaptionStyle: (patch) => set({ captionStyle: { ...get().captionStyle, ...patch } }),
      resetCaptionStyle: () => set({ captionStyle: DEFAULT_CAPTION_STYLE }),
      setAudioLang: (audioLang) => set({ audioLang }),
    }),
    {
      name: 'td-watch',
      storage: createJSONStorage(() => splitStorage),
      // Sound always starts off after a reload — autoplay rules require a tap.
      // Drop duplicate tiles saved by older versions.
      merge: (persisted, current) => {
        const p = (persisted ?? {}) as Partial<WatchState>
        const seen = new Set<string>()
        const tiles = (p.tiles ?? []).filter((t) => !seen.has(t.channel) && !!seen.add(t.channel))
        const audioKey = tiles.some((t) => t.key === p.audioKey) ? p.audioKey ?? null : tiles[0]?.key ?? null
        const recent = Array.isArray(p.recent)
          ? [...new Set(p.recent.filter((c) => typeof c === 'string'))].slice(0, MAX_RECENT)
          : []
        const volume = typeof p.volume === 'number' && p.volume >= 0 && p.volume <= 100 ? Math.round(p.volume) : 100
        return { ...current, ...p, volume, tiles, audioKey, recent, captionStyle: sanitizeCaptionStyle(p.captionStyle) }
      },
      partialize: (s) => ({ tiles: s.tiles, audioKey: s.audioKey, hearAll: s.hearAll, volume: s.volume, quality: s.quality, favoritesOnly: s.favoritesOnly, captions: s.captions, captionStyle: s.captionStyle, audioLang: s.audioLang, recent: s.recent }),
    },
  ),
)
