import { RetroValues } from '../store/theme'
import { RetroEffect, retroFilter, retroVars } from './RetroEffect'

const BARS = 'linear-gradient(90deg, #c8c8c8 0 14.28%, #c8c800 0 28.56%, #00c8c8 0 42.84%, #00c800 0 57.12%, #c800c8 0 71.4%, #c80000 0 85.68%, #0000c8 0 100%)'

/** Settings preview: the real Retro TV layers over colour bars. No stream, no tuner. */
export function RetroPreview({ fx, poke, channel }: { fx: RetroValues; poke: number; channel: number }) {
  return (
    <div className="relative aspect-video w-full max-w-sm overflow-hidden rounded-lg bg-black" data-testid="retro-preview">
      <div className={`retro-screen${fx.screen43 ? '' : ' retro-wide'}`} data-testid="retro-screen" style={retroVars(fx)}>
        <div className="retro-picture" data-testid="retro-picture">
          <div className="absolute inset-0" style={{ background: BARS, filter: retroFilter(fx, false) }}>
            <div className="absolute inset-x-0 bottom-0 h-1/4" style={{ background: 'linear-gradient(90deg, #111 0 25%, #fff 0 50%, #444 0 75%, #999 0 100%)' }} />
          </div>
        </div>
        <RetroEffect channel={String(channel)} fx={fx} poke={poke} />
      </div>
    </div>
  )
}
