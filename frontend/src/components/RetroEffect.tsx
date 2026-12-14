import { useEffect, useState } from 'react'

/** "5" -> "05", "5.1" -> "5-1" (how old Sony sets showed it). */
export function osdNumber(channel: string) {
  const [major, minor] = channel.split('.')
  return minor ? `${major}-${minor}` : major.padStart(2, '0')
}

const OSD_MS = 3000
const BURST_MS = 300

/**
 * CRT look for a player tile: scanlines, grain, vignette (all CSS, see .retro-* in index.css),
 * a green channel number for ~3 s and a short static burst whenever the channel starts or changes.
 * Rendered inside .retro-screen, under the captions and controls. No per-frame JS.
 */
export function RetroEffect({ channel }: { channel: string }) {
  const [osd, setOsd] = useState(true)
  const [burst, setBurst] = useState(true)

  useEffect(() => {
    setOsd(true)
    setBurst(true)
    const a = window.setTimeout(() => setOsd(false), OSD_MS)
    const b = window.setTimeout(() => setBurst(false), BURST_MS)
    return () => { window.clearTimeout(a); window.clearTimeout(b) }
  }, [channel])

  return (
    <>
      <div className="retro-layer retro-noise" data-testid="retro-noise" aria-hidden />
      <div className="retro-layer retro-scanlines" data-testid="retro-scanlines" aria-hidden />
      <div className="retro-layer retro-vignette" data-testid="retro-vignette" aria-hidden />
      {burst && <div key={channel} className="retro-layer retro-burst" data-testid="retro-burst" aria-hidden />}
      {osd && <div className="retro-osd" data-testid="retro-osd" aria-hidden>{osdNumber(channel)}</div>}
    </>
  )
}
