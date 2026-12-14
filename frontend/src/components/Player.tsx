import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import Hls from 'hls.js'
import { AlertCircle, Loader2, Maximize, Pause, Play, RotateCw, Volume1, Volume2, VolumeX, X, Captions, Settings, GripVertical } from 'lucide-react'
import { api, ApiError, GuideChannel, Quality, SourceInfo } from '../api'
import { CaptionMode, useWatch } from '../store/watch'
import { AudioTrackInfo, captionLabels, langName, preferredTrack } from '../lib/lang'
import { currentProgram, fmtTime, nextProgram, isAppleMobile, progress } from '../lib/time'
import { ChannelLogo } from './ChannelLogo'
import { CaptionOverlay } from './CaptionOverlay'
import { ignoreKey } from '../lib/keys'
import { canHover, toGain, VOLUME_STEP, volumeSupported } from '../lib/volume'
import { startHoldMs, targetLatency, useLiveSync } from '../lib/liveSync'
import { FragSample, StatsOverlay } from './StatsOverlay'
import { withBase } from '../base'
import { useAuth } from '../store/auth'
import { useRetro, useRetroFx, useRetroGl, useTvToys } from '../store/theme'
import { RetroEffect, retroFilter, retroVars, useReducedMotion } from './RetroEffect'
import { RetroGL, cometTileAllowed, glTileAllowed } from './RetroGL'
import { RabbitEars, TvKnobs } from './TvKnobs'
import { useTvTrouble } from './tvTrouble'
import { knobClick } from './tvSound'
import { CaptionTrackInfo, TileMenu } from './TileMenu'

// Safari's AudioTrackList (not in the DOM typings).
type NativeAudioList = EventTarget & { length: number; [i: number]: { label: string; language: string; enabled: boolean } }
type NativeAudioVideo = HTMLVideoElement & { audioTracks?: NativeAudioList }

// Streams this tab owns — stopped with sendBeacon if the tab is closed so
// tuners are freed immediately instead of after the idle timeout.
const liveSessions = new Set<string>()
if (typeof window !== 'undefined') {
  window.addEventListener('pagehide', () => liveSessions.forEach((id) => api.stopStreamBeacon(id)))
}

// Phone lock / tab sleep: a stream that dies while the page is hidden (or just
// came back) is restarted once per hidden episode. After AUTO_RETRY_WINDOW of
// being visible an ended stream stays an error, so an admin Stop stays meaningful.
const AUTO_RETRY_WINDOW = 15_000
let hiddenEpisode = 0
let visibleSince = -Infinity
const onVisibleListeners = new Set<() => void>()
const restartListeners = new Set<() => void>()
if (typeof document !== 'undefined') {
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      hiddenEpisode += 1
      visibleSince = -Infinity
    } else {
      visibleSince = Date.now()
      onVisibleListeners.forEach((f) => f())
    }
  })
  // Back-forward cache restore: the beacon stopped our sessions, restart every tile.
  window.addEventListener('pageshow', (e) => {
    if (e.persisted) restartListeners.forEach((f) => f())
  })
}

type Status = 'starting' | 'playing' | 'error'

/** More than this many seconds behind the live edge shows "Go live". */
const BEHIND_THRESHOLD = 8

interface Props {
  channel: string
  channelName: string
  guide?: GuideChannel
  /** Quality this tile streams at (its own choice, else the device preference). */
  quality?: Quality
  /** The tile's own choice, if any. */
  qualityOverride?: Quality
  defaultQuality?: Quality
  index: number
  count: number
  onQuality: (q: Quality | null) => void
  onMove: (to: number) => void
  tileKey?: string
  /** Visual position (CSS order): tiles stay mounted in a fixed DOM order so moving never restarts a video. */
  order?: number
  /** Extra classes (multi-view fullscreen layouts). */
  className?: string
  /** This tile is being dragged / is the current drop target. */
  dragging?: boolean
  dropTarget?: boolean
  onDragStart?: (e: React.PointerEvent) => void
  captions: CaptionMode
  audible: boolean
  /** This is the selected tile: it answers keyboard shortcuts. */
  selected?: boolean
  soundOn: boolean
  /** This tile's volume 0-100. */
  volume: number
  onVolume: (v: number) => void
  compact: boolean
  onSelect: () => void
  onUnmute: () => void
  onMuteToggle: () => void
  onClose: () => void
  /** Previous (-1) or next (1) channel for this tile: the CHANNEL knob. */
  onStep?: (dir: number) => void
}

// Media Session is page-global: track which tile holds it so a released tile
// never wipes another's, and a remaining audible tile can take over.
// Tuning a tile mounts a new Player, which would drop a fullscreen tile out of fullscreen. The CHANNEL knob sets this
// (it is a user gesture, so the browser still allows it) and the new Player goes fullscreen again.
let reFullscreenUntil = 0
let sessionOwner: object | null = null
const sessionClaimants = new Set<() => void>()

export function Player({ channel, channelName, guide, quality, qualityOverride, index, count, onQuality, onMove, tileKey, order, className, dragging, dropTarget, onDragStart, captions, audible, selected, soundOn, volume, onVolume, compact, onSelect, onUnmute, onMuteToggle, onClose, onStep }: Props) {
  const videoRef = useRef<HTMLVideoElement>(null)
  const retro = useRetro((s) => s.retro)
  const fx = useRetroFx((s) => s.values)
  const glPref = useRetroGl((s) => s.on)
  const [glFailed, setGlFailed] = useState(false)
  const boxRef = useRef<HTMLDivElement>(null)
  const [status, setStatus] = useState<Status>('starting')
  const [error, setError] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)
  const [controls, setControls] = useState(true)
  const [focusIn, setFocusIn] = useState(false)
  const hideTimer = useRef<number | undefined>(undefined)
  const hlsRef = useRef<Hls | null>(null)
  // Set when the *user* pauses, so nothing auto-resumes behind their back.
  const userPaused = useRef(false)
  const [paused, setPaused] = useState(false)
  const [behind, setBehind] = useState(0)
  // Time-shifted by a user pause (even a short one): still not in step with the other viewers.
  const [shifted, setShifted] = useState(false)
  const [source, setSource] = useState<SourceInfo | null>(null)
  const [streamId, setStreamId] = useState<string | undefined>()
  // Codec the server can't decode (ATSC 3.0 AC-4): the picture plays, without sound.
  const [noAudio, setNoAudio] = useState<string | null>(null)
  // Quality actually served when the server's transcoders were full and it joined another one.
  const [servedQuality, setServedQuality] = useState<string | null>(null)
  const [menuOpen, setMenuOpen] = useState(false)
  // Second audio (SAP): the tracks the stream offers and the one playing; only shown with 2 or more.
  const [audioTracks, setAudioTracks] = useState<AudioTrackInfo[]>([])
  const [audioTrack, setAudioTrack] = useState<string | null>(null)
  const gearRef = useRef<HTMLButtonElement>(null)
  const [streamQuality, setStreamQuality] = useState<string | null>(null)
  const [stats, setStats] = useState(false) // per tile, off by default, not persisted
  const frags = useRef<FragSample[]>([])
  const sync = useLiveSync({ videoRef, hlsRef, userPaused, index })
  const [usingHls, setUsingHls] = useState(false)
  const sidRef = useRef<string | null>(null)
  const failRef = useRef<(fallback: string) => void>(() => {})
  const tryAutoRetry = useRef<() => boolean>(() => false)
  const retriedEpisode = useRef(-1)
  const pendingRetry = useRef(false)

  // ── Auto-resume after the page was hidden (see AUTO_RETRY_WINDOW) ─────────
  useEffect(() => {
    const canAutoRetry = () =>
      retriedEpisode.current !== hiddenEpisode && (document.hidden || Date.now() - visibleSince < AUTO_RETRY_WINDOW)
    const onVisible = async () => {
      if (pendingRetry.current) {
        pendingRetry.current = false
        setAttempt((a) => a + 1)
        return
      }
      const sid = sidRef.current
      if (!sid || !canAutoRetry()) return
      try {
        const alive = (await api.streams()).streams.some((x) => x.id === sid && !x.error)
        if (alive || sidRef.current !== sid || !canAutoRetry()) return
      } catch { return }
      retriedEpisode.current = hiddenEpisode
      setAttempt((a) => a + 1)
    }
    const restart = () => setAttempt((a) => a + 1)
    tryAutoRetry.current = () => {
      if (!canAutoRetry()) return false
      retriedEpisode.current = hiddenEpisode
      if (document.hidden) pendingRetry.current = true
      else setAttempt((a) => a + 1)
      return true
    }
    onVisibleListeners.add(onVisible)
    restartListeners.add(restart)
    return () => {
      onVisibleListeners.delete(onVisible)
      restartListeners.delete(restart)
    }
  }, [])

  // A guest's stream can be ended by a family member needing the tuner; the picture would only stall, so ask now.
  const isGuest = useAuth((s) => s.user?.kind === 'guest')
  useEffect(() => {
    if (!isGuest || !streamId) return
    const timer = window.setInterval(async () => {
      try {
        const res = await api.streams()
        if (sidRef.current === streamId && res.ended?.some((x) => x.id === streamId)) failRef.current('Stream stopped')
      } catch { /* ignore */ }
    }, 2000)
    return () => window.clearInterval(timer)
  }, [isGuest, streamId])

  // ── Stream session + playback ─────────────────────────────────────────────
  useEffect(() => {
    const video = videoRef.current
    if (!video) return
    let cancelled = false
    let sid: string | null = null
    let hls: Hls | null = null
    let sourceTimer: number | undefined
    let holdTimer: number | undefined

    setSource(null)
    setStreamId(undefined)
    setAudioTracks([])
    setAudioTrack(null)
    setNoAudio(null)
    setServedQuality(null)
    setStreamQuality(null)
    setUsingHls(false)
    frags.current = []
    setStatus('starting')
    setError(null)
    userPaused.current = false
    setPaused(false)
    setBehind(0)
    pendingRetry.current = false
    sidRef.current = null

    let failed = false
    const fail = async (fallback: string) => {
      if (cancelled || failed) return
      failed = true // once per start: the playlist and audio rendition can both report the same end
      let msg = fallback
      let ended = false
      try {
        const res = await api.streams()
        const s = res.streams.find((x) => x.id === sid)
        if (s?.error) msg = s.error
        // Ended on purpose (e.g. a family member needed a guest's tuner): say why, and don't restart on our own.
        const why = res.ended?.find((x) => x.id === sid)
        if (why) { msg = why.reason; ended = true }
      } catch { /* ignore */ }
      if (cancelled) return
      const retry = !ended && tryAutoRetry.current()
      if (!retry) {
        hls?.stopLoad()
        video.pause() // the buffered seconds must not keep playing (and sounding) behind the error
        setError(msg)
        setStatus('error')
      } else setStatus('starting')
      if (sid) {
        liveSessions.delete(sid)
        api.stopStream(sid).catch(() => {})
        sid = null
        sidRef.current = null
      }
    }

    failRef.current = fail
    const onPlaying = () => !cancelled && setStatus('playing')
    video.addEventListener('playing', onPlaying)

    api
      .startStream(channel, quality)
      .then((s) => {
        if (cancelled) {
          api.stopStream(s.id).catch(() => {})
          return
        }
        sid = s.id
        sidRef.current = s.id
        liveSessions.add(s.id)

        // Learn the source format (480i/1080i/…); poll only until it is known.
        if (s.audio_unsupported) setNoAudio(s.audio_unsupported)
        if (s.requested_quality) setServedQuality(s.quality)
        setStreamQuality(s.quality)
        setStreamId(s.id)
        if (s.source) setSource(s.source)
        else {
          let tries = 0
          sourceTimer = window.setInterval(async () => {
            tries += 1
            try {
              const mine = (await api.streams()).streams.find((x) => x.id === s.id)
              if (cancelled) return
              if (mine?.source) setSource(mine.source)
              if (mine?.audio_unsupported) setNoAudio(mine.audio_unsupported)
              if (mine?.source || !mine || mine.error || tries >= 40) window.clearInterval(sourceTimer)
            } catch { /* keep trying */ }
          }, 1500)
        }

        // iOS/iPadOS: native HLS (AirPlay, battery, fullscreen all just work).
        // Everything else: hls.js on Media Source Extensions.
        if (isAppleMobile() && video.canPlayType('application/vnd.apple.mpegurl')) {
          video.src = withBase(s.playlist)
          video.addEventListener('error', () => fail('Playback error'), { once: true })
        } else if (Hls.isSupported()) {
          // Start near the live edge, but never auto-skip forward: after a
          // pause we resume where the viewer left off (the server keeps ~60 s).
          hls = new Hls({
            // Every viewer plays the same distance behind the server clock (lib/liveSync.ts nudges the speed).
            liveSyncDuration: targetLatency(),
            maxLiveSyncPlaybackRate: 1,
            manifestLoadingTimeOut: 35_000, // server waits up to 30 s (tuner retries)
            manifestLoadingMaxRetry: 2,
            levelLoadingMaxRetry: 4,
            backBufferLength: 10,
            enableCEA708Captions: true, // CEA-608 too; hls.js parses them from the H.264 SEI
            renderTextTracksNatively: true,
            xhrSetup: (xhr) => { xhr.withCredentials = true },
          })
          hls.on(Hls.Events.ERROR, (_e, data) => {
            // The server says this stream is gone (an admin stopped it, it was reaped): stop now instead of
            // retrying the playlist and freezing on the last frame for many seconds.
            const gone = data.response?.code === 404 || data.response?.code === 410
            const playlist = [Hls.ErrorDetails.MANIFEST_LOAD_ERROR, Hls.ErrorDetails.LEVEL_LOAD_ERROR, Hls.ErrorDetails.AUDIO_TRACK_LOAD_ERROR].includes(data.details)
            if (gone && playlist) return fail('Stream stopped')
            if (!data.fatal) return
            if (data.type === Hls.ErrorTypes.MEDIA_ERROR) hls?.recoverMediaError()
            else fail('Stream stopped')
          })
          // Audio renditions (SAP): list them, start on the preferred language, follow switches.
          const syncAudio = () => {
            if (!hls) return
            setAudioTracks(hls.audioTracks.map((t) => ({ id: String(t.id), label: t.name, lang: t.lang ?? '' })))
            setAudioTrack(hls.audioTrack >= 0 ? String(hls.audioTrack) : null)
          }
          let pickedAudio = false
          hls.on(Hls.Events.AUDIO_TRACKS_UPDATED, () => {
            if (hls && !pickedAudio && hls.audioTracks.length > 1) {
              pickedAudio = true
              const want = preferredTrack(hls.audioTracks.map((t) => ({ lang: t.lang ?? '' })), useWatch.getState().audioLang)
              if (want >= 0) hls.audioTrack = hls.audioTracks[want].id
            }
            syncAudio()
          })
          hls.on(Hls.Events.AUDIO_TRACK_SWITCHED, syncAudio)
          hls.on(Hls.Events.FRAG_LOADED, (_e, data) => {
            const now = performance.now()
            const list = frags.current
            list.push({ t: now, bytes: data.frag.stats.total })
            while (list.length && now - list[0].t > 30_000) list.shift()
          })
          // A channel nobody was watching has less video than the shared delay. Stay on "tuning" until its oldest
          // frame is due, so the picture starts in sync instead of jumping back (and repeating) a few seconds later.
          video.autoplay = false // play() below starts it, after the hold
          hls.once(Hls.Events.LEVEL_LOADED, (_e, data) => {
            const wait = startHoldMs(data.details.fragments[0]?.programDateTime ?? null)
            const go = () => { if (!cancelled) video.play().catch(() => { /* autoplay blocked: the play overlay handles it */ }) }
            if (wait > 0) holdTimer = window.setTimeout(go, wait)
            else go()
          })
          setUsingHls(true)
          hls.loadSource(withBase(s.playlist))
          hls.attachMedia(video)
          hlsRef.current = hls
          return
        } else if (video.canPlayType('application/vnd.apple.mpegurl')) {
          video.src = withBase(s.playlist) // desktop Safari without MSE
        } else {
          fail('This browser cannot play live video')
          return
        }
        video.play().catch(() => { /* autoplay blocked — the play overlay handles it */ })
      })
      .catch((e: unknown) => {
        if (cancelled) return
        setError(e instanceof ApiError || e instanceof Error ? e.message : 'Could not start stream')
        setStatus('error')
      })

    return () => {
      cancelled = true
      window.clearInterval(sourceTimer)
      window.clearTimeout(holdTimer)
      video.removeEventListener('playing', onPlaying)
      hls?.destroy()
      hlsRef.current = null
      video.removeAttribute('src')
      video.load()
      if (sid) {
        liveSessions.delete(sid)
        api.stopStream(sid).catch(() => {})
      }
    }
  }, [channel, quality, attempt])

  // Safari/iOS (native HLS): the same list and switch, through video.audioTracks.
  useEffect(() => {
    const v = videoRef.current as NativeAudioVideo | null
    const list = v?.audioTracks
    if (!v || !list || usingHls) return
    let picked = false
    const scan = () => {
      if (list.length < 2) { setAudioTracks([]); return }
      const tracks = Array.from({ length: list.length }, (_, i) => ({ id: String(i), label: list[i].label || langName(list[i].language) || `Audio ${i + 1}`, lang: list[i].language }))
      if (!picked) {
        picked = true
        const want = preferredTrack(tracks, useWatch.getState().audioLang)
        if (want >= 0) for (let i = 0; i < list.length; i++) list[i].enabled = i === want
      }
      setAudioTracks((old) => (JSON.stringify(old) === JSON.stringify(tracks) ? old : tracks))
      const on = Array.from({ length: list.length }, (_, i) => i).find((i) => list[i].enabled)
      setAudioTrack(on === undefined ? null : String(on))
    }
    scan()
    list.addEventListener('addtrack', scan)
    list.addEventListener('removetrack', scan)
    list.addEventListener('change', scan)
    return () => {
      list.removeEventListener('addtrack', scan)
      list.removeEventListener('removetrack', scan)
      list.removeEventListener('change', scan)
    }
  }, [attempt, channel, usingHls])

  const pickAudio = (id: string) => {
    const hls = hlsRef.current
    if (hls) {
      hls.audioTrack = Number(id) // instant: only the audio rendition changes, the video keeps playing
      return
    }
    const list = (videoRef.current as NativeAudioVideo | null)?.audioTracks
    if (list) for (let i = 0; i < list.length; i++) list[i].enabled = String(i) === id
  }

  // ── Closed captions ───────────────────────────────────────────────────────
  // null = follow the Settings preference; true/false = this tile's CC button.
  const [ccOverride, setCcOverride] = useState<boolean | null>(null)
  const [ccHint, setCcHint] = useState(false)
  const [ccTracks, setCcTracks] = useState<CaptionTrackInfo[]>([])
  const [ccTrack, setCcTrack] = useState<string | null>(null)
  const isMuted = !(audible && soundOn)
  const volumeOk = useRef(volumeSupported()).current
  const hover = useRef(canHover()).current
  const ccOn = ccOverride ?? (captions === 'on' || (captions === 'muted' && isMuted))

  // Caption tracks stay "hidden": cues still arrive (CaptionOverlay draws them
  // big and bottom-centred), but the browser doesn't draw its own small,
  // broadcaster-positioned version. Exception: iPhone's native fullscreen
  // player, where the system captions are the only thing visible.
  const [nativeFullscreen, setNativeFullscreen] = useState(false)
  useEffect(() => {
    const v = videoRef.current
    if (!v) return
    const apply = () => {
      for (const t of Array.from(v.textTracks)) {
        if (t.kind === 'captions' || t.kind === 'subtitles') t.mode = ccOn && nativeFullscreen ? 'showing' : 'hidden'
      }
    }
    apply()
    v.textTracks.addEventListener('addtrack', apply)
    return () => v.textTracks.removeEventListener('addtrack', apply)
  }, [ccOn, nativeFullscreen, attempt, channel])

  // The caption tracks the stream offers (CC1, CC3…), for the gear menu.
  useEffect(() => {
    const v = videoRef.current
    if (!v) return
    const scan = () => {
      const caps = Array.from(v.textTracks).filter((t) => t.kind === 'captions' || t.kind === 'subtitles')
      const names = captionLabels(caps)
      const list = caps.map((t, i) => ({ id: t.id || t.label || String(i), label: names[i] }))
      setCcTracks((old) => (JSON.stringify(old) === JSON.stringify(list) ? old : list))
    }
    scan()
    v.textTracks.addEventListener('addtrack', scan)
    v.textTracks.addEventListener('removetrack', scan)
    return () => {
      v.textTracks.removeEventListener('addtrack', scan)
      v.textTracks.removeEventListener('removetrack', scan)
    }
  }, [attempt, channel])

  useEffect(() => {
    const v = videoRef.current
    if (!v) return
    const begin = () => setNativeFullscreen(true)
    const end = () => setNativeFullscreen(false)
    v.addEventListener('webkitbeginfullscreen', begin)
    v.addEventListener('webkitendfullscreen', end)
    return () => {
      v.removeEventListener('webkitbeginfullscreen', begin)
      v.removeEventListener('webkitendfullscreen', end)
    }
  }, [])

  // Turned on by the viewer (this tile's CC button) but nothing arrives within
  // 10 s → tell them. Tiles captioned automatically ("Only on muted tiles") stay quiet.
  useEffect(() => {
    const v = videoRef.current
    if (!v || !ccOn || ccOverride !== true || status !== 'playing') return
    let hide: number | undefined
    const timer = window.setTimeout(() => {
      const any = Array.from(v.textTracks).some((t) => t.cues && t.cues.length > 0)
      if (!any) {
        setCcHint(true)
        hide = window.setTimeout(() => setCcHint(false), 4000)
      }
    }, 10_000)
    return () => {
      window.clearTimeout(timer)
      window.clearTimeout(hide)
      setCcHint(false)
    }
  }, [ccOn, ccOverride, status, channel, attempt])

  // Mute in a layout effect so it runs inside the tap that caused it —
  // iOS pauses videos that are unmuted outside a user gesture.
  useLayoutEffect(() => {
    const v = videoRef.current
    if (!v) return
    v.muted = !(audible && soundOn)
    if (volumeOk) v.volume = toGain(volume)
    if (!v.muted && v.paused && !userPaused.current) v.play().catch(() => {})
  }, [audible, soundOn, volume, volumeOk])

  // ── Volume ────────────────────────────────────────────────────────────────
  // The slider (desktop) and the gear menu (touch) change this tile's volume. Raising it
  // from muted also unmutes, inside the same event, so iOS-style gesture rules hold.
  const lastLoud = useRef(volume > 0 ? volume : 100)
  if (volume > 0) lastLoud.current = volume
  const [volPill, setVolPill] = useState<number | null>(null)
  const pillTimer = useRef(0)
  const [volOpen, setVolOpen] = useState(false) // slider stays open while dragging
  const volDrag = useRef(false)
  function setVol(raw: number, feedback = false) {
    const v = Math.max(0, Math.min(100, Math.round(raw)))
    if (v > 0 && !(audible && soundOn)) {
      onSelect()
      if (!soundOn) onUnmute()
    }
    const el = videoRef.current
    if (el && volumeOk) el.volume = toGain(v)
    onVolume(v)
    if (feedback) {
      setVolPill(v)
      window.clearTimeout(pillTimer.current)
      pillTimer.current = window.setTimeout(() => setVolPill(null), 1000)
    }
  }
  useEffect(() => () => window.clearTimeout(pillTimer.current), [])
  const setVolRef = useRef(setVol)
  setVolRef.current = setVol
  const volBox = useRef<HTMLDivElement>(null)
  const hoverSlider = volumeOk && hover && !noAudio
  useEffect(() => {
    const el = volBox.current
    if (!el) return
    const h = (e: WheelEvent) => {
      if (!e.deltaY) return
      e.preventDefault()
      e.stopPropagation()
      setVolRef.current(volRef.current + (e.deltaY < 0 ? VOLUME_STEP : -VOLUME_STEP), true)
    }
    el.addEventListener('wheel', h, { passive: false })
    return () => el.removeEventListener('wheel', h)
  }, [hoverSlider, status])
  const volRef = useRef(volume)
  volRef.current = volume

  // ── Pause / live tracking ─────────────────────────────────────────────────
  function liveEdge(v: HTMLVideoElement): number | null {
    const sync = hlsRef.current?.liveSyncPosition
    if (sync != null) return sync
    if (v.seekable.length) return v.seekable.end(v.seekable.length - 1) - 4 // native HLS
    return null
  }

  useEffect(() => {
    const v = videoRef.current
    if (!v) return
    const onPause = () => setPaused(true)
    const onPlay = () => { setPaused(false); setShifted(sync.read().idle === 'shifted') }
    v.addEventListener('pause', onPause)
    v.addEventListener('play', onPlay)
    const id = window.setInterval(() => {
      const edge = liveEdge(v)
      setBehind(edge == null ? 0 : Math.max(0, edge - v.currentTime))
      setShifted(sync.read().idle === 'shifted')
    }, 1000)
    return () => {
      v.removeEventListener('pause', onPause)
      v.removeEventListener('play', onPlay)
      window.clearInterval(id)
    }
  }, [])

  // Moving a tile re-inserts its <video> in the page, which pauses it: carry on unless the viewer paused.
  const lastIndex = useRef(index)
  useEffect(() => {
    if (lastIndex.current === index) return
    lastIndex.current = index
    const v = videoRef.current
    const id = window.setTimeout(() => { if (v && v.paused && !userPaused.current) v.play().catch(() => {}) }, 50)
    return () => window.clearTimeout(id)
  }, [index])

  // After the gear menu closes, focus returns to the gear (also after a mouse click, where the browser gave it nowhere).
  const wasOpen = useRef(false)
  useEffect(() => {
    if (menuOpen) wasOpen.current = true
    else if (wasOpen.current) {
      wasOpen.current = false
      const a = document.activeElement
      if (!a || a === document.body) gearRef.current?.focus()
    }
  }, [menuOpen])

  // While paused, ping the server so the idle reaper keeps the session. Skipped
  // when the page is hidden, so a locked phone is still reaped.
  useEffect(() => {
    if (!paused) return
    const ping = () => {
      const sid = sidRef.current
      if (!sid || document.hidden) return
      api.keepalive(sid).catch((e: unknown) => {
        if (e instanceof ApiError && (e.status === 404 || e.status === 410) && sidRef.current === sid) failRef.current('Stream stopped')
      })
    }
    ping()
    const id = window.setInterval(ping, 10_000)
    return () => window.clearInterval(id)
  }, [paused])

  function togglePause() {
    const v = videoRef.current
    if (!v) return
    if (v.paused) {
      userPaused.current = false
      v.play().catch(() => {})
    } else {
      userPaused.current = true
      v.pause()
    }
  }

  function goLive() {
    const v = videoRef.current
    if (!v) return
    userPaused.current = false
    if (!sync.rejoin()) {
      const edge = liveEdge(v)
      if (edge != null) v.currentTime = edge
    }
    setShifted(false)
    v.play().catch(() => {})
  }

  // Lock screen / media keys: only the audible, playing tile owns the media session.
  const sessionTitle = currentProgram(guide)?.Title || channelName || channel
  const sessionArtist = `${channel} ${channelName}`.trim()
  const sessionArt = guide?.ImageURL
  const ownsSession = audible && status === 'playing'
  useEffect(() => {
    const ms = typeof navigator !== 'undefined' ? navigator.mediaSession : undefined
    if (!ownsSession || !ms || typeof MediaMetadata === 'undefined') return
    const token = {}
    const apply = () => {
      try {
        ms.metadata = new MediaMetadata({
          title: sessionTitle,
          artist: sessionArtist,
          artwork: sessionArt ? [{ src: sessionArt }] : [],
        })
        ms.setActionHandler('play', () => {
          userPaused.current = false
          videoRef.current?.play().catch(() => {})
        })
        ms.setActionHandler('pause', () => {
          userPaused.current = true
          videoRef.current?.pause()
        })
        sessionOwner = token
      } catch {
        /* unsupported action or metadata: ignore */
      }
    }
    sessionClaimants.add(apply)
    apply()
    return () => {
      sessionClaimants.delete(apply)
      if (sessionOwner !== token) return
      sessionOwner = null
      try {
        ms.metadata = null
        ms.setActionHandler('play', null)
        ms.setActionHandler('pause', null)
      } catch {
        /* ignore */
      }
      // Another audible tile (e.g. Hear all) takes the session over.
      const next = Array.from(sessionClaimants).pop()
      next?.()
    }
  }, [ownsSession, sessionTitle, sessionArtist, sessionArt])

  // Auto-hide controls 3 s after the last interaction.
  function poke() {
    setControls(true)
    window.clearTimeout(hideTimer.current)
    hideTimer.current = window.setTimeout(() => setControls(false), 3000)
  }
  useEffect(() => {
    if (status === 'playing') poke()
    return () => window.clearTimeout(hideTimer.current)
  }, [status])

  function fullscreen() {
    const box = boxRef.current as (HTMLDivElement & { webkitRequestFullscreen?: () => void }) | null
    const video = videoRef.current as (HTMLVideoElement & { webkitEnterFullscreen?: () => void }) | null
    if (document.fullscreenElement) {
      document.exitFullscreen().catch(() => {})
    } else if (box?.requestFullscreen) {
      box.requestFullscreen().catch(() => video?.webkitEnterFullscreen?.())
    } else if (box?.webkitRequestFullscreen) {
      box.webkitRequestFullscreen()
    } else {
      video?.webkitEnterFullscreen?.() // iPhone
    }
  }

  // Keyboard shortcuts for the selected tile (Watch handles 1-4, channel up/down and /).
  const keyRef = useRef<(e: KeyboardEvent) => void>(() => {})
  keyRef.current = (e) => {
    if (ignoreKey(e)) return
    const k = e.key
    if (k === ' ' || k === 'k' || k === 'K') {
      if (status === 'playing') togglePause()
    } else if (k === 'm' || k === 'M') {
      if (!audible) {
        onSelect()
        if (!soundOn) onUnmute()
      } else onMuteToggle()
    } else if ((k === 'f' || k === 'F') && !e.shiftKey) fullscreen()
    else if (k === 'c' || k === 'C') setCcOverride(!ccOn)
    else if (k === 'i' || k === 'I') setStats((v) => !v)
    else if (volumeOk && !noAudio && (k === 'ArrowUp' || k === 'ArrowDown' || k === '+' || k === '=' || k === '-' || k === '_')) {
      const up = k === 'ArrowUp' || k === '+' || k === '='
      if (muted && !up) return
      setVol((muted ? 0 : volume) + (up ? VOLUME_STEP : -VOLUME_STEP), true)
    } else return
    e.preventDefault()
    poke()
  }
  useEffect(() => {
    if (!selected) return
    const h = (e: KeyboardEvent) => keyRef.current(e)
    window.addEventListener('keydown', h)
    return () => window.removeEventListener('keydown', h)
  }, [selected])

  // ── Retro TV knobs (fullscreen) and TV trouble ────────────────────────────
  const knobsOn = useTvToys((s) => s.knobs)
  const trouble = useTvToys((s) => s.trouble)
  const soundsOn = useTvToys((s) => s.sounds)
  const reduced = useReducedMotion()
  const [notice, setNotice] = useState<{ id: number; text: string; force?: boolean } | null>(null)
  const noticeId = useRef(0)
  const flash = useCallback((text: string, force?: boolean) => setNotice({ id: ++noticeId.current, text, force }), [])
  const [fsTick, setFsTick] = useState(0)
  useEffect(() => {
    const h = () => setFsTick((n) => n + 1)
    document.addEventListener('fullscreenchange', h)
    document.addEventListener('webkitfullscreenchange', h)
    return () => {
      document.removeEventListener('fullscreenchange', h)
      document.removeEventListener('webkitfullscreenchange', h)
    }
  }, [])
  const tvSound = soundsOn && audible && soundOn
  const tv = useTvTrouble({ boxRef, retro, level: trouble, reduced, playing: status === 'playing', index, flash, wake: poke, sound: tvSound })
  const [chip, setChip] = useState(false)
  const [knobsH, setKnobsH] = useState(0)
  useEffect(() => {
    if (Date.now() > reFullscreenUntil) return
    reFullscreenUntil = 0
    const box = boxRef.current as (HTMLDivElement & { webkitRequestFullscreen?: () => void }) | null
    // Let the old tile's fullscreen finish ending first, or the browser drops this request.
    const t = window.setTimeout(() => {
      if (box?.requestFullscreen) box.requestFullscreen().catch(() => {})
      else box?.webkitRequestFullscreen?.()
    }, 120)
    return () => window.clearTimeout(t)
  }, [])
  const fixKnob = ({ roll: 'v', tear: 'h', snow: 'a' } as const)[tv.fault?.kind as 'roll' | 'tear' | 'snow']
  const fixName = ({ v: 'V-Hold', h: 'H-Hold', a: 'Antenna' } as const)[fixKnob as 'v' | 'h' | 'a']
  // Fullscreen is this tile, or the multi-view grid / theater overlay around it (the knobs then sit on the selected tile).
  const fsEl = (document as Document & { webkitFullscreenElement?: Element | null }).fullscreenElement ?? (document as Document & { webkitFullscreenElement?: Element | null }).webkitFullscreenElement
  void fsTick
  const ownFs = !!fsEl && fsEl === boxRef.current
  const inFs = ownFs || (!!fsEl && !!boxRef.current && fsEl.contains(boxRef.current)) || !!boxRef.current?.closest('[data-multiview=theater]')
  const useGl = retro && glPref && !glFailed && glTileAllowed(index)
  const showKnobs = retro && knobsOn && inFs && (ownFs || !!selected || count === 1)
  const knobTick = () => { if (tvSound) knobClick() }

  const prog = currentProgram(guide)
  const next = compact ? undefined : nextProgram(guide)
  const muted = isMuted
  const show = controls || focusIn || menuOpen || status !== 'playing' || paused
  const tileState = status === 'starting' ? 'tuning' : status === 'error' ? 'error' : paused ? 'paused' : 'playing'
  const isBehind = paused || shifted || behind > BEHIND_THRESHOLD

  return (
    <div
      ref={boxRef}
      tabIndex={0}
      role="group"
      aria-label={`${channel} ${channelName}, ${tileState}`}
      data-tile-key={tileKey}
      data-drop-target={dropTarget ? 'true' : undefined}
      style={order === undefined ? undefined : { order }}
      className={`relative bg-black overflow-hidden rounded-lg ring-2 transition-shadow focus-visible:outline-none focus-visible:ring-accent ${
        className ?? 'aspect-video'
      } ${dropTarget ? 'ring-accent ring-offset-2 ring-offset-surface-1' : audible && compact ? 'ring-accent' : 'ring-transparent'} ${
        dragging ? 'opacity-60' : ''
      }`}
      onFocus={(e) => setFocusIn((e.target as HTMLElement).matches(":focus-visible"))}
      onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setFocusIn(false) }}
      onKeyDown={(e) => { if (e.key === 'Enter' && e.target === e.currentTarget) { e.preventDefault(); onSelect(); poke() } }}
      onPointerMove={poke}
      onClick={() => { onSelect(); poke() }}
      onDoubleClick={fullscreen}
    >
      {/* Same element tree in both modes, so switching Retro TV on or off never remounts the <video>. */}
      <div
        className={retro ? `retro-screen${fx.screen43 ? '' : ' retro-wide'}` : 'absolute inset-0'}
        data-testid={retro ? 'retro-screen' : undefined}
        style={retro ? retroVars(fx) : undefined}
      >
        <div className="retro-picture" data-testid="retro-picture">
          <video
            ref={videoRef}
            className={`absolute inset-0 w-full h-full ${retro && fx.screen43 ? 'object-cover' : 'object-contain'}`}
            style={retro ? { filter: useGl ? 'none' : retroFilter(fx, compact) } : undefined}
            playsInline
            autoPlay
            muted
          />
          {useGl && (
            <RetroGL
              source={videoRef}
              fx={fx}
              cover={fx.screen43}
              comet={!reduced && cometTileAllowed(index, count)}
              onFail={() => { setGlFailed(true); useRetroGl.getState().setFailed() }}
            />
          )}
        </div>
        {retro && <RetroEffect channel={channel} fx={fx} compact={compact} muted={muted} volume={volume} notice={notice} snowFault={tv.fault?.kind === 'snow'} />}
      </div>
      <CaptionOverlay videoRef={videoRef} boxRef={boxRef} enabled={ccOn && status === 'playing'} lifted={show} track={ccTrack} />

      {status === 'starting' && (
        <div role="status" className="absolute inset-0 flex flex-col items-center justify-center gap-2 text-white/80 text-sm">
          <Loader2 className="w-7 h-7 animate-spin" />
          Tuning {channelName || channel}…
        </div>
      )}

      {status === 'error' && (
        <div role="alert" className="absolute inset-0 flex flex-col items-center justify-center gap-3 p-4 text-center bg-black/80">
          <AlertCircle className="w-7 h-7 text-danger" />
          <div className="text-sm text-white/90 max-w-xs">{error}</div>
          <button className="btn-ghost text-white border-white/30 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent" onClick={(e) => { e.stopPropagation(); setAttempt((a) => a + 1) }}>
            <RotateCw className="w-4 h-4" /> Try again
          </button>
        </div>
      )}

      {/* The top bar fades away; a silent channel keeps a small reminder while it is hidden. */}
      {noAudio && !show && (
        <span
          data-testid="no-audio-badge"
          className="absolute left-2 top-2 pointer-events-none inline-flex items-center gap-1 rounded border border-warning/60 bg-black/60 px-1.5 py-px text-[10px] font-semibold leading-tight text-warning"
        >
          <VolumeX className="w-3 h-3" aria-hidden />
          No audio ({noAudio})
        </span>
      )}

      {/* Top bar: channel + now playing */}
      <div
        className={`absolute inset-x-0 top-0 p-2 pr-14 sm:p-3 sm:pr-14 bg-gradient-to-b from-black/80 to-transparent text-white transition-opacity duration-300 pointer-events-none ${
          show ? 'opacity-100' : 'opacity-0'
        }`}
      >
        <div className="flex items-center gap-2 min-w-0">
          {count > 1 && onDragStart && (
            <button
              type="button"
              data-testid="tile-drag-handle"
              aria-label={`Drag to rearrange ${channel} ${channelName}`.trim()}
              title="Drag onto another tile to swap"
              onPointerDown={onDragStart}
              onClick={(e) => e.stopPropagation()}
              onDoubleClick={(e) => e.stopPropagation()}
              className="hidden sm:inline-flex shrink-0 -ml-1 p-0.5 rounded cursor-grab active:cursor-grabbing text-white/70 hover:text-white pointer-events-auto touch-none"
            >
              <GripVertical className="w-4 h-4" aria-hidden />
            </button>
          )}
          <ChannelLogo src={guide?.ImageURL} size="sm" />
          <span className="font-mono text-xs text-white/70">{channel}</span>
          <span className="text-sm font-semibold truncate">{channelName}</span>
          {noAudio && (
            <span
              data-testid="no-audio-badge"
              title="This channel's sound (AC-4) can't be played here. The picture plays without sound."
              className="shrink-0 inline-flex items-center gap-1 rounded border border-warning/60 bg-black/40 px-1.5 py-px text-[10px] font-semibold leading-tight text-warning"
            >
              <VolumeX className="w-3 h-3" aria-hidden />
              No audio ({noAudio})
            </span>
          )}
          {servedQuality && (
            <span
              data-testid="quality-badge"
              title="The server is busy, so you joined an encoder already running for this channel at this quality."
              className="shrink-0 rounded border border-white/30 bg-black/40 px-1.5 py-px text-[10px] font-semibold leading-tight text-white/90"
            >
              {servedQuality} quality
            </span>
          )}
          {source && (
            <span
              data-testid="source-badge"
              title={`${source.codec_label} ${source.width}x${source.height}${source.fps ? ` @ ${Math.round(source.fps)} fps` : ''}`}
              className="shrink-0 inline-flex items-center gap-1 rounded border border-white/30 bg-black/40 px-1.5 py-px text-[10px] font-semibold leading-tight text-white/90"
            >
              <span>{source.label}</span>
              <span className="font-normal text-white/70">{source.codec_label}</span>
            </span>
          )}
        </div>
        {prog && (
          <div className="mt-1 max-w-md">
            <div className="text-xs text-white/90 truncate">{prog.Title}{prog.EpisodeTitle ? ` · ${prog.EpisodeTitle}` : ''}</div>
            <div className="flex items-center gap-2 mt-1">
              <div className="h-0.5 flex-1 bg-white/25 rounded-full overflow-hidden">
                <div className="h-full bg-accent" style={{ width: `${progress(prog)}%` }} />
              </div>
              <span className="text-[10px] text-white/70 tabular-nums">{fmtTime(prog.StartTime)}–{fmtTime(prog.EndTime)}</span>
            </div>
            {!compact && prog.Synopsis && (
              <p data-testid="synopsis" className="mt-1 text-xs text-white/80 line-clamp-2">{prog.Synopsis}</p>
            )}
            {next && (
              <div data-testid="next-program" className="mt-0.5 text-xs text-white/70 truncate">
                Next: {next.Title} · {fmtTime(next.StartTime)}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Stop: top-right, with the other controls (always shown on touch screens) */}
      <button
        title={`Stop ${channelName || channel}`}
        aria-label={`Stop ${channelName || channel}`}
        data-testid="stop-tile"
        className={`absolute right-2 top-2 z-10 w-10 h-10 inline-flex items-center justify-center rounded-full bg-black/50 text-white hover:bg-black/70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent transition-opacity duration-300 ${
          show ? 'opacity-100' : 'opacity-0 pointer-events-none [@media(pointer:coarse)]:opacity-100 [@media(pointer:coarse)]:pointer-events-auto'
        }`}
        onClick={(e) => { e.stopPropagation(); onClose() }}
      >
        <X className="w-5 h-5" />
      </button>

      {/* Big unmute prompt — autoplay rules start everything muted */}
      {/* Paused: big play button */}
      {status === 'playing' && paused && (
        <button
          className="absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 w-16 h-16 flex items-center justify-center rounded-full bg-black/70 text-white backdrop-blur hover:bg-black/80 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
          onClick={(e) => { e.stopPropagation(); onSelect(); togglePause() }}
          aria-label="Resume"
        >
          <Play className="w-8 h-8 ml-1" />
        </button>
      )}

      {status === 'playing' && !paused && audible && !soundOn && !noAudio && (
        <button
          className="absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 flex items-center gap-2 px-4 py-2.5 rounded-full bg-black/70 text-white text-sm font-medium backdrop-blur hover:bg-black/80 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
          onClick={(e) => { e.stopPropagation(); onSelect(); onUnmute() }}
        >
          <VolumeX className="w-5 h-5" /> Tap to unmute
        </button>
      )}

      {stats && status === 'playing' && (
        <StatsOverlay channel={channel} streamId={streamId} videoRef={videoRef} frags={frags} hasHls={usingHls} source={source} quality={quality} behind={behind} sync={sync.read} />
      )}

      {volPill !== null && !(retro && fx.osd) && (
        <div className="absolute left-1/2 top-3 -translate-x-1/2 px-3 py-1.5 rounded-full bg-black/80 text-white text-xs font-medium pointer-events-none" role="status" data-testid="volume-pill">
          Volume {volPill}%
        </div>
      )}

      {ccHint && (
        <div className="absolute left-1/2 bottom-14 -translate-x-1/2 px-3 py-1.5 rounded-full bg-black/80 text-white text-xs pointer-events-none" role="status">
          No captions on this channel
        </div>
      )}

      {menuOpen && (
        <TileMenu
          label={`${channel} ${channelName}`.trim()}
          anchorRef={gearRef}
          container={boxRef.current}
          onClose={() => setMenuOpen(false)}
          quality={qualityOverride}
          actualQuality={streamQuality}
          onQuality={(q) => onQuality(q ?? null)}
          ccOn={ccOn}
          onCc={(on) => setCcOverride(on)}
          ccTracks={ccTracks}
          ccTrack={ccTrack}
          onCcTrack={setCcTrack}
          audioTracks={audioTracks}
          audioTrack={audioTrack}
          onAudioTrack={pickAudio}
          stats={stats}
          onStats={setStats}
          index={index}
          count={count}
          onMove={onMove}
          volume={volumeOk && !hover && !noAudio ? (muted ? 0 : volume) : undefined}
          onVolume={(v) => setVol(v)}
        />
      )}

      {showKnobs && (
        <TvKnobs
          channel={channel}
          volume={volumeOk ? (muted ? 0 : volume) : undefined}
          knobs={tv.knobs}
          trouble={!!tv.fault}
          visible={show}
          onStep={(d) => { if (ownFs) reFullscreenUntil = Date.now() + 4000; onSelect(); onStep?.(d) }}
          onVolume={(v) => setVol(v)}
          onTurn={tv.turn}
          onWhack={tv.whack}
          onClick={poke}
          onTick={knobTick}
          onHeight={setKnobsH}
        />
      )}
      {retro && tv.fault && !showKnobs && (
        <div className="absolute left-2 bottom-14 z-30 flex flex-col-reverse items-start gap-1" onClick={(e) => e.stopPropagation()}>
          <button
            type="button"
            data-testid="fix-tv-chip"
            aria-expanded={chip}
            className="inline-flex items-center gap-1 rounded-full bg-warning/90 px-2.5 py-1 min-h-[28px] text-xs font-semibold text-black focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
            onClick={() => setChip((c) => !c)}
          >
            <RabbitEars className="w-4 h-4" /> Fix TV
          </button>
          {chip && (
            <div data-testid="fix-tv-actions" className="flex flex-wrap gap-1 rounded-lg bg-black/80 p-1.5 text-xs text-white">
              {fixKnob && (
                <>
                  <FixBtn label="Turn knob down" onClick={() => tv.turn(fixKnob, tv.knobs[fixKnob] - 10)}>
                    {`◀ ${fixName}`}
                  </FixBtn>
                  <FixBtn label="Turn knob up" onClick={() => tv.turn(fixKnob, tv.knobs[fixKnob] + 10)}>
                    {`${fixName} ▶`}
                  </FixBtn>
                </>
              )}
              <FixBtn label="Give it a whack" onClick={tv.whack}>Whack</FixBtn>
            </div>
          )}
        </div>
      )}

      {/* Bottom controls */}
      <div
        style={showKnobs && knobsH ? { bottom: knobsH } : undefined}
        className={`absolute inset-x-0 bottom-0 p-2 flex items-center gap-1 bg-gradient-to-t from-black/70 to-transparent transition-opacity duration-300 ${
          show ? 'opacity-100' : 'opacity-0 pointer-events-none'
        }`}
      >
        {status === 'playing' && (
          <>
            <CtrlButton label={paused ? 'Play' : 'Pause'} onClick={togglePause}>
              {paused ? <Play className="w-5 h-5" /> : <Pause className="w-5 h-5" />}
            </CtrlButton>
            {isBehind ? (
              <button
                className="inline-flex items-center gap-1.5 h-7 px-2.5 rounded-full bg-white/15 hover:bg-white/25 text-white text-xs font-semibold focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
                onClick={(e) => { e.stopPropagation(); goLive() }}
                title="Jump to the live picture"
              >
                <span className="w-1.5 h-1.5 rounded-full bg-white/60" />
                Go live{behind > BEHIND_THRESHOLD ? ` · -${Math.round(behind)}s` : ''}
              </button>
            ) : (
              <span className="inline-flex items-center gap-1.5 h-7 px-2 text-white text-xs font-semibold" title="You're watching live">
                <span className="w-1.5 h-1.5 rounded-full bg-red-500" /> LIVE
              </span>
            )}
          </>
        )}
        <div className="flex-1" />
        {compact && audible && soundOn && !noAudio && (
          <span className="hidden sm:inline mr-1 text-[10px] uppercase tracking-wide font-semibold text-accent">Audio</span>
        )}
        <CtrlButton label="Captions" pressed={ccOn} onClick={() => setCcOverride(!ccOn)}>
          <Captions className="w-5 h-5" />
        </CtrlButton>
        {!noAudio && (
          <div
            ref={volBox}
            className="flex items-center"
            onPointerEnter={() => hoverSlider && setVolOpen(true)}
            onPointerLeave={() => !volDrag.current && setVolOpen(false)}
          >
            <CtrlButton
              label={muted || volume === 0 ? 'Unmute' : 'Mute'}
              onClick={() => {
                if (!audible) {
                  // Moving audio to this tile always turns sound on.
                  onSelect()
                  if (!soundOn) onUnmute()
                  if (volume === 0) setVol(lastLoud.current)
                } else if (volume === 0) {
                  setVol(lastLoud.current) // unmute restores the previous volume
                } else {
                  onMuteToggle()
                }
              }}
            >
              {muted || volume === 0 ? <VolumeX className="w-5 h-5" /> : volume < 50 ? <Volume1 className="w-5 h-5" /> : <Volume2 className="w-5 h-5" />}
            </CtrlButton>
            {hoverSlider && (
              <input
                type="range"
                min={0}
                max={100}
                step={1}
                value={muted ? 0 : volume}
                aria-label="Volume"
                aria-valuetext={`${muted ? 0 : volume}%`}
                data-testid="volume-slider"
                className={`h-1 rounded-full cursor-pointer accent-accent transition-[width,opacity,margin] duration-150 ${
                  volOpen ? 'w-20 opacity-100 mx-1.5' : 'w-0 opacity-0 pointer-events-none'
                } focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent`}
                style={{ accentColor: 'var(--color-accent)' }}
                onClick={(e) => e.stopPropagation()}
                onFocus={() => setVolOpen(true)}
                onBlur={() => { volDrag.current = false; setVolOpen(false) }}
                onPointerDown={() => { volDrag.current = true }}
                onPointerUp={() => { volDrag.current = false }}
                onInput={(e) => setVol(Number((e.target as HTMLInputElement).value))}
                onChange={() => {}}
              />
            )}
          </div>
        )}
        <CtrlButton label="Fullscreen" onClick={fullscreen}><Maximize className="w-5 h-5" /></CtrlButton>
        <button
          ref={gearRef}
          title="Settings"
          aria-label="Settings"
          aria-haspopup="menu"
          aria-expanded={menuOpen}
          className={`w-10 h-10 inline-flex items-center justify-center rounded-full text-white hover:bg-white/15 active:bg-white/25 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent ${menuOpen ? 'bg-white/25' : ''}`}
          onClick={(e) => { e.stopPropagation(); setMenuOpen((o) => !o) }}
        >
          <Settings className="w-5 h-5" />
        </button>
      </div>
    </div>
  )
}

function FixBtn({ label, onClick, children }: { label: string; onClick: () => void; children: React.ReactNode }) {
  return (
    <button
      type="button"
      aria-label={label}
      className="min-h-[32px] rounded-md bg-white/15 px-2 hover:bg-white/25 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
      onClick={onClick}
    >
      {children}
    </button>
  )
}

function CtrlButton({ label, onClick, pressed, children }: { label: string; onClick: () => void; pressed?: boolean; children: React.ReactNode }) {
  return (
    <button
      title={label}
      aria-label={label}
      aria-pressed={pressed}
      className={`w-10 h-10 inline-flex items-center justify-center rounded-full text-white hover:bg-white/15 active:bg-white/25 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent ${
        pressed ? 'bg-white/25 ring-1 ring-accent text-accent' : ''
      }`}
      onClick={(e) => { e.stopPropagation(); onClick() }}
    >
      {children}
    </button>
  )
}
