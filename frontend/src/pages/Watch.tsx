import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { ListVideo, Settings as SettingsIcon, Headphones, Square, Tv, X, Maximize, Minimize } from 'lucide-react'
import { useAuth } from '../store/auth'
import { useTv } from '../store/tv'
import { useWatch } from '../store/watch'
import { Player } from '../components/Player'
import { ignoreKey } from '../lib/keys'
import { useFavorites } from '../lib/favorites'
import { ChannelList } from '../components/ChannelList'
import { ChannelGrid } from '../components/ChannelGrid'
import { RecentChips } from '../components/RecentChips'
import { useGridMode } from '../store/theme'
import { Dialog } from '../components/Dialog'
import { useDialog } from '../lib/dialog'

const IDLE_MS = 4 * 60 * 60 * 1000
const GRACE_S = 60

/** After 4 h without input, ask "Still watching?"; no answer within 60 s stops every stream. */
function useIdleGuard(active: boolean, onTimeout: () => void) {
  const [deadline, setDeadline] = useState<number | null>(null)
  const [left, setLeft] = useState(GRACE_S)
  const cb = useRef(onTimeout)
  cb.current = onTimeout

  useEffect(() => {
    setDeadline(null)
    if (!active) return
    let idle = 0
    let grace = 0
    const arm = () => {
      window.clearTimeout(idle)
      window.clearTimeout(grace)
      setDeadline(null)
      idle = window.setTimeout(() => {
        setLeft(GRACE_S)
        setDeadline(Date.now() + GRACE_S * 1000)
        grace = window.setTimeout(() => cb.current(), GRACE_S * 1000)
      }, IDLE_MS)
    }
    const evs = ['pointerdown', 'keydown', 'touchstart']
    evs.forEach((e) => window.addEventListener(e, arm, true))
    arm()
    return () => {
      evs.forEach((e) => window.removeEventListener(e, arm, true))
      window.clearTimeout(idle)
      window.clearTimeout(grace)
    }
  }, [active])

  useEffect(() => {
    if (deadline === null) return
    const id = window.setInterval(() => setLeft(Math.max(0, Math.ceil((deadline - Date.now()) / 1000))), 1000)
    return () => window.clearInterval(id)
  }, [deadline])

  return deadline === null ? null : left
}

type FsEl = HTMLElement & { webkitRequestFullscreen?: () => void }
type FsDoc = Document & { webkitFullscreenElement?: Element | null; webkitExitFullscreen?: () => void }
const fsElement = () => (document as FsDoc).fullscreenElement ?? (document as FsDoc).webkitFullscreenElement ?? null

/**
 * Whole-grid fullscreen. Uses the Fullscreen API on the grid; where an element can't go
 * fullscreen (iPhone) it falls back to "theater mode", a fixed full-viewport overlay.
 */
function useMultiView(gridRef: React.RefObject<HTMLDivElement | null>, active: boolean) {
  const [fs, setFs] = useState(false)
  const [theater, setTheater] = useState(false)

  useEffect(() => {
    const h = () => setFs(!!gridRef.current && fsElement() === gridRef.current)
    document.addEventListener('fullscreenchange', h)
    document.addEventListener('webkitfullscreenchange', h)
    return () => {
      document.removeEventListener('fullscreenchange', h)
      document.removeEventListener('webkitfullscreenchange', h)
    }
  }, [gridRef])

  const exit = useCallback(() => {
    setTheater(false)
    if (gridRef.current && fsElement() === gridRef.current) {
      const d = document as FsDoc
      if (document.exitFullscreen) document.exitFullscreen().catch(() => {})
      else d.webkitExitFullscreen?.()
    }
  }, [gridRef])

  const enter = useCallback(() => {
    const el = gridRef.current as FsEl | null
    if (!el) return
    if (el.requestFullscreen) el.requestFullscreen().catch(() => setTheater(true))
    else if (el.webkitRequestFullscreen) el.webkitRequestFullscreen()
    else setTheater(true)
  }, [gridRef])

  const on = fs || theater
  const toggle = useCallback(() => (on ? exit() : enter()), [on, exit, enter])

  useEffect(() => {
    if (!active && on) exit()
  }, [active, on, exit])

  useEffect(() => {
    if (!theater) return
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') setTheater(false) }
    window.addEventListener('keydown', key)
    document.body.style.overflow = 'hidden'
    window.scrollTo(0, 1) // nudges Safari to tuck its address bar away
    return () => {
      window.removeEventListener('keydown', key)
      document.body.style.overflow = ''
    }
  }, [theater])

  return { on, theater, toggle, exit }
}

export function WatchPage() {
  const { tiles, audioKey, soundOn, quality, captions, focus, remove, tune, setTileQuality, moveTile, swapTiles, removeAll, setSoundOn, hearAll: hearAllPref, setHearAll, setTileVolume, volume: lastVolume } = useWatch()
  const { device, channels, guideMap, loading, error, refreshStreams } = useTv()
  const user = useAuth((s) => s.user)
  const [sheet, setSheet] = useState(false)
  const gridRef = useRef<HTMLDivElement>(null)
  const mv = useMultiView(gridRef, tiles.length > 1)
  const mvRef = useRef(mv)
  mvRef.current = mv

  // Tiles stay in the DOM in the order they were opened and are only moved visually (CSS order):
  // re-inserting a <video> pauses it, and a moved tile must never restart.
  const seqRef = useRef(new Map<string, number>())
  const seq = seqRef.current
  tiles.forEach((t) => { if (!seq.has(t.key)) seq.set(t.key, seq.size) })
  const domTiles = [...tiles].sort((a, b) => (seq.get(a.key) ?? 0) - (seq.get(b.key) ?? 0))

  // Drag a tile by its handle onto another to swap (pointer events: mouse, pen and touch).
  const [drag, setDrag] = useState<{ key: string; over: string | null } | null>(null)
  const startDrag = (key: string) => (e: React.PointerEvent) => {
    if (e.button !== 0 && e.pointerType === 'mouse') return
    e.preventDefault()
    e.stopPropagation()
    let over: string | null = null
    setDrag({ key, over })
    const find = (ev: PointerEvent) => {
      const el = document.elementFromPoint(ev.clientX, ev.clientY)?.closest<HTMLElement>('[data-tile-key]')
      const k = el?.dataset.tileKey ?? null
      return k && k !== key ? k : null
    }
    const move = (ev: PointerEvent) => {
      const k = find(ev)
      if (k !== over) { over = k; setDrag({ key, over }) }
    }
    const end = (ev: PointerEvent) => {
      cleanup()
      const k = ev.type === 'pointerup' ? find(ev) : null
      setDrag(null)
      if (k) swapTiles(key, k)
    }
    const cleanup = () => {
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', end)
      window.removeEventListener('pointercancel', end)
    }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', end)
    window.addEventListener('pointercancel', end)
  }
  const idleLeft = useIdleGuard(tiles.length > 0, removeAll)
  const gridMode = useGridMode((s) => s.mode)
  const isLarge = useMediaQuery('(min-width: 1024px)')

  // Bookmarkable link: /?ch=5.1 tunes that channel once the lineup is loaded, then cleans the URL.
  const [params] = useSearchParams()
  const navigate = useNavigate()
  const wanted = params.get('ch')
  const handled = useRef(false)
  useEffect(() => {
    if (wanted === null || handled.current || channels.length === 0) return
    handled.current = true
    const c = channels.find((x) => x.GuideNumber === wanted)
    if (c && !c.DRM) tune(c.GuideNumber)
    navigate('/', { replace: true })
  }, [wanted, channels, tune, navigate])

  // Keyboard shortcuts owned by the page: 1-9, channel up/down, "/".
  const { favorites, canFavorite } = useFavorites()
  const favoritesOnly = useWatch((s) => s.favoritesOnly)
  // Channel up/down for the selected tile (keys, and the CHANNEL knob in fullscreen).
  const stepChannel = (step: number) => {
    const sel = tiles.find((t) => t.key === audioKey)
    if (!sel || channels.length === 0) return
    const onScreen = new Set(tiles.filter((t) => t !== sel).map((t) => t.channel))
    const from = channels.findIndex((c) => c.GuideNumber === sel.channel)
    for (let i = 1; i <= channels.length; i++) {
      const c = channels[(((from < 0 ? (step > 0 ? -1 : 0) : from) + step * i) % channels.length + channels.length) % channels.length]
      if (c.DRM || onScreen.has(c.GuideNumber) || c.GuideNumber === sel.channel) continue
      if (favoritesOnly && canFavorite && !favorites.has(c.GuideNumber)) continue
      tune(c.GuideNumber)
      break
    }
  }
  const keyRef = useRef<(e: KeyboardEvent) => void>(() => {})
  keyRef.current = (e) => {
    if (ignoreKey(e)) return
    const k = e.key
    if (/^[1-9]$/.test(k)) {
      const t = tiles[Number(k) - 1]
      if (!t) return
      focus(t.key)
    } else if (k === 'PageDown' || k === 'ChannelDown' || k === 'PageUp' || k === 'ChannelUp') {
      stepChannel(k === 'PageDown' || k === 'ChannelDown' ? 1 : -1)
    } else if (k === 'F' && e.shiftKey) {
      if (tiles.length < 2) return
      mvRef.current.toggle()
    } else if (k === '/') {
      const find = () =>
        Array.from(document.querySelectorAll<HTMLInputElement>('input[data-channel-search]')).find((el) => el.offsetParent !== null)
      const el = find()
      if (el) el.focus()
      else {
        setSheet(true)
        window.setTimeout(() => find()?.focus(), 50)
      }
    } else return
    e.preventDefault()
  }
  useEffect(() => {
    const h = (e: KeyboardEvent) => keyRef.current(e)
    window.addEventListener('keydown', h)
    return () => window.removeEventListener('keydown', h)
  }, [])

  // Keep the stream counter fresh.
  useEffect(() => {
    refreshStreams()
    const id = window.setInterval(() => { if (!useTv.getState().sseConnected) refreshStreams() }, 10_000)
    return () => window.clearInterval(id)
  }, [refreshStreams, tiles.length])

  const notConfigured = device && !device.configured
  const offline = device?.configured && device.online === false
  const n = tiles.length
  const compact = n > 1
  const hearAll = hearAllPref && n > 1
  const showGrid = n === 0 && !notConfigured && !offline && (gridMode === 'on' || gridMode === 'both' || (gridMode === 'large' && isLarge))
  // "On, with channel list": on large screens the sidebar stays and its search drives the grid too.
  const listBeside = showGrid && gridMode === 'both' && isLarge

  // 1 tile: big. 2: side by side. 3–4: 2×2. 5–9 (big screens): 3 columns. Phones in portrait stack them.
  const grid = n <= 1 ? 'grid-cols-1' : n <= 4 ? 'grid-cols-1 sm:grid-cols-2' : 'grid-cols-1 sm:grid-cols-2 xl:grid-cols-3'
  const fit = n === 2 ? '' : n >= 5 && n <= 6 ? 'lg:max-w-[calc((100dvh-7rem)*8/3)]' : 'lg:max-w-[calc((100dvh-7rem)*16/9)]'
  // Multi-view fullscreen / theater: tiles fill the screen. 2 side by side (stacked in portrait), 3 = one large + two small, 4 = 2x2.
  const mvLayout =
    n === 2 ? 'mv-2 grid-cols-2 grid-rows-1 portrait:grid-cols-1 portrait:grid-rows-2'
    : n === 3 ? 'mv-3 grid-cols-[2fr_1fr] grid-rows-2 portrait:grid-cols-2 portrait:grid-rows-[2fr_1fr]'
    : n <= 4 ? 'mv-4 grid-cols-2 grid-rows-2'
    : n <= 6 ? 'mv-6 grid-cols-3 grid-rows-2 portrait:grid-cols-2 portrait:grid-rows-3'
    : 'mv-9 grid-cols-3 grid-rows-3'
  const mvShell = mv.theater ? 'fixed inset-0 z-[70] h-dvh w-screen' : 'h-full w-full'

  return (
    <div className="flex h-full min-h-0">
      <section className="flex-1 min-w-0 overflow-y-auto p-2 sm:p-4">
        {notConfigured || offline ? (
          <Notice
            title={notConfigured ? 'No HDHomeRun configured' : 'HDHomeRun unreachable'}
            body={notConfigured ? 'Tell OTADeck where your tuner is to start watching.' : device?.error ?? ''}
            admin={!!user?.is_admin}
          />
        ) : showGrid ? (
          <ChannelGrid hideToolbar={listBeside} />
        ) : n === 0 ? (
          <div className="h-full flex flex-col items-center justify-center text-center gap-3 text-muted px-6">
            <Tv className="w-12 h-12" />
            <div className="text-gray-200 font-medium">Pick a channel to start watching</div>
            <div className="text-sm max-w-sm">
              Tap a channel to watch it. Use <b className="text-gray-200">+</b> to watch more channels side by side, as many as you have tuners (4 on one screen, or 6 or 9 on big screens).
            </div>
            <button className="btn-primary lg:hidden mt-2" onClick={() => setSheet(true)}>
              <ListVideo className="w-4 h-4" /> Browse channels
            </button>
            <div className="mt-4 w-full max-w-md text-left"><RecentChips /></div>
            {loading && <div className="text-xs">Loading channels…</div>}
            {error && <div className="text-xs text-danger">{error}</div>}
          </div>
        ) : (
          <div className={`mx-auto ${fit}`}>
          {n > 1 && (
            <div className="flex justify-end gap-2 mb-2">
              <button
                className={`btn-ghost py-1 px-2.5 text-xs ${hearAll ? 'ring-1 ring-accent text-accent' : ''}`}
                aria-pressed={hearAll}
                onClick={() => setHearAll(!hearAll)}
                title="Hear every tile at once"
              >
                <Headphones className="w-3.5 h-3.5" /> Hear all
              </button>
              <button className="btn-ghost py-1 px-2.5 text-xs" onClick={mv.toggle} title="Full screen for all tiles (Shift+F)">
                <Maximize className="w-3.5 h-3.5" /> Full screen
              </button>
              <button className="btn-ghost py-1 px-2.5 text-xs" onClick={removeAll} title="Stop every stream on this screen">
                <Square className="w-3.5 h-3.5" /> Stop all
              </button>
            </div>
          )}
          <div
            ref={gridRef}
            data-testid="tile-grid"
            data-multiview={mv.on ? (mv.theater ? 'theater' : 'fullscreen') : undefined}
            className={mv.on ? `${mv.theater ? '' : 'relative '}grid gap-1 bg-black p-1 ${mvShell} ${mvLayout}` : `grid ${grid} gap-2 sm:gap-3`}
          >
            {mv.on && (
              <button
                className="absolute left-1/2 top-1 z-20 -translate-x-1/2 inline-flex items-center gap-1.5 rounded-full bg-black/70 px-3 py-1 text-xs text-white hover:bg-black/90"
                style={{ marginTop: 'env(safe-area-inset-top)' }}
                onClick={mv.exit}
                aria-label="Exit full screen"
              >
                <Minimize className="w-3.5 h-3.5" /> Exit
              </button>
            )}
            {domTiles.map((t) => {
              const i = tiles.indexOf(t)
              return (
              <Player
                key={t.key}
                tileKey={t.key}
                order={i}
                className={mv.on ? `min-h-0 min-w-0 ${n === 3 && i === 0 ? 'row-span-2 portrait:row-span-1 portrait:col-span-2' : ''}` : undefined}
                dragging={drag?.key === t.key}
                dropTarget={drag?.over === t.key}
                onDragStart={startDrag(t.key)}
                channel={t.channel}
                channelName={channels.find((c) => c.GuideNumber === t.channel)?.GuideName ?? ''}
                guide={guideMap.get(t.channel)}
                quality={t.quality ?? quality ?? undefined}
                qualityOverride={t.quality}
                defaultQuality={quality ?? undefined}
                index={i}
                count={n}
                onQuality={(q) => setTileQuality(t.key, q)}
                onMove={(to) => moveTile(t.key, to)}
                captions={captions}
                audible={hearAll || t.key === audioKey}
                selected={t.key === audioKey}
                soundOn={soundOn}
                volume={t.volume ?? lastVolume}
                onVolume={(v) => setTileVolume(t.key, v)}
                compact={compact}
                onSelect={() => focus(t.key)}
                onUnmute={() => setSoundOn(true)}
                onMuteToggle={() => setSoundOn(!soundOn)}
                onClose={() => remove(t.key)}
              />
              )
            })}
          </div>
          </div>
        )}
      </section>

      {/* Desktop: channel sidebar */}
      <aside className={`${showGrid && gridMode !== 'both' ? 'hidden' : 'hidden lg:flex'} w-80 xl:w-96 flex-shrink-0 flex-col border-l border-surface-4 bg-surface-1`}>
        <ChannelList />
      </aside>

      {/* Phone/tablet: floating button + bottom sheet */}
      {!notConfigured && !offline && n > 0 && (
        <button
          className="lg:hidden fixed right-4 bottom-[calc(4.5rem+env(safe-area-inset-bottom))] z-30 btn-primary rounded-full shadow-lg px-4 py-3"
          onClick={() => setSheet(true)}
        >
          <ListVideo className="w-5 h-5" /> Channels
        </button>
      )}
      {idleLeft !== null && (
        <StillWatching left={idleLeft} />
      )}
      {sheet && (
        <Dialog
          label="Channels"
          onClose={() => setSheet(false)}
          overlayClass="lg:hidden fixed inset-0 z-50 flex flex-col justify-end bg-black/50"
          className="bg-surface-1 rounded-t-2xl h-[80dvh] flex flex-col pb-safe shadow-2xl"
        >
          <div className="flex items-center justify-between px-4 pt-3">
            <div className="font-semibold">Channels</div>
            <button className="icon-btn" onClick={() => setSheet(false)} aria-label="Close"><X className="w-5 h-5" /></button>
          </div>
          <ChannelList onPicked={() => setSheet(false)} />
        </Dialog>
      )}
    </div>
  )
}

function useMediaQuery(query: string) {
  const [match, setMatch] = useState(() => window.matchMedia(query).matches)
  useEffect(() => {
    const mq = window.matchMedia(query)
    const on = () => setMatch(mq.matches)
    mq.addEventListener('change', on)
    on()
    return () => mq.removeEventListener('change', on)
  }, [query])
  return match
}

function StillWatching({ left }: { left: number }) {
  const box = useRef<HTMLDivElement>(null)
  useDialog(box, { lockScroll: true, trap: true })
  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center bg-black/60 p-4">
      <div ref={box} role="alertdialog" aria-modal="true" aria-labelledby="idle-title" aria-describedby="idle-body" className="card p-5 max-w-sm w-full text-center space-y-3 shadow-2xl">
        <div id="idle-title" className="font-semibold">Still watching?</div>
        <div id="idle-body" className="text-sm text-muted">Streams stop in {left} s to free the tuners.</div>
        <button className="btn-primary">Keep watching</button>
      </div>
    </div>
  )
}

function Notice({ title, body, admin }: { title: string; body: string; admin: boolean }) {
  return (
    <div className="h-full flex items-center justify-center p-6">
      <div className="card p-6 max-w-md text-center space-y-3">
        <Tv className="w-10 h-10 mx-auto text-muted" />
        <div className="font-semibold">{title}</div>
        <div className="text-sm text-muted break-words">{body}</div>
        {admin ? (
          <Link to="/settings/device" className="btn-primary">
            <SettingsIcon className="w-4 h-4" /> Open settings
          </Link>
        ) : (
          <div className="text-xs text-muted">Ask an administrator to set up the tuner.</div>
        )}
      </div>
    </div>
  )
}
