import { useMemo, useRef, useState } from 'react'
import { RetroValues, useRetroGl } from '../store/theme'
import { RetroEffect, retroFilter, retroVars, useReducedMotion } from './RetroEffect'
import { RetroGL } from './RetroGL'

const COLORS = ['#c8c8c8', '#c8c800', '#00c8c8', '#00c800', '#c800c8', '#c80000', '#0000c8']
const BARS = `linear-gradient(90deg, ${COLORS.map((c, i) => `${c} 0 ${((i + 1) * 100) / 7}%`).join(', ')})`
const STRIP = ['#111', '#fff', '#444', '#999']

/** Settings preview: the real Retro TV layers over colour bars. No stream, no tuner. With camera effects on, the same shader runs on a small canvas with a moving white bar. */
export function RetroPreview({ fx, poke, channel, gl }: { fx: RetroValues; poke: number; channel: number; gl?: boolean }) {
  const reduced = useReducedMotion()
  const [failed, setFailed] = useState(false)
  const source = useMemo(() => {
    const c = document.createElement('canvas')
    c.width = 640
    c.height = 360
    return c
  }, [])
  const ref = useRef<HTMLCanvasElement>(source)
  const paint = useRef((t: number) => {
    const g = source.getContext('2d')
    if (!g) return
    const w = source.width
    const h = source.height
    COLORS.forEach((c, i) => { g.fillStyle = c; g.fillRect(Math.floor((i * w) / 7), 0, Math.ceil(w / 7) + 1, h * 0.75) })
    STRIP.forEach((c, i) => { g.fillStyle = c; g.fillRect((i * w) / 4, h * 0.75, w / 4 + 1, h * 0.25) })
    const x = reducedRef.current ? 0.35 : ((t / 1000) * 0.2) % 1.2 - 0.1
    g.fillStyle = '#fff'
    g.fillRect(x * w, 0, w * 0.05, h)
  })
  const reducedRef = useRef(reduced)
  reducedRef.current = reduced
  const useGl = !!gl && !failed
  return (
    <div className="relative aspect-video w-full max-w-sm overflow-hidden rounded-lg bg-black" data-testid="retro-preview">
      <div className={`retro-screen${fx.screen43 ? '' : ' retro-wide'}`} data-testid="retro-screen" style={retroVars(fx)}>
        <div className="retro-picture" data-testid="retro-picture">
          <div className="absolute inset-0" style={{ background: BARS, filter: useGl ? 'none' : retroFilter(fx, false) }}>
            <div className="absolute inset-x-0 bottom-0 h-1/4" style={{ background: 'linear-gradient(90deg, #111 0 25%, #fff 0 50%, #444 0 75%, #999 0 100%)' }} />
          </div>
          {useGl && (
            <RetroGL
              source={ref}
              fx={fx}
              cover={fx.screen43}
              comet={!reduced}
              paint={paint.current}
              onFail={() => { setFailed(true); useRetroGl.getState().setFailed() }}
            />
          )}
        </div>
        <RetroEffect channel={String(channel)} fx={fx} poke={poke} />
      </div>
    </div>
  )
}
