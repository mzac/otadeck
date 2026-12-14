import { CSSProperties, useEffect, useRef, useState } from 'react'
import { RetroValues } from '../store/theme'

/** "5" -> "05", "5.1" -> "5-1" (how old Sony sets showed it). */
export function osdNumber(channel: string) {
  const [major, minor] = channel.split('.')
  return minor ? `${major}-${minor}` : major.padStart(2, '0')
}

const OSD_MS = 3000
const NOTE_MS = 1500
const BURST_MS = 300
const WARM_MS = 1200

/** "VOL ▮▮▮▮▯▯▯▯": 8 segments, at least one lit while the volume is above 0. */
export function volBar(volume: number) {
  const on = volume <= 0 ? 0 : Math.max(1, Math.round((volume / 100) * 8))
  return `VOL ${'▮'.repeat(on)}${'▯'.repeat(8 - on)}`
}

/** Each effect slider as a 0–1 CSS variable on .retro-screen (read by the .retro-* rules in index.css). */
export function retroVars(fx: RetroValues): CSSProperties {
  const v = (n: number) => n / 100
  return {
    '--fx-scan': v(fx.scan), '--fx-mask': v(fx.mask), '--fx-glow': v(fx.glow), '--fx-curve': v(fx.curve),
    '--fx-snow': v(fx.snow), '--fx-flicker': v(fx.flicker), '--fx-vhold': v(fx.vhold), '--fx-hhold': v(fx.hhold),
    '--fx-vhs': v(fx.vhs), '--fx-fringe': v(fx.fringe), '--fx-comet': v(fx.comet), '--fx-bloom': v(fx.bloom),
    '--fx-ghost': v(fx.ghost), '--fx-chroma': v(fx.chroma),
  } as CSSProperties
}

/** The one static filter on the <video>: glow and colour. Never animated; no blur on small (compact) tiles. */
export function retroFilter(fx: RetroValues, compact: boolean): string {
  const parts: string[] = []
  const g = fx.glow / 100
  if (g > 0) {
    if (!compact) parts.push(`blur(${(0.6 * g).toFixed(2)}px)`)
    parts.push(`saturate(${1 + 0.3 * g})`, `contrast(${1 + 0.1 * g})`, `brightness(${1 + 0.08 * g})`)
  }
  if (fx.color === 'warm') parts.push('sepia(.18)', 'saturate(1.2)')
  if (fx.color === 'washed') parts.push('saturate(.75)', 'contrast(.92)', 'brightness(1.05)')
  if (fx.color === 'bw') parts.push('grayscale(1)', 'contrast(1.1)')
  return parts.join(' ') || 'none'
}

export function useReducedMotion() {
  const q = () => window.matchMedia?.('(prefers-reduced-motion: reduce)')
  const [r, setR] = useState(() => !!q()?.matches)
  useEffect(() => {
    const m = q()
    if (!m) return
    const h = () => setR(m.matches)
    m.addEventListener?.('change', h)
    return () => m.removeEventListener?.('change', h)
  }, [])
  return r
}

/** Average gap between random slips: 90 s at hold 10, down to 8 s at 100. */
export const slipInterval = (hold: number) => (90 - ((hold - 10) * 82) / 90) * 1000
/** Random gap: ±50% around the average, never under 8 s. */
export const slipDelay = (hold: number, rnd = Math.random()) => Math.max(8000, slipInterval(hold) * (0.5 + rnd))

interface Props {
  channel: string
  fx: RetroValues
  compact?: boolean
  muted?: boolean
  /** Tile volume 0-100: the OSD shows a bar when it changes. */
  volume?: number
  /** Changing this number plays one slip now (Settings preview feedback). */
  poke?: number
  /** A short green note from outside (VOL bars from the knob, "PICTURE OK"). `force` shows it even with the OSD off. */
  notice?: { id: number; text: string; force?: boolean } | null
  /** A bad-reception fault is on: the snow layer is needed even when the Snow slider is 0. */
  snowFault?: boolean
}

/**
 * CRT look for a player tile, rendered inside .retro-screen next to .retro-picture (which holds the <video>).
 * At most 4 .retro-layer elements: glass (scanlines, phosphor mask, vignette, glare), grain, flicker + hum bar,
 * and one container for the transients (static burst, VHS tracking, warm-up). All CSS; the only JS is one
 * timer chain per tile that sets data-slip on .retro-picture. A layer exists only while its slider is above 0.
 */
export function RetroEffect({ channel, fx, compact, muted, volume = 100, poke = 0, notice, snowFault }: Props) {
  const reduced = useReducedMotion()
  const root = useRef<HTMLSpanElement>(null)
  const [osd, setOsd] = useState(true)
  const [burst, setBurst] = useState(true)
  const [warm, setWarm] = useState(true)
  const [note, setNote] = useState<string | null>(null)
  const prevMuted = useRef(muted)
  const prevVolume = useRef(volume)
  const picture = () => root.current?.parentElement?.querySelector<HTMLElement>('.retro-picture') ?? null

  const slip = (kind: 'v' | 'h') => {
    const pic = picture()
    if (!pic || pic.dataset.slip || pic.closest<HTMLElement>('.retro-screen')?.dataset.fault) return // never two at once, none during TV trouble
    pic.dataset.slip = kind
    const clear = () => { delete pic.dataset.slip; pic.removeEventListener('animationend', clear) }
    pic.addEventListener('animationend', clear)
    window.setTimeout(clear, 1200)
  }
  const slipRef = useRef(slip)
  slipRef.current = slip

  // Channel start or change: OSD number, static burst, and one vertical roll when the hold knob is up.
  useEffect(() => {
    setOsd(true)
    setBurst(true)
    const a = window.setTimeout(() => setOsd(false), OSD_MS)
    const b = window.setTimeout(() => setBurst(false), BURST_MS)
    if (fx.vhold > 0 && !reduced) slipRef.current('v')
    return () => { window.clearTimeout(a); window.clearTimeout(b) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [channel])

  // Power-on warm-up: only when the tile appears.
  useEffect(() => {
    const t = window.setTimeout(() => setWarm(false), WARM_MS)
    const pic = picture()
    if (pic && fx.warmup && !reduced) {
      pic.dataset.warm = '1'
      window.setTimeout(() => { delete pic.dataset.warm }, 300)
    }
    return () => window.clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // MUTE / VOL ▮▮▮▮▯▯▯▯ note on the screen for 1.5 s.
  useEffect(() => {
    if (prevMuted.current === muted && prevVolume.current === volume) return
    const muteChanged = prevMuted.current !== muted
    prevMuted.current = muted
    prevVolume.current = volume
    if (muted && !muteChanged) return // volume dragged on a tile you can't hear
    setNote(muted ? 'MUTE' : volBar(volume))
    const t = window.setTimeout(() => setNote(null), NOTE_MS)
    return () => window.clearTimeout(t)
  }, [muted, volume])

  // Notes from the knobs: VOL bars, PICTURE OK.
  useEffect(() => {
    if (!notice) return
    setNote(notice.text)
    const t = window.setTimeout(() => setNote(null), NOTE_MS)
    return () => window.clearTimeout(t)
  }, [notice])
  const noteForced = !!notice?.force && note === notice.text

  // Random slips while the hold knob is up. One timeout chain; paused while the page is hidden.
  const hold = Math.max(fx.vhold, fx.hhold)
  useEffect(() => {
    if (reduced || hold <= 0) return
    let t: number
    const next = () => {
      t = window.setTimeout(() => {
        if (!document.hidden) {
          const kind = fx.vhold > 0 && (fx.hhold <= 0 || Math.random() < 0.5) ? 'v' : 'h'
          slipRef.current(kind)
        }
        next()
      }, slipDelay(hold))
    }
    next()
    return () => window.clearTimeout(t)
  }, [hold, fx.vhold, fx.hhold, reduced])

  // Preview feedback: one slip right now.
  useEffect(() => {
    if (poke > 0 && !reduced) slipRef.current(fx.vhold > 0 && (fx.hhold <= 0 || poke % 2 === 1) ? 'v' : 'h')
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [poke])

  const glass = [fx.scan > 0 && 'scan', fx.mask > 0 && 'mask', fx.curve > 0 && 'curve'].filter(Boolean).join(' ')
  const showBurst = burst && fx.burst && !reduced
  const showWarm = warm && fx.warmup && !reduced
  const showTrack = fx.vhs > 0 && !reduced
  const transients = showBurst || showWarm || showTrack

  return (
    <>
      <span ref={root} hidden />
      {glass && <div className="retro-layer retro-glass" data-testid="retro-glass" data-layers={glass} aria-hidden />}
      {(fx.snow > 0 || snowFault) && <div className="retro-layer retro-noise" data-testid="retro-noise" aria-hidden />}
      {fx.flicker > 0 && (
        <div className="retro-layer retro-flicker" data-testid="retro-flicker" aria-hidden>
          <div className="retro-flick" />
          <div className="retro-hum" />
        </div>
      )}
      {transients && (
        <div className="retro-layer retro-transient" data-testid="retro-transient" aria-hidden>
          {showBurst && <div key={channel} className="retro-burst" data-testid="retro-burst" />}
          {showTrack && (
            <>
              <div className="retro-track" data-testid="retro-track" />
              <div className="retro-track-bar" />
            </>
          )}
          {showWarm && <div className="retro-warm" data-testid="retro-warm" />}
        </div>
      )}
      {fx.osd && osd && <div className="retro-osd" data-testid="retro-osd" aria-hidden>{osdNumber(channel)}</div>}
      {(fx.osd || noteForced) && note && <div className="retro-osd retro-osd-note" data-testid="retro-osd-note" aria-hidden>{note}</div>}
    </>
  )
}
