import { create } from 'zustand'
import { api, Channel, Device, GuideChannel, VersionInfo } from '../api'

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
  version: VersionInfo | null
  loadVersion: () => Promise<void>
  load: () => Promise<void>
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
  version: null,

  loadVersion: async () => {
    try {
      set({ version: await api.version() })
    } catch { /* offline or not signed in */ }
  },

  load: async () => {
    set({ loading: true, error: null })
    try {
      const device = await api.device()
      set({ device })
      if (device.configured && device.online) {
        const { channels } = await api.channels()
        set({ channels: [...channels].sort(sortChannels) })
      }
    } catch (e) {
      set({ error: e instanceof Error ? e.message : 'Failed to load' })
    } finally {
      set({ loading: false })
    }
    get().refreshStreams()
    get().loadGuide()
  },

  loadGuide: async () => {
    try {
      const res = await api.guide()
      const guide = [...res.guide].sort(sortChannels)
      set({
        guide,
        guideMap: new Map(guide.map((g) => [g.GuideNumber, g])),
        guideUnavailable: res.unavailable ? res.reason ?? 'Guide unavailable' : null,
      })
    } catch {
      set({ guideUnavailable: 'Guide unavailable' })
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
      set({ streamLimit: s.limit, activeStreams: s.active })
    } catch { /* ignore */ }
  },
}))
