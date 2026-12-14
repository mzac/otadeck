import { useTv } from '../store/tv'

export const ALL_BUSY_TIP = 'All tuners are in use — only channels already playing can be watched'

export interface LiveInfo {
  /** viewers on this channel right now (0 = nobody) */
  watching: number
  /** every tuner is busy and nobody watches this channel, so it can't be started */
  dimmed: boolean
  /** badge text, e.g. "2 watching"; null when nobody watches */
  label: string | null
  /** tooltip / aria-description for a dimmed row, else undefined */
  note: string | undefined
}

/** One rule for every channel surface (list, guide, the planned grid): LIVE badge and "all tuners busy" dimming. */
export function liveInfo(channel: string, viewers: Record<string, number>, inUse: number, limit: number): LiveInfo {
  const watching = viewers[channel] ?? 0
  const dimmed = watching === 0 && limit > 0 && inUse >= limit
  return { watching, dimmed, label: watching > 0 ? `${watching} watching` : null, note: dimmed ? ALL_BUSY_TIP : undefined }
}

/** Reactive version of `liveInfo` for a channel number. */
export function useLive(): (channel: string) => LiveInfo {
  const viewers = useTv((s) => s.channelViewers)
  const inUse = useTv((s) => s.activeStreams)
  const limit = useTv((s) => s.streamLimit)
  return (channel) => liveInfo(channel, viewers, inUse, limit)
}

/** Attributes for a dimmed row: faded, with the reason as tooltip and accessible description. */
export function dimProps(info: LiveInfo): { className: string; title?: string; 'aria-description'?: string } {
  return info.dimmed
    ? { className: 'opacity-50', title: info.note, 'aria-description': info.note }
    : { className: '' }
}
