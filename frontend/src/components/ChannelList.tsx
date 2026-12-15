import { Plus, Search, Star } from 'lucide-react'
import { useChannelFilter } from '../lib/useChannelFilter'
import { useNow } from '../lib/useNow'
import { useWatch } from '../store/watch'
import { useMaxTiles } from '../lib/tileCount'
import { currentProgram, progress } from '../lib/time'
import { guestLimitMessage, useGuestTileLimit, useNote } from '../lib/tileLimit'
import { channelStyle } from '../lib/channelColor'
import { ChannelLogo } from './ChannelLogo'
import { LiveBadge } from './LiveBadge'
import { dimProps, useLive } from '../lib/live'

/** The lineup's codecs are the only hint: ATSC 3.0 (NextGen TV) carries HEVC video and AC-4 audio. */
const isAtsc3 = (c: { VideoCodec?: string; AudioCodec?: string }) =>
  c.VideoCodec?.toUpperCase() === 'HEVC' || c.AudioCodec?.toUpperCase() === 'AC4'

/** Searchable channel list. Tap a row to tune the selected tile; tap + to
 *  open the channel in an extra tile (up to 4, 6 or 9 per screen). */
export function ChannelList({ onPicked }: { onPicked?: () => void }) {
  const now = useNow(30_000)
  const { tiles, audioKey, tune, add } = useWatch()
  const { q, setQ, list, favOnly, setFavOnly, favorites, toggleFav, canFavorite, guideMap } = useChannelFilter(now)
  const live = useLive()
  const playing = new Set(tiles.map((t) => t.channel))
  const selected = tiles.find((t) => t.key === audioKey)?.channel
  const maxTiles = useMaxTiles()
  const full = tiles.length >= maxTiles
  const guestLimit = useGuestTileLimit()
  const guestFull = guestLimit !== null && tiles.length >= guestLimit
  const showNote = useNote((s) => s.show)

  return (
    <div className="flex flex-col min-h-0 h-full">
      <div className="p-3 space-y-2 border-b border-surface-4">
        <div className="relative">
          <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 w-4 h-4 text-muted pointer-events-none" />
          <input data-channel-search className="input pl-8" placeholder="Search channels or shows" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
        <div className="flex items-center gap-2 text-xs">
          {canFavorite && (
          <button
              onClick={() => setFavOnly(!favOnly)}
              aria-pressed={favOnly}
              className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-full border transition-colors ${
                favOnly ? 'border-warning text-warning bg-warning/10' : 'border-surface-4 text-muted hover:text-gray-200'
              }`}
            >
              <Star className={`w-3.5 h-3.5 ${favOnly ? 'fill-current' : ''}`} /> Favorites
            </button>
          )}
          <span className="text-muted ml-auto">{list.length} {list.length === 1 ? 'channel' : 'channels'}</span>
        </div>
      </div>

      <ul className="flex-1 overflow-y-auto overscroll-contain">
        {list.map((c) => {
          const g = guideMap.get(c.GuideNumber)
          const prog = currentProgram(g, now)
          const isPlaying = playing.has(c.GuideNumber)
          const isSelected = selected === c.GuideNumber
          const fav = favorites.has(c.GuideNumber)
          const info = live(c.GuideNumber)
          const dim = dimProps(info)
          return (
            <li key={c.GuideNumber} style={channelStyle(c.GuideNumber)} data-live-dimmed={info.dimmed || undefined} title={dim.title} aria-description={dim['aria-description']} className={`ch-tint ch-stripe flex items-stretch border-b border-surface-4/60 ${dim.className} ${isSelected ? 'bg-accent/10' : isPlaying ? 'bg-surface-3/50' : ''}`}>
              <button
                className="flex-1 min-w-0 flex items-center gap-3 px-3 py-2.5 text-left hover:bg-surface-3/60 active:bg-surface-3"
                onClick={() => { tune(c.GuideNumber); onPicked?.() }}
                disabled={!!c.DRM}
                title={c.DRM ? 'Copy-protected channel' : `Watch ${c.GuideName}`}
              >
                <ChannelLogo src={g?.ImageURL} name={c.GuideName} />
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-1.5">
                    <span className="font-mono text-xs text-muted">{c.GuideNumber}</span>
                    <span className="text-sm font-semibold truncate">{c.GuideName}</span>
                    {info.watching > 0 ? <LiveBadge info={info} /> : isPlaying && <span className="w-1.5 h-1.5 rounded-full bg-danger flex-shrink-0" title="Playing" />}
                    {c.DRM ? <span className="text-[10px] text-muted">DRM</span> : null}
                    {isAtsc3(c) ? <span data-testid="atsc3-hint" title="ATSC 3.0 (NextGen TV) broadcast" className="shrink-0 rounded border border-surface-4 px-1 text-[10px] leading-tight text-muted">ATSC 3.0</span> : null}
                  </div>
                  {prog ? (
                    <>
                      <div className="text-xs text-gray-300 truncate">{prog.Title}</div>
                      <div className="h-0.5 mt-1 bg-surface-4 rounded-full overflow-hidden">
                        <div className="ch-fill h-full bg-accent" style={{ width: `${progress(prog, now)}%` }} />
                      </div>
                    </>
                  ) : (
                    <div className="text-xs text-muted">{c.HD ? 'HD' : 'SD'}{c.VideoCodec ? ` · ${c.VideoCodec}` : ''}</div>
                  )}
                </div>
              </button>
              {canFavorite && <button className="px-2 text-muted hover:text-warning" onClick={() => toggleFav(c.GuideNumber)} aria-label={`${fav ? 'Remove favorite' : 'Add favorite'}: ${c.GuideName}`}>
                <Star className={`w-4 h-4 ${fav ? 'fill-warning text-warning' : ''}`} />
              </button>}
              <button
                className={`px-3 text-muted hover:text-accent disabled:opacity-30 disabled:hover:text-muted border-l border-surface-4/60 ${guestFull && !full && !isPlaying ? 'opacity-30 hover:text-muted' : ''}`}
                disabled={full || !!c.DRM || isPlaying}
                aria-disabled={guestFull && !full && !isPlaying ? true : undefined}
                onClick={() => {
                  if (guestFull) { showNote(guestLimitMessage(guestLimit!)); return }
                  add(c.GuideNumber); onPicked?.()
                }}
                title={isPlaying ? 'Already on screen' : full ? `${maxTiles} per screen is the most` : guestFull ? guestLimitMessage(guestLimit!) : 'Open in a new tile'}
                aria-label={`Open in a new tile: ${c.GuideName}`}
              >
                <Plus className="w-5 h-5" />
              </button>
            </li>
          )
        })}
        {list.length === 0 && <li className="p-6 text-center text-sm text-muted">No channels match.</li>}
      </ul>
    </div>
  )
}
