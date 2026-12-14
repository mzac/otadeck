import { create } from 'zustand'
import { useAuth } from './auth'
import { api, Channel, Device, GuideChannel, Program, VersionInfo } from '../api'

interface TvState {
  device: Device | null
  channels: Channel[]
  guide: GuideChannel[]
  guideMap: Map<string, GuideChannel>
  guideUnavailable: string | null
  loading: boolean
  error: string | null
  streamLimit: number
  activeStreams: number
  /** idle tuners according to the device itself (TVs and other apps count as busy); null = unknown */
  tunersFree: number | null
  viewers: number
  /** channel number -> viewers (all users), kept live by the event stream */
  channelViewers: Record<string, number>
  /** true while the live-update stream is connected (polling is then unnecessary) */
  sseConnected: boolean
  version: VersionInfo | null
  loadVersion: () => Promise<void>
  guideLoadedAt: number
  deviceLoadedAt: number
  load: (silent?: boolean) => Promise<void>
  loadGuide: () => Promise<void>
  mergeGuide: (more: GuideChannel[]) => void
  refreshStreams: () => Promise<void>
}

function sortChannels(a: { GuideNumber: string }, b: { GuideNumber: string }) {
  const an = parseFloat(a.GuideNumber)
  const bn = parseFloat(b.GuideNumber)
  return isNaN(an) || isNaN(bn) ? a.GuideNumber.localeCompare(b.GuideNumber) : an - bn
}

export const useTv = create<TvState>((set, get) => ({
  device: null,
  channels: [],
  guide: [],
  guideMap: new Map(),
  guideUnavailable: null,
  loading: false,
  error: null,
  streamLimit: 4,
  activeStreams: 0,
  tunersFree: null,
  viewers: 0,
  channelViewers: {},
  sseConnected: false,
  version: null,

  guideLoadedAt: 0,
  deviceLoadedAt: 0,

  loadVersion: async () => {
    try {
      set({ version: await api.version() })
    } catch { /* offline or not signed in */ }
  },

  // silent = background refresh: no loading flag, errors keep the old data.
  load: async (silent = false) => {
    if (!silent) set({ loading: true, error: null })
    try {
      // Guests may not read device status: the channel list tells them whether TV is available.
      const guest = useAuth.getState().user?.kind === 'guest' && !useAuth.getState().user?.permissions.includes('device_info')
      const device: Device = guest ? { configured: true, online: true } : await api.device()
      if (guest) {
        try {
          const { channels } = await api.channels()
          set({ device, channels: [...channels].sort(sortChannels) })
        } catch (e) {
          set({ device: { configured: true, online: false, error: e instanceof Error ? e.message : undefined }, channels: [] })
        }
      } else {
        set({ device })
        if (device.configured && device.online) {
          const { channels } = await api.channels()
          set({ channels: [...channels].sort(sortChannels) })
        } else if (!device.configured) {
          set({ channels: [] })
        }
      }
      set({ deviceLoadedAt: Date.now() })
    } catch (e) {
      if (!silent) set({ error: e instanceof Error ? e.message : 'Failed to load' })
    } finally {
      if (!silent) set({ loading: false })
    }
    get().refreshStreams()
    // Background refreshes leave the guide to its own (15 min) schedule.
    if (!silent) get().loadGuide()
  },

  // Merges into what is already loaded: keeps future programmes the new
  // response lacks (e.g. scrolled-in later slots), drops ones over 1 h old.
  loadGuide: async () => {
    try {
      const res = await api.guide()
      // Outage or empty answer while we already have data: keep it silently.
      if ((res.unavailable || !res.guide.length) && get().guide.length) return
      const old = get().guideMap
      const cutoff = Date.now() / 1000 - 3600
      const guide = [...res.guide].sort(sortChannels).map((ch) => {
        const byStart = new Map<number, Program>()
        // Old programmes overlapping the fresh range are superseded by it.
        const lo = Math.min(...ch.Guide.map((p) => p.StartTime))
        const hi = Math.max(...ch.Guide.map((p) => p.EndTime))
        for (const p of old.get(ch.GuideNumber)?.Guide ?? []) {
          if (!ch.Guide.length || p.EndTime <= lo || p.StartTime >= hi) byStart.set(p.StartTime, p)
        }
        for (const p of ch.Guide) byStart.set(p.StartTime, p)
        const progs = [...byStart.values()].filter((p) => p.EndTime >= cutoff).sort((x, y) => x.StartTime - y.StartTime)
        return { ...ch, Guide: progs }
      })
      set({
        guide,
        guideMap: new Map(guide.map((g) => [g.GuideNumber, g])),
        guideUnavailable: res.unavailable ? res.reason ?? 'Guide unavailable' : null,
        guideLoadedAt: Date.now(),
      })
    } catch {
      if (!get().guide.length) set({ guideUnavailable: 'Guide unavailable' })
    }
  },

  mergeGuide: (more) => {
    const next = get().guide.map((ch) => ({ ...ch, Guide: [...ch.Guide] }))
    for (const add of more) {
      const existing = next.find((c) => c.GuideNumber === add.GuideNumber)
      if (!existing) continue
      const seen = new Set(existing.Guide.map((p) => p.StartTime))
      existing.Guide.push(...add.Guide.filter((p) => !seen.has(p.StartTime)))
    }
    set({ guide: next, guideMap: new Map(next.map((g) => [g.GuideNumber, g])) })
  },

  refreshStreams: async () => {
    try {
      const s = await api.streams()
      set({ streamLimit: s.limit, activeStreams: s.tuners_in_use, tunersFree: s.tuners_free ?? null, viewers: s.viewers })
      // Per-channel counts only come from the event stream.
    } catch { /* ignore */ }
  },
}))
