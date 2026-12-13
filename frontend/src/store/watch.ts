import { create } from 'zustand'
import { persist } from 'zustand/middleware'
import { Quality } from '../api'

export const MAX_TILES = 4

export interface Tile {
  /** Stable key so React keeps a tile's <video> when others are removed. */
  key: string
  channel: string
}

interface WatchState {
  tiles: Tile[]
  /** Which tile's audio is playing. */
  audioKey: string | null
  /** Browsers block autoplay with sound — false until the user taps unmute. */
  soundOn: boolean
  quality: Quality | null
  /** Show only favourite channels (Watch list and Guide). */
  favoritesOnly: boolean
  /** Tune the selected tile (or open the first one). */
  tune: (channel: string) => void
  /** Open the channel in a new tile; returns false when the grid is full. */
  add: (channel: string) => boolean
  remove: (key: string) => void
  removeAll: () => void
  focus: (key: string) => void
  setSoundOn: (on: boolean) => void
  setQuality: (q: Quality | null) => void
  setFavoritesOnly: (on: boolean) => void
}

const newKey = () => Math.random().toString(36).slice(2, 10)

export const useWatch = create<WatchState>()(
  persist(
    (set, get) => ({
      tiles: [],
      audioKey: null,
      soundOn: false,
      quality: null,
      favoritesOnly: false,

      tune: (channel) => {
        const { tiles, audioKey } = get()
        const target = tiles.find((t) => t.key === audioKey) ?? tiles[0]
        if (!target) {
          get().add(channel)
          return
        }
        if (target.channel === channel) return
        // New key → the old player unmounts (stops its stream) and a new one starts.
        const key = newKey()
        set({ tiles: tiles.map((t) => (t.key === target.key ? { key, channel } : t)), audioKey: key })
      },

      add: (channel) => {
        const { tiles } = get()
        if (tiles.length >= MAX_TILES) return false
        const key = newKey()
        set({ tiles: [...tiles, { key, channel }], audioKey: key })
        return true
      },

      remove: (key) => {
        const tiles = get().tiles.filter((t) => t.key !== key)
        const audioKey = get().audioKey === key ? tiles[0]?.key ?? null : get().audioKey
        set({ tiles, audioKey })
      },

      removeAll: () => set({ tiles: [], audioKey: null }),

      focus: (key) => set({ audioKey: key }),
      setSoundOn: (soundOn) => set({ soundOn }),
      setQuality: (quality) => set({ quality }),
      setFavoritesOnly: (favoritesOnly) => set({ favoritesOnly }),
    }),
    {
      name: 'td-watch',
      // Sound always starts off after a reload — autoplay rules require a tap.
      partialize: (s) => ({ tiles: s.tiles, audioKey: s.audioKey, quality: s.quality, favoritesOnly: s.favoritesOnly }),
    },
  ),
)
