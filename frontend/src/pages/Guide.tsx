import { useEffect, useMemo, useRef, useState } from 'react'
import { guestLimitMessage, useGuestTileLimit, useNote } from '../lib/tileLimit'
import { useNavigate } from 'react-router-dom'
import { CalendarX, Clock, Loader2, Play, Plus, Star, X } from 'lucide-react'
import { api, Program } from '../api'
import { useTv } from '../store/tv'
import { useWatch } from '../store/watch'
import { maxTiles, useMaxTiles } from '../lib/tileCount'
import { fmtDuration, fmtTime, nowUnix } from '../lib/time'
import { ChannelLogo } from '../components/ChannelLogo'
import { LiveBadge } from '../components/LiveBadge'
import { dimProps, useLive } from '../lib/live'
import { Dialog } from '../components/Dialog'
import { useFavorites } from '../lib/favorites'

const ROW_H = 60
const HEADER_H = 32
const SLOT = 1800 // 30-minute columns

function useNarrow() {
  const [narrow, setNarrow] = useState(() => window.innerWidth < 640)
  useEffect(() => {
    const on = () => setNarrow(window.innerWidth < 640)
    window.addEventListener('resize', on)
    return () => window.removeEventListener('resize', on)
  }, [])
  return narrow
}

interface Detail { prog: Program; channel: string; channelName: string; logo?: string }

export function GuidePage() {
  const { guide, channels, guideUnavailable, mergeGuide } = useTv()
  const live = useLive()
  const { tune, add, tiles, favoritesOnly, setFavoritesOnly } = useWatch()
  const guestLimit = useGuestTileLimit()
  const tileMax = useMaxTiles()
  const guestFull = guestLimit !== null && tiles.length >= guestLimit
  const showNote = useNote((s) => s.show)
  const { favorites, toggle: toggleFav, canFavorite } = useFavorites()
  const navigate = useNavigate()
  const narrow = useNarrow()
  const PX_PER_MIN = narrow ? 4 : 5
  const CH_W = narrow ? 104 : 168

  const scrollRef = useRef<HTMLDivElement>(null)
  const [detail, setDetail] = useState<Detail | null>(null)
  const [loadingMore, setLoadingMore] = useState(false)
  const fetchedFrom = useRef(0)
  const [now, setNow] = useState(nowUnix())

  useEffect(() => {
    const id = window.setInterval(() => setNow(nowUnix()), 30_000)
    return () => window.clearInterval(id)
  }, [])

  const windowStart = Math.floor(now / 3600) * 3600 - 3600
  const lastEnd = useMemo(() => {
    let max = now + 4 * 3600
    guide.forEach((c) => c.Guide.forEach((p) => { if (p.EndTime > max) max = p.EndTime }))
    return max
  }, [guide, now])
  const windowEnd = lastEnd + SLOT
  const width = ((windowEnd - windowStart) / 60) * PX_PER_MIN
  const x = (t: number) => ((t - windowStart) / 60) * PX_PER_MIN

  const slots: number[] = []
  for (let t = windowStart; t < windowEnd; t += SLOT) slots.push(t)

  const watchable = useMemo(() => new Set(channels.filter((c) => !c.DRM).map((c) => c.GuideNumber)), [channels])

  // Start scrolled to "now".
  const hasData = guide.length > 0
  function scrollToNow() {
    if (scrollRef.current) scrollRef.current.scrollLeft = Math.max(0, x(now) - 30 * PX_PER_MIN)
  }
  useEffect(() => {
    if (hasData) scrollToNow()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hasData, narrow])

  // Mouse drag-to-scroll (touch keeps native scrolling). A click right after a drag is swallowed.
  const dragged = useRef(false)
  function onPointerDown(e: React.PointerEvent<HTMLDivElement>) {
    if (e.pointerType !== 'mouse' || e.button !== 0) return
    const el = e.currentTarget
    const sx = e.clientX, sy = e.clientY, sl = el.scrollLeft, st = el.scrollTop
    dragged.current = false
    const move = (ev: PointerEvent) => {
      const dx = ev.clientX - sx, dy = ev.clientY - sy
      if (!dragged.current && Math.abs(dx) + Math.abs(dy) < 5) return
      dragged.current = true
      el.scrollLeft = sl - dx
      el.scrollTop = st - dy
    }
    const up = () => {
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', up)
      window.removeEventListener('pointercancel', up)
      if (dragged.current) window.setTimeout(() => { dragged.current = false }, 0)
    }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
    window.addEventListener('pointercancel', up)
  }

  async function loadMore() {
    const start = lastEnd - SLOT
    if (loadingMore || fetchedFrom.current >= start) return
    fetchedFrom.current = start
    setLoadingMore(true)
    try {
      const res = await api.guide(start)
      if (res.guide.length) mergeGuide(res.guide)
    } catch { /* ignore */ } finally {
      setLoadingMore(false)
    }
  }

  function watch(channel: string, newTile = false) {
    if (newTile && tiles.length < maxTiles() && (guestLimit === null || tiles.length < guestLimit)) add(channel)
    else tune(channel)
    navigate('/')
  }

  const rows = favoritesOnly && canFavorite ? guide.filter((g) => favorites.has(g.GuideNumber)) : guide

  if (!hasData) {
    return (
      <div className="h-full flex flex-col items-center justify-center gap-3 text-center text-muted p-6">
        <CalendarX className="w-10 h-10" />
        <div className="text-gray-200 font-medium">No guide data</div>
        <div className="text-sm max-w-sm">{guideUnavailable ?? 'Loading…'}</div>
      </div>
    )
  }

  return (
    <div className="h-full flex flex-col">
      <div className="flex-shrink-0 flex items-center gap-2 px-3 py-2 border-b border-surface-4 bg-surface-1 text-xs">
        {canFavorite && (
        <button
          onClick={() => setFavoritesOnly(!favoritesOnly)}
          aria-pressed={favoritesOnly}
          className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-full border transition-colors ${
            favoritesOnly ? 'border-warning text-warning bg-warning/10' : 'border-surface-4 text-muted hover:text-gray-200'
          }`}
        >
          <Star className={`w-3.5 h-3.5 ${favoritesOnly ? 'fill-current' : ''}`} /> Favorites
        </button>
        )}
        <button
          onClick={scrollToNow}
          className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full border border-surface-4 text-muted hover:text-gray-200 transition-colors"
        >
          <Clock className="w-3.5 h-3.5" /> Now
        </button>
        <span className="text-muted ml-auto">{rows.length} channels</span>
      </div>
    <div className="flex-1 min-h-0 relative">
      {favoritesOnly && rows.length === 0 && (
        <div className="absolute inset-0 z-30 flex flex-col items-center justify-center gap-2 text-center text-muted p-6">
          <Star className="w-9 h-9" />
          <div className="text-gray-200 font-medium">No favorites yet</div>
          <div className="text-sm max-w-xs">Turn off the Favorites filter and tap ☆ next to a channel to add it.</div>
        </div>
      )}
      {loadingMore && (
        <div className="absolute top-2 right-2 z-30 flex items-center gap-1.5 text-xs text-muted bg-surface-2 border border-surface-4 rounded px-2 py-1">
          <Loader2 className="w-3 h-3 animate-spin" /> Loading more…
        </div>
      )}
      <div
        ref={scrollRef}
        className="h-full overflow-auto overscroll-contain"
        onPointerDown={onPointerDown}
        onClickCapture={(e) => {
          if (dragged.current) { e.preventDefault(); e.stopPropagation(); dragged.current = false }
        }}
        onScroll={(e) => {
          const el = e.currentTarget
          if (el.scrollWidth - el.scrollLeft - el.clientWidth < 1200) loadMore()
        }}
      >
        <div style={{ width: CH_W + width, position: 'relative' }}>
          {/* Time header */}
          <div className="sticky top-0 z-20 flex bg-surface-1 border-b border-surface-4" style={{ height: HEADER_H }}>
            <div className="sticky left-0 z-30 bg-surface-1 border-r border-surface-4 flex-shrink-0" style={{ width: CH_W }} />
            <div className="relative flex-1">
              {slots.map((t) => (
                <div key={t} className="absolute top-0 h-full flex items-center border-l border-surface-4/50 pl-1.5 text-[11px] text-muted tabular-nums" style={{ left: x(t), width: (SLOT / 60) * PX_PER_MIN }}>
                  {fmtTime(t)}
                </div>
              ))}
            </div>
          </div>

          {/* Now line */}
          <div className="absolute z-10 pointer-events-none bg-danger/80" style={{ left: CH_W + x(now), top: 0, bottom: 0, width: 2 }} />

          {rows.map((g) => {
            const canWatch = watchable.has(g.GuideNumber)
            const fav = favorites.has(g.GuideNumber)
            const info = live(g.GuideNumber)
            const dim = dimProps(info)
            return (
              <div key={g.GuideNumber} className="flex border-b border-surface-4" style={{ height: ROW_H }}>
                <div className="sticky left-0 z-10 flex-shrink-0 flex bg-surface-1 border-r border-surface-4" style={{ width: CH_W }}>
                  <button
                    className={`flex-1 min-w-0 flex items-center gap-2 pl-2 text-left hover:bg-surface-3 disabled:hover:bg-surface-1 ${dim.className}`}
                    onClick={() => canWatch && watch(g.GuideNumber)}
                    disabled={!canWatch}
                    title={info.dimmed ? info.note : canWatch ? `Watch ${g.GuideName}` : undefined}
                    aria-description={dim['aria-description']}
                    data-live-dimmed={info.dimmed || undefined}
                  >
                    {!narrow && <ChannelLogo src={g.ImageURL} name={g.GuideName} />}
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5">
                        <span className="font-mono text-[10px] text-muted">{g.GuideNumber}</span>
                        <LiveBadge info={info} short={narrow} />
                      </div>
                      <div className="text-xs font-medium truncate">{g.GuideName}</div>
                    </div>
                  </button>
                  {canFavorite && (
                  <button
                    className={`flex-shrink-0 w-7 flex items-center justify-center hover:text-warning ${fav ? 'text-warning' : 'text-muted/60'}`}
                    onClick={() => toggleFav(g.GuideNumber)}
                    aria-label={fav ? `Remove ${g.GuideName} from favorites` : `Add ${g.GuideName} to favorites`}
                    title={fav ? 'Remove from favorites' : 'Add to favorites'}
                  >
                    <Star className={`w-3.5 h-3.5 ${fav ? 'fill-current' : ''}`} />
                  </button>
                  )}
                </div>
                <div className="relative flex-1">
                  {g.Guide.filter((p) => p.EndTime > windowStart && p.StartTime < windowEnd).map((p) => {
                    const left = Math.max(0, x(p.StartTime))
                    const w = Math.min(width, x(p.EndTime)) - left
                    if (w < 4) return null
                    const live = p.StartTime <= now && p.EndTime > now
                    return (
                      <button
                        key={p.StartTime}
                        className={`absolute inset-y-0 px-2 py-1.5 text-left overflow-hidden border-r border-surface-4 transition-colors ${
                          live ? 'bg-accent/15 hover:bg-accent/25' : 'bg-surface-2 hover:bg-surface-3'
                        }`}
                        style={{ left, width: w - 1 }}
                        onClick={() => setDetail({ prog: p, channel: g.GuideNumber, channelName: g.GuideName, logo: g.ImageURL })}
                      >
                        <div className="flex items-center gap-1 min-w-0">
                          <span className="text-xs font-medium truncate">{p.Title}</span>
                          {p.Filter?.includes('New') && w > 90 && (
                            <span className="text-[9px] px-1 rounded bg-success/20 text-success font-bold flex-shrink-0">NEW</span>
                          )}
                        </div>
                        {w > 100 && <div className="text-[10px] text-muted truncate">{p.EpisodeTitle ?? `${fmtTime(p.StartTime)} · ${fmtDuration(p.StartTime, p.EndTime)}`}</div>}
                      </button>
                    )
                  })}
                </div>
              </div>
            )
          })}
        </div>
      </div>

      {detail && (
        <Dialog
          label={`${detail.prog.Title}, details`}
          onClose={() => setDetail(null)}
          overlayClass="fixed inset-0 z-50 bg-black/60 flex items-end sm:items-center justify-center"
          className="card w-full sm:max-w-lg p-6 sm:p-7 space-y-4 rounded-b-none sm:rounded-b-lg pb-safe max-h-[90dvh] overflow-y-auto"
        >
            {detail.prog.ImageURL && <DetailArt src={detail.prog.ImageURL} />}
            <div className="flex items-start gap-3">
              <ChannelLogo src={detail.logo} />
              <div className="flex-1 min-w-0">
                <div className="text-lg font-semibold leading-snug">{detail.prog.Title}</div>
                {detail.prog.EpisodeTitle && <div className="text-sm text-gray-300">{detail.prog.EpisodeTitle}</div>}
                <div className="text-xs text-muted mt-1">
                  {detail.channelName} · {fmtTime(detail.prog.StartTime)}–{fmtTime(detail.prog.EndTime)} · {fmtDuration(detail.prog.StartTime, detail.prog.EndTime)}
                </div>
              </div>
              {canFavorite && (
              <button
                className={`icon-btn -mt-1 ${favorites.has(detail.channel) ? 'text-warning' : ''}`}
                onClick={() => toggleFav(detail.channel)}
                aria-label={favorites.has(detail.channel) ? 'Remove channel from favorites' : 'Add channel to favorites'}
                title={favorites.has(detail.channel) ? 'Remove channel from favorites' : 'Add channel to favorites'}
              >
                <Star className={`w-5 h-5 ${favorites.has(detail.channel) ? 'fill-current' : ''}`} />
              </button>
              )}
              <button className="icon-btn -mt-1 -mr-1" onClick={() => setDetail(null)} aria-label="Close"><X className="w-5 h-5" /></button>
            </div>
            {!!detail.prog.OriginalAirdate && (
              <div className="text-xs text-muted">
                Originally aired {new Date(detail.prog.OriginalAirdate * 1000).toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric', timeZone: 'UTC' })}
              </div>
            )}
            {detail.prog.Synopsis && <p className="text-sm text-muted leading-relaxed">{detail.prog.Synopsis}</p>}
            {watchable.has(detail.channel) && (
              <div className="flex gap-3 pt-2">
                <button className="btn-primary flex-1" onClick={() => watch(detail.channel)}>
                  <Play className="w-4 h-4" /> {detail.prog.StartTime <= now ? 'Watch now' : 'Watch channel'}
                </button>
                <button
                  className={`btn-ghost ${guestFull ? 'opacity-40' : ''}`}
                  disabled={tiles.length >= tileMax || tiles.some((t) => t.channel === detail.channel)}
                  aria-disabled={guestFull ? true : undefined}
                  onClick={() => (guestFull ? showNote(guestLimitMessage(guestLimit!)) : watch(detail.channel, true))}
                  title={tiles.some((t) => t.channel === detail.channel) ? 'Already on screen' : tiles.length >= tileMax ? `${tileMax} per screen is the most` : guestFull ? guestLimitMessage(guestLimit!) : 'Open in a new tile'}
                >
                  <Plus className="w-4 h-4" /> Add tile
                </button>
              </div>
            )}
        </Dialog>
      )}
    </div>
    </div>
  )
}

/** Show picture at the top of the programme details: full width, 16:9; hidden if it fails to load. */
function DetailArt({ src }: { src: string }) {
  const [broken, setBroken] = useState(false)
  if (broken) return null
  return (
    <img
      src={src}
      alt=""
      data-testid="detail-art"
      className="w-full aspect-video rounded-lg object-cover bg-surface-3"
      onError={() => setBroken(true)}
    />
  )
}
