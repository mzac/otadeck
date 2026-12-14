import { memo, useCallback, useEffect, useRef, useState, type CSSProperties } from 'react'
import { Link } from 'react-router-dom'
import { LayoutGrid, Maximize2, Search, Settings as SettingsIcon, Star, Tv } from 'lucide-react'
import { CARD_SIZES, useCardSize } from '../store/theme'
import type { Channel, GuideChannel } from '../api'
import { useAuth } from '../store/auth'
import { useTv } from '../store/tv'
import { useWatch } from '../store/watch'
import { useChannelFilter } from '../lib/useChannelFilter'
import { useNow } from '../lib/useNow'
import { currentProgram, fmtTime, nextProgram, progress } from '../lib/time'
import { channelStyle } from '../lib/channelColor'
import { ChannelLogo } from './ChannelLogo'
import { LiveBadge } from './LiveBadge'
import { dimProps, LiveInfo, useLive } from '../lib/live'
import { RecentChips } from './RecentChips'

interface CardProps {
  c: Channel
  g: GuideChannel | undefined
  now: number
  info: LiveInfo
  fav: boolean
  canFavorite: boolean
  onTune: (num: string) => void
  onToggleFav: (num: string) => void
}

const Card = memo(function Card({ c, g, now, info, fav, canFavorite, onTune, onToggleFav }: CardProps) {
  const dim = dimProps(info)
  const prog = currentProgram(g, now)
  const next = prog ? nextProgram(g, now) : undefined
  return (
    <li data-testid="channel-card" data-channel={c.GuideNumber} data-live-dimmed={info.dimmed || undefined} title={dim.title} aria-description={dim['aria-description']} className={`relative ch-tint ${dim.className}`} style={{ ...channelStyle(c.GuideNumber), contentVisibility: 'auto', containIntrinsicSize: 'auto 124px' }}>
      <button
        className="ch-card w-full min-h-24 flex flex-col items-stretch gap-2 p-3 text-left rounded-lg border border-surface-4 bg-surface-2 hover:bg-surface-3 hover:border-accent/50 disabled:opacity-50 disabled:hover:bg-surface-2 disabled:hover:border-surface-4 transition-colors"
        onClick={() => onTune(c.GuideNumber)}
        disabled={!!c.DRM}
        title={c.DRM ? 'Copy-protected channel' : `Watch ${c.GuideName}`}
      >
        <div className="flex items-baseline gap-1.5 w-full min-w-0 pr-7">
          <span className="ch-num font-mono text-xs font-semibold text-muted">{c.GuideNumber}</span>
          <span className="text-sm font-semibold truncate" data-testid="card-name">{c.GuideName}</span>
          {c.DRM ? <span className="text-[10px] text-muted">DRM</span> : null}
          <LiveBadge info={info} className="ml-auto self-center" />
        </div>
        <div className="flex items-center gap-3 w-full min-w-0">
          <ChannelLogo src={g?.ImageURL} size="lg" name={c.GuideName} />
          <div className="min-w-0 flex-1">
            {prog ? (
              <>
                <div className="text-sm truncate" data-testid="card-title">{prog.Title}</div>
                <div className="text-xs text-muted whitespace-nowrap">until {fmtTime(prog.EndTime)}</div>
                <div className="h-1 mt-1 bg-surface-4 rounded-full overflow-hidden">
                  <div data-testid="card-progress" className="ch-fill h-full bg-accent" style={{ width: `${progress(prog, now)}%` }} />
                </div>
                {next && <div className="text-xs text-muted truncate mt-0.5">Next: {next.Title} · {fmtTime(next.StartTime)}</div>}
              </>
            ) : (
              <div className="text-xs text-muted">{c.HD ? 'HD' : 'SD'}{c.VideoCodec ? ` · ${c.VideoCodec}` : ''}</div>
            )}
          </div>
          {prog?.ImageURL && <ProgramArt src={prog.ImageURL} />}
        </div>
      </button>
      {canFavorite && (
        <button
          className="absolute top-1 right-1 w-8 h-8 flex items-center justify-center rounded-full text-muted hover:text-warning"
          aria-pressed={fav}
          aria-label={`${fav ? 'Remove favorite' : 'Add favorite'}: ${c.GuideName}`}
          onClick={() => onToggleFav(c.GuideNumber)}
        >
          <Star className={`w-4 h-4 ${fav ? 'fill-warning text-warning' : ''}`} />
        </button>
      )}
    </li>
  )
}, (a, b) =>
  a.c === b.c && a.g === b.g && a.now === b.now && a.fav === b.fav && a.canFavorite === b.canFavorite &&
  a.onTune === b.onTune && a.onToggleFav === b.onToggleFav &&
  a.info.watching === b.info.watching && a.info.dimmed === b.info.dimmed)

/** "What's on now": one box per channel, shown by Watch when nothing is playing. */
export function ChannelGrid({ hideToolbar = false }: { hideToolbar?: boolean }) {
  const now = useNow(30_000)
  const { q, setQ, list, favOnly, setFavOnly, favorites, toggleFav, canFavorite, guideMap, total } = useChannelFilter(now)
  const tune = useWatch((s) => s.tune)
  const live = useLive()
  const loading = useTv((s) => s.loading)
  const guideUnavailable = useTv((s) => s.guideUnavailable)
  const isAdmin = useAuth((s) => !!s.user?.is_admin)
  const cardSize = useCardSize((s) => s.size)
  const setCardSize = useCardSize((s) => s.setSize)
  const zoom = CARD_SIZES.find((x) => x.value === cardSize)?.zoom ?? 1
  const sizeLabel = CARD_SIZES.find((x) => x.value === cardSize)?.label ?? 'Compact'
  const sizeSlider = (
    <label className="hidden lg:flex items-center gap-2 text-xs text-muted" title={`Card size: ${sizeLabel}`}>
      <LayoutGrid className="w-3.5 h-3.5" aria-hidden />
      <span className="sr-only">Card size</span>
      <input
        type="range"
        min={1}
        max={4}
        step={1}
        value={cardSize}
        onChange={(e) => setCardSize(Number(e.target.value))}
        aria-valuetext={sizeLabel}
        data-testid="card-size"
        className="w-24 accent-[var(--color-accent)]"
      />
      <Maximize2 className="w-3.5 h-3.5" aria-hidden />
    </label>
  )

  const toggleRef = useRef(toggleFav)
  toggleRef.current = toggleFav
  const onToggle = useCallback((n: string) => { void toggleRef.current(n) }, [])

  // The search text is shared with the sidebar list; start fresh the next time the grid shows.
  useEffect(() => () => setQ(''), [setQ])

  const searching = q.trim() !== ''
  const firstPlayable = list.find((c) => !c.DRM)

  let body
  if (total === 0 && loading) {
    body = (
      <ul className="grid gap-3 grid-cols-[repeat(auto-fill,minmax(340px,1fr))]" data-testid="channel-skeleton">
        {Array.from({ length: 12 }, (_, i) => <li key={i} className="h-24 rounded-lg bg-surface-2 border border-surface-4 animate-pulse" />)}
      </ul>
    )
  } else if (total === 0) {
    body = (
      <Empty title="No channels yet">
        {isAdmin ? <Link to="/settings/device" className="btn-primary"><SettingsIcon className="w-4 h-4" /> Open HDHomeRun settings</Link> : <span>Ask an administrator to scan for channels.</span>}
      </Empty>
    )
  } else if (list.length === 0 && favOnly && !searching && favorites.size === 0) {
    body = (
      <Empty title="No favorites yet">
        <span>Tap the star on a channel to add it.</span>
        <button className="btn-ghost" onClick={() => setFavOnly(false)}>Show all</button>
      </Empty>
    )
  } else if (list.length === 0) {
    body = (
      <Empty title="No channels match">
        <button className="btn-ghost" onClick={() => { setQ(''); setFavOnly(false) }}>Clear</button>
      </Empty>
    )
  } else {
    body = (
      <ul className="ch-grid grid gap-3 grid-cols-[repeat(auto-fill,minmax(340px,1fr))]" style={{ '--card-zoom': zoom } as CSSProperties}>
        {list.map((c) => (
          <Card key={c.GuideNumber} c={c} g={guideMap.get(c.GuideNumber)} now={now} info={live(c.GuideNumber)} fav={favorites.has(c.GuideNumber)} canFavorite={canFavorite} onTune={tune} onToggleFav={onToggle} />
        ))}
      </ul>
    )
  }

  return (
    <div data-testid="channel-grid" className="space-y-4">
      {!hideToolbar && <div className="flex flex-wrap items-center gap-3">
        <div className="relative flex-1 min-w-[12rem] max-w-md">
          <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 w-4 h-4 text-muted pointer-events-none" />
          <input
            data-channel-search
            className="input pl-8"
            placeholder="Search channels or shows"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && firstPlayable) tune(firstPlayable.GuideNumber)
            }}
          />
        </div>
        {canFavorite && (
          <button
            onClick={() => setFavOnly(!favOnly)}
            aria-pressed={favOnly}
            className={`inline-flex items-center gap-1 px-2.5 py-1 text-xs rounded-full border transition-colors ${
              favOnly ? 'border-warning text-warning bg-warning/10' : 'border-surface-4 text-muted hover:text-gray-200'
            }`}
          >
            <Star className={`w-3.5 h-3.5 ${favOnly ? 'fill-current' : ''}`} /> Favorites
          </button>
        )}
        <span className="text-xs text-muted ml-auto">{list.length} {list.length === 1 ? 'channel' : 'channels'}</span>
        {sizeSlider}
      </div>}
      {hideToolbar && <div className="hidden lg:flex justify-end">{sizeSlider}</div>}
      {guideUnavailable && <div className="text-xs text-muted">Guide unavailable — channels still work</div>}
      {!searching && <RecentChips />}
      {body}
    </div>
  )
}

/** Small 16:9 picture of the current programme; hidden when it does not load. */
function ProgramArt({ src }: { src: string }) {
  const [broken, setBroken] = useState(false)
  if (broken) return null
  return <img src={src} alt="" loading="lazy" data-testid="card-art" className="h-14 sm:h-16 aspect-video flex-shrink-0 rounded-md object-cover" onError={() => setBroken(true)} />
}

function Empty({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col items-center gap-3 text-center text-sm text-muted py-12">
      <Tv className="w-10 h-10" />
      <div className="font-medium text-gray-200">{title}</div>
      {children}
    </div>
  )
}
