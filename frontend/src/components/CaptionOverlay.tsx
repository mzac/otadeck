import { RefObject, useEffect, useState } from 'react'

/** Draws closed captions ourselves — big, bottom-centred, white text with a soft
 *  dark shadow and no box — the way Netflix does, instead of letting the browser render CEA-608 cues
 *  small and wherever the broadcaster positioned them (often top-left).
 *
 *  The browser's caption tracks stay in mode "hidden": cues keep arriving and
 *  firing `cuechange`, but the browser draws nothing. Text scales with the
 *  tile (≈5% of its height), so it's large in a single/fullscreen tile and
 *  still readable in a 4-up grid. */

const MAX_LINES = 3

/** Broadcasters time captions tightly to speech (often 1–2 s, some < 1 s), so
 *  they flash by. Hold each caption for a minimum reading time — a new caption
 *  still replaces it immediately, so captions never lag behind the dialogue. */
export function readingTime(lines: string[]): number {
  const chars = lines.join(' ').length
  return Math.min(6000, Math.max(2500, 1000 + chars * 60))
}

function cueLines(track: TextTrack): string[] {
  const cues = track.activeCues
  if (!cues) return []
  const lines: string[] = []
  // 608 decoders emit one cue per screen row, in no guaranteed order:
  // put them back top-to-bottom by their row ("line"), then by start time.
  const rowOf = (c: TextTrackCue) => {
    const line = (c as VTTCue).line
    return typeof line === 'number' ? line : 0
  }
  const ordered = Array.from(cues).sort((a, b) => rowOf(a) - rowOf(b) || a.startTime - b.startTime)
  for (const cue of ordered) {
    const text = (cue as VTTCue).text ?? ''
    for (const raw of text.split('\n')) {
      // Strip WebVTT/608 markup like <c.white> or {\an7}; keep the words.
      const line = raw.replace(/<[^>]+>/g, '').replace(/\{[^}]*\}/g, '').trim()
      if (line && lines[lines.length - 1] !== line) lines.push(line)
    }
  }
  return lines
}

function isCaptionTrack(t: TextTrack) {
  return t.kind === 'captions' || t.kind === 'subtitles'
}

export function CaptionOverlay({
  videoRef,
  boxRef,
  enabled,
  lifted,
  track,
}: {
  videoRef: RefObject<HTMLVideoElement | null>
  boxRef: RefObject<HTMLDivElement | null>
  enabled: boolean
  /** Controls bar is showing — move captions above it. */
  lifted: boolean
  /** Only this caption track (id or label); null = all of them. */
  track?: string | null
}) {
  const [lines, setLines] = useState<string[]>([])
  const [height, setHeight] = useState(0)

  // Follow the active cues of every caption track.
  useEffect(() => {
    const v = videoRef.current
    if (!v || !enabled) {
      setLines([])
      return
    }
    const attached = new Set<TextTrack>()
    let shown: string[] = []
    let shownAt = 0
    let clearTimer: number | undefined
    const update = () => {
      const all: string[] = []
      for (const t of Array.from(v.textTracks)) {
        if (isCaptionTrack(t) && (!track || t.id === track || t.label === track)) all.push(...cueLines(t))
      }
      const next = all.slice(-MAX_LINES)
      if (next.length > 0) {
        // New (or continuing) caption: show it right away.
        window.clearTimeout(clearTimer)
        if (next.join('\n') !== shown.join('\n')) {
          shown = next
          shownAt = performance.now()
          setLines(next)
        }
        return
      }
      // The broadcast cleared the screen: keep the caption until it has been
      // readable for long enough, then clear (unless a new one arrives first).
      if (shown.length === 0) return
      const remaining = readingTime(shown) - (performance.now() - shownAt)
      window.clearTimeout(clearTimer)
      const clear = () => {
        shown = []
        setLines([])
      }
      if (remaining <= 0) clear()
      else clearTimer = window.setTimeout(clear, remaining)
    }
    const attach = () => {
      for (const t of Array.from(v.textTracks)) {
        if (!isCaptionTrack(t) || attached.has(t)) continue
        attached.add(t)
        t.addEventListener('cuechange', update)
      }
      update()
    }
    attach()
    v.textTracks.addEventListener('addtrack', attach)
    return () => {
      window.clearTimeout(clearTimer)
      v.textTracks.removeEventListener('addtrack', attach)
      attached.forEach((t) => t.removeEventListener('cuechange', update))
    }
  }, [videoRef, enabled, track])

  // Size text from the tile's height (also covers fullscreen).
  useEffect(() => {
    const box = boxRef.current
    if (!box) return
    const ro = new ResizeObserver(([entry]) => setHeight(entry.contentRect.height))
    ro.observe(box)
    return () => ro.disconnect()
  }, [boxRef])

  if (!enabled || lines.length === 0) return null

  const fontSize = Math.round(Math.min(44, Math.max(13, height * 0.05)))
  return (
    <div
      className="absolute inset-x-0 z-[5] flex justify-center pointer-events-none transition-[bottom] duration-300"
      style={{ bottom: lifted ? 64 : Math.max(10, height * 0.06) }}
      aria-live="off"
      data-testid="captions"
    >
      <div className="max-w-[90%] text-center" style={{ fontSize, lineHeight: 1.35 }}>
        {lines.map((line, i) => (
          <div key={i}>
            <span
              className="text-white px-[0.2em]"
              style={{
                // Netflix-style: no box — white text with a soft dark glow
                // plus a slight drop shadow, readable on any picture.
                textShadow:
                  '0 0 0.12em rgba(0,0,0,0.95), 0 0 0.3em rgba(0,0,0,0.75), 0.06em 0.06em 0.12em rgba(0,0,0,0.9)',
                fontWeight: 500,
                fontFamily: 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif',
              }}
            >
              {line}
            </span>
          </div>
        ))}
      </div>
    </div>
  )
}
