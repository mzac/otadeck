import { RefObject, useEffect, useRef, useState } from 'react'
import type { SyncInfo } from '../lib/liveSync'
import { api, Quality, SourceInfo, Tuner } from '../api'

/** One received HLS fragment: when it finished loading and how big it was. */
export interface FragSample { t: number; bytes: number }

interface Props {
  channel: string
  /** this tile's stream id (the server finds the tuner serving it) */
  streamId?: string
  videoRef: RefObject<HTMLVideoElement | null>
  frags: RefObject<FragSample[]>
  /** false on native HLS (iOS), where the browser gives us no download stats */
  hasHls: boolean
  source: SourceInfo | null
  quality?: Quality
  behind: number
  sync?: () => SyncInfo
}

interface Live {
  res: string
  fps: number | null
  kbps: number | null
  buffer: number
  decoded: number
  dropped: number
}

const WINDOW_MS = 10_000

function barColor(pct: number) {
  return pct >= 80 ? 'bg-green-500' : pct >= 50 ? 'bg-yellow-400' : 'bg-red-500'
}

function Bar({ label, pct }: { label: string; pct?: number }) {
  const v = pct == null ? null : Math.max(0, Math.min(100, pct))
  return (
    <div data-testid={`stat-bar-${label}`} className="min-w-0">
      <div className="flex justify-between gap-1">
        <span>{label}</span>
        <span>{v == null ? '–' : `${v}%`}</span>
      </div>
      <div className="h-1 rounded-full bg-white/20 overflow-hidden">
        {v != null && <div className={`h-full ${barColor(v)}`} style={{ width: `${v}%` }} />}
      </div>
    </div>
  )
}

function Row({ k, v }: { k: string; v: string }) {
  return (
    <div className="flex gap-1 min-w-0">
      <span className="text-white/60 shrink-0">{k}</span>
      <span className="truncate">{v}</span>
    </div>
  )
}

/** "Stats for nerds" — only mounted while open, so all polling stops on close. */
export function StatsOverlay({ channel, streamId, videoRef, frags, hasHls, source, quality, behind, sync }: Props) {
  const [syncInfo, setSyncInfo] = useState<SyncInfo | null>(null)
  const [live, setLive] = useState<Live | null>(null)
  const [tuner, setTuner] = useState<Tuner | null>(null)
  const [tunerErr, setTunerErr] = useState(false)
  const last = useRef<{ t: number; frames: number } | null>(null)

  useEffect(() => {
    last.current = null
    const tick = () => {
      const v = videoRef.current
      if (!v) return
      const now = performance.now()
      const q = v.getVideoPlaybackQuality?.()
      const frames = q?.totalVideoFrames ?? 0
      let fps: number | null = null
      if (last.current && now > last.current.t) {
        fps = ((frames - last.current.frames) * 1000) / (now - last.current.t)
      }
      last.current = { t: now, frames }
      let buffer = 0
      for (let i = 0; i < v.buffered.length; i++) {
        if (v.currentTime >= v.buffered.start(i) - 0.1 && v.currentTime <= v.buffered.end(i)) {
          buffer = v.buffered.end(i) - v.currentTime
        }
      }
      let kbps: number | null = null
      if (hasHls) {
        const recent = (frags.current ?? []).filter((f) => now - f.t <= WINDOW_MS)
        if (recent.length) kbps = (recent.reduce((s, f) => s + f.bytes, 0) * 8) / WINDOW_MS
      }
      if (sync) setSyncInfo({ ...sync() })
      setLive({
        res: v.videoWidth ? `${v.videoWidth}×${v.videoHeight}` : '–',
        fps,
        kbps,
        buffer,
        decoded: frames,
        dropped: q?.droppedVideoFrames ?? 0,
      })
    }
    tick()
    const id = window.setInterval(tick, 1000)
    return () => window.clearInterval(id)
  }, [videoRef, frags, hasHls, sync])

  useEffect(() => {
    let stopped = false
    const poll = async () => {
      try {
        if (!streamId) return
        const { tuner } = await api.streamSignal(streamId)
        if (stopped) return
        setTuner(tuner)
        setTunerErr(false)
      } catch {
        if (!stopped) setTunerErr(true)
      }
    }
    poll()
    const id = window.setInterval(poll, 5000)
    return () => {
      stopped = true
      window.clearInterval(id)
    }
  }, [channel, streamId])

  const srcText = source
    ? `${source.label} ${source.codec_label}${source.fps ? ` ${Math.round(source.fps)}fps` : ''}`
    : '–'
  const bitrate = live?.kbps == null ? null : live.kbps >= 1000 ? `${(live.kbps / 1000).toFixed(1)} Mbps` : `${Math.round(live.kbps)} kbps`

  return (
    <div
      data-testid="stats-overlay"
      className="absolute left-2 bottom-14 z-10 w-[calc(100%-1rem)] max-w-sm pointer-events-none rounded bg-black/70 p-1.5 font-mono text-[10px] leading-[13px] text-white"
    >
      <div className="grid grid-cols-2 gap-x-3">
        <Row k="Source" v={srcText} />
        <Row k="Output" v={live?.res ?? '–'} />
        <Row k="FPS" v={live?.fps == null ? '–' : live.fps.toFixed(1)} />
        {hasHls && <Row k="Bitrate" v={bitrate ?? '–'} />}
        <Row k="Buffer" v={`${(live?.buffer ?? 0).toFixed(1)}s`} />
        <Row k="Behind" v={`${behind.toFixed(1)}s`} />
        {sync && (
          <Row
            k="Sync"
            v={
              syncInfo?.errorMs != null
                ? `±${Math.round(Math.abs(syncInfo.errorMs))} ms`
                : syncInfo?.idle === 'shifted' ? 'off (paused)' : syncInfo?.idle === 'nopdt' ? 'off (no timecodes)' : '…'
            }
          />
        )}
        <Row k="Frames" v={`${live?.decoded ?? 0} (${live?.dropped ?? 0} dropped)`} />
        <Row k="Quality" v={quality ?? 'default'} />
      </div>
      <div className="mt-1 border-t border-white/20 pt-1">
        {tuner ? (
          <>
            <div className="flex justify-between">
              <span>Tuner {tuner.number}</span>
              <span>{tuner.NetworkRate != null ? `${(tuner.NetworkRate / 1e6).toFixed(1)} Mbps` : ''}</span>
            </div>
            <div className="mt-0.5 grid grid-cols-3 gap-2">
              <Bar label="Signal" pct={tuner.SignalStrengthPercent} />
              <Bar label="SNQ" pct={tuner.SignalQualityPercent} />
              <Bar label="Symbol" pct={tuner.SymbolQualityPercent} />
            </div>
          </>
        ) : (
          <span className="text-white/60">{tunerErr ? 'Tuner info unavailable' : 'Tuner info…'}</span>
        )}
      </div>
    </div>
  )
}
