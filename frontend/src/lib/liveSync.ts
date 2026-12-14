import { RefObject, useEffect, useMemo, useRef } from 'react'
import type Hls from 'hls.js'
import { api } from '../api'

/**
 * Synced playback: every viewer of a channel aims at the same wall-clock moment, "server now minus the shared
 * target latency". Segments carry EXT-X-PROGRAM-DATE-TIME from the server clock; this controller measures
 * (playhead PDT - target) twice a second and nudges playbackRate (max ±5%) to close the gap, or seeks if it is
 * more than 2 s off. No messages between viewers: the shared clock does the work.
 */

const DEFAULT_TARGET_S = 7 // = 3 × SEGMENT_SECONDS + 1 on the server; /api/time overrides it
const SAMPLES = 5
const RECHECK_MS = 5 * 60_000
const TICK_MS = 500
const DEAD_ZONE_MS = 40
const MAX_NUDGE = 0.05
const SEEK_OVER_MS = 2000
const SEEK_COOLDOWN_MS = 6000
// The first alignment after joining snaps by seeking when this far off (a slow nudge would take many seconds).
const JOIN_SNAP_MS = 300

// ── Clock offset (client → server), measured NTP style, lowest round-trip wins ──
let offsetMs = 0
let targetS = DEFAULT_TARGET_S
let clockStarted = false
let clockOk = false

async function sampleOnce(): Promise<{ rtt: number; offset: number } | null> {
  try {
    const t0 = Date.now()
    const p0 = performance.now()
    const r = await api.serverTime()
    const rtt = performance.now() - p0
    if (typeof r.target_latency_s === 'number' && r.target_latency_s > 0) targetS = r.target_latency_s
    // the server stamped the reply roughly halfway through the round trip
    return { rtt, offset: r.now_ms - (t0 + rtt / 2) }
  } catch {
    return null
  }
}

async function measureClock(): Promise<void> {
  let best: { rtt: number; offset: number } | null = null
  for (let i = 0; i < SAMPLES; i++) {
    const s = await sampleOnce()
    if (s && (!best || s.rtt < best.rtt)) {
      best = s
      offsetMs = s.offset // usable right after the first sample
      clockOk = true
    }
    if (i < SAMPLES - 1) await new Promise((r) => setTimeout(r, 100))
  }
}

/** Starts measuring (once per page) and re-checks every 5 minutes. Safe to call from every tile. */
export function startClock(): void {
  if (clockStarted) return
  clockStarted = true
  void measureClock()
  window.setInterval(() => void measureClock(), RECHECK_MS)
}

/**
 * How long to wait before starting playback whose oldest frame was stamped `oldestPdtMs` (server clock). A channel
 * that just started has less video than the shared delay; starting at once would put this viewer ahead of the shared
 * position, and the controller could only fix that later by jumping back over seconds already seen. 0 = start now.
 */
export function startHoldMs(oldestPdtMs: number | null): number {
  if (oldestPdtMs == null || !Number.isFinite(oldestPdtMs) || !clockOk) return 0
  const wait = oldestPdtMs - (Date.now() + offsetMs - targetS * 1000)
  return wait > JOIN_SNAP_MS ? Math.min(wait, targetS * 1000) : 0
}

/** Seconds behind the server clock every viewer plays at. The server decides it; the default matches. */
export const targetLatency = () => targetS
export const clockOffsetMs = () => offsetMs

// ── Controller ──
export interface SyncInfo {
  /** Playhead minus target, ms (positive = ahead of the others). null while idle. */
  errorMs: number | null
  rate: number
  offsetMs: number
  /** Why it is idle: paused/time-shifted, or no program date-time in the stream. */
  idle: 'shifted' | 'nopdt' | 'starting' | null
}

type NativeVideo = HTMLVideoElement & { getStartDate?: () => Date; webkitPreservesPitch?: boolean }

/** Wall-clock ms of what is on screen now, from hls.js or Safari's native HLS. null when the stream has no PDT. */
function playheadMs(v: NativeVideo, hls: Hls | null): number | null {
  if (hls) {
    const d = hls.playingDate
    return d && !Number.isNaN(d.getTime()) ? d.getTime() : null
  }
  if (typeof v.getStartDate === 'function') {
    const d = v.getStartDate()
    return d && !Number.isNaN(d.getTime()) ? d.getTime() + v.currentTime * 1000 : null
  }
  return null
}

const testHooks = (() => {
  try {
    return import.meta.env.DEV || location.search.includes('tdtest') || localStorage.getItem('td-test-hooks') === '1'
  } catch { return false }
})()
if (testHooks) (window as unknown as Record<string, unknown>).__tdSync = {}

interface Opts {
  videoRef: RefObject<HTMLVideoElement | null>
  hlsRef: RefObject<Hls | null>
  /** The viewer's pause flag: a user pause latches "time-shifted" until Go live. */
  userPaused: RefObject<boolean>
  index: number
}

export interface LiveSync {
  read: () => SyncInfo
  /** Go live: leave the time-shifted state and jump to the shared position. false = no PDT, use the live edge. */
  rejoin: () => boolean
}

export function useLiveSync({ videoRef, hlsRef, userPaused, index }: Opts): LiveSync {
  const info = useRef<SyncInfo>({ errorMs: null, rate: 1, offsetMs: 0, idle: 'starting' })
  const shifted = useRef(false)
  const lastSeek = useRef(0)
  const measure = useRef<() => number | null>(() => null)

  measure.current = () => {
    const v = videoRef.current as NativeVideo | null
    if (!v) return null
    const ph = playheadMs(v, hlsRef.current)
    if (ph == null) return null
    return ph - (Date.now() + offsetMs - targetS * 1000)
  }

  useEffect(() => {
    startClock()
    const v = videoRef.current as NativeVideo | null
    if (!v) return
    const onPause = () => { if (userPaused.current) shifted.current = true }
    v.addEventListener('pause', onPause)
    let nudged = false
    let joined = false
    const setRate = (r: number) => {
      if (v.playbackRate !== r) v.playbackRate = r
      v.preservesPitch = true
      if ('webkitPreservesPitch' in v) v.webkitPreservesPitch = true
      info.current.rate = r
      nudged = r !== 1
    }
    const idle = (why: SyncInfo['idle']) => {
      if (nudged) setRate(1)
      info.current = { errorMs: null, rate: 1, offsetMs, idle: why }
    }
    const tick = () => {
      if (testHooks && localStorage.getItem('td-sync-off') === '1') return // tests: compare with free-running playback
      if (shifted.current || v.paused || userPaused.current) return idle('shifted')
      if (v.seeking || v.readyState < 3 || !clockOk) return idle('starting')
      const err = measure.current()
      if (err == null) return idle('nopdt')
      const abs = Math.abs(err)
      const limit = joined ? SEEK_OVER_MS : JOIN_SNAP_MS
      joined = true
      if (abs > limit) {
        if (Date.now() - lastSeek.current > SEEK_COOLDOWN_MS) {
          lastSeek.current = Date.now()
          const to = v.currentTime - err / 1000
          const s = v.seekable
          if (s.length) v.currentTime = Math.min(Math.max(to, s.start(0)), s.end(s.length - 1))
        }
        setRate(1)
      } else if (abs < DEAD_ZONE_MS) setRate(1)
      else setRate(1 - Math.sign(err) * Math.min(MAX_NUDGE, abs / 1000 / 4))
      info.current = { errorMs: err, rate: info.current.rate, offsetMs, idle: null }
    }
    if (testHooks) {
      // Live reading for tests: how far behind the local clock the picture is right now, in ms.
      ;(window as unknown as Record<string, unknown>).__tdSyncLive = (i: number) => {
        const el = document.querySelectorAll('video')[i] as NativeVideo | undefined
        const ph = el && el === v ? playheadMs(v, hlsRef.current) : null
        return ph == null ? null : { lagMs: Date.now() - ph, now: Date.now() }
      }
    }
    const id = window.setInterval(() => {
      tick()
      if (testHooks) {
        const ph = playheadMs(v, hlsRef.current)
        ;((window as unknown as Record<string, Record<number, unknown>>).__tdSync)[index] = { ...info.current, playingMs: ph, nowMs: Date.now() + offsetMs }
      }
    }, TICK_MS)
    return () => {
      v.removeEventListener('pause', onPause)
      window.clearInterval(id)
      if (nudged) v.playbackRate = 1
    }
  }, [videoRef, hlsRef, userPaused, index])

  return useMemo<LiveSync>(
    () => ({
      read: () => info.current,
      rejoin: () => {
        shifted.current = false
        const v = videoRef.current
        const err = measure.current()
        if (!v || err == null) return false
        lastSeek.current = Date.now()
        const s = v.seekable
        const to = v.currentTime - err / 1000
        if (s.length) v.currentTime = Math.min(Math.max(to, s.start(0)), s.end(s.length - 1))
        return true
      },
    }),
    [videoRef],
  )
}
