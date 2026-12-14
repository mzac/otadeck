import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { ListVideo, Settings as SettingsIcon, Headphones, Square, Tv, X } from 'lucide-react'
import { useAuth } from '../store/auth'
import { useTv } from '../store/tv'
import { useWatch } from '../store/watch'
import { Player } from '../components/Player'
import { ChannelLogo } from '../components/ChannelLogo'
import { ignoreKey } from '../lib/keys'
import { useFavorites } from '../lib/favorites'
import { ChannelList } from '../components/ChannelList'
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

export function WatchPage() {
  const { tiles, audioKey, soundOn, quality, captions, focus, remove, tune, recent, setTileQuality, moveTile, removeAll, setSoundOn, hearAll: hearAllPref, setHearAll } = useWatch()
  const { device, channels, guideMap, loading, error, refreshStreams } = useTv()
  const user = useAuth((s) => s.user)
  const [sheet, setSheet] = useState(false)
  const idleLeft = useIdleGuard(tiles.length > 0, removeAll)
  const recentChannels = recent
    .map((num) => channels.find((c) => c.GuideNumber === num))
    .filter((c): c is NonNullable<typeof c> => !!c && !c.DRM)
    .slice(0, 4)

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

  // Keyboard shortcuts owned by the page: 1-4, channel up/down, "/".
  const { favorites, canFavorite } = useFavorites()
  const favoritesOnly = useWatch((s) => s.favoritesOnly)
  const keyRef = useRef<(e: KeyboardEvent) => void>(() => {})
  keyRef.current = (e) => {
    if (ignoreKey(e)) return
    const k = e.key
    if (/^[1-4]$/.test(k)) {
      const t = tiles[Number(k) - 1]
      if (!t) return
      focus(t.key)
    } else if (k === 'PageDown' || k === 'ChannelDown' || k === 'PageUp' || k === 'ChannelUp') {
      const sel = tiles.find((t) => t.key === audioKey)
      if (!sel || channels.length === 0) return
      const step = k === 'PageDown' || k === 'ChannelDown' ? 1 : -1
      const onScreen = new Set(tiles.filter((t) => t !== sel).map((t) => t.channel))
      const from = channels.findIndex((c) => c.GuideNumber === sel.channel)
      for (let i = 1; i <= channels.length; i++) {
        const c = channels[(((from < 0 ? (step > 0 ? -1 : 0) : from) + step * i) % channels.length + channels.length) % channels.length]
        if (c.DRM || onScreen.has(c.GuideNumber) || c.GuideNumber === sel.channel) continue
        if (favoritesOnly && canFavorite && !favorites.has(c.GuideNumber)) continue
        tune(c.GuideNumber)
        break
      }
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
    const id = window.setInterval(refreshStreams, 10_000)
    return () => window.clearInterval(id)
  }, [refreshStreams, tiles.length])

  const notConfigured = device && !device.configured
  const offline = device?.configured && device.online === false
  const n = tiles.length
  const compact = n > 1
  const hearAll = hearAllPref && n > 1

  // 1 tile: big. 2: side by side. 3–4: 2×2. Phones in portrait stack them.
  const grid = n <= 1 ? 'grid-cols-1' : 'grid-cols-1 sm:grid-cols-2'
  const fit = n === 2 ? '' : 'lg:max-w-[calc((100dvh-7rem)*16/9)]'

  return (
    <div className="flex h-full min-h-0">
      <section className="flex-1 min-w-0 overflow-y-auto p-2 sm:p-4">
        {notConfigured || offline ? (
          <Notice
            title={notConfigured ? 'No HDHomeRun configured' : 'HDHomeRun unreachable'}
            body={notConfigured ? 'Tell TunerDeck where your tuner is to start watching.' : device?.error ?? ''}
            admin={!!user?.is_admin}
          />
        ) : n === 0 ? (
          <div className="h-full flex flex-col items-center justify-center text-center gap-3 text-muted px-6">
            <Tv className="w-12 h-12" />
            <div className="text-gray-200 font-medium">Pick a channel to start watching</div>
            <div className="text-sm max-w-sm">
              Tap a channel to watch it. Use <b className="text-gray-200">+</b> to watch more channels side by side, as many as you have tuners (up to 4 on one screen).
            </div>
            <button className="btn-primary lg:hidden mt-2" onClick={() => setSheet(true)}>
              <ListVideo className="w-4 h-4" /> Browse channels
            </button>
            {recentChannels.length > 0 && (
              <div className="mt-4 w-full max-w-md">
                <div className="text-xs uppercase tracking-wide mb-2">Recently watched</div>
                <div className="flex flex-wrap justify-center gap-2">
                  {recentChannels.map((c) => (
                    <button
                      key={c.GuideNumber}
                      className="btn-ghost py-1.5 px-3 text-sm gap-2 max-w-full"
                      onClick={() => tune(c.GuideNumber)}
                      title={`Watch ${c.GuideName}`}
                    >
                      <ChannelLogo src={guideMap.get(c.GuideNumber)?.ImageURL} size="sm" />
                      <span className="text-muted">{c.GuideNumber}</span>
                      <span className="truncate text-gray-200">{c.GuideName}</span>
                    </button>
                  ))}
                </div>
              </div>
            )}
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
              <button className="btn-ghost py-1 px-2.5 text-xs" onClick={removeAll} title="Stop every stream on this screen">
                <Square className="w-3.5 h-3.5" /> Stop all
              </button>
            </div>
          )}
          <div className={`grid ${grid} gap-2 sm:gap-3`}>
            {tiles.map((t, i) => (
              <Player
                key={t.key}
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
                compact={compact}
                onSelect={() => focus(t.key)}
                onUnmute={() => setSoundOn(true)}
                onMuteToggle={() => setSoundOn(!soundOn)}
                onClose={() => remove(t.key)}
              />
            ))}
          </div>
          </div>
        )}
      </section>

      {/* Desktop: channel sidebar */}
      <aside className="hidden lg:flex w-80 xl:w-96 flex-shrink-0 flex-col border-l border-surface-4 bg-surface-1">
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
