import { KeyboardEvent, ReactNode, RefObject, useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Activity, AudioLines, Captions, Check, ChevronLeft, ChevronRight, Gauge, MoveHorizontal, Volume2, VolumeX } from 'lucide-react'
import { Quality } from '../api'
import { useDialog } from '../lib/dialog'
import { AudioTrackInfo } from '../lib/lang'

export interface CaptionTrackInfo { id: string; label: string }

interface Props {
  label: string
  anchorRef: RefObject<HTMLElement | null>
  container: HTMLElement | null
  onClose: () => void
  /** This tile's own quality; undefined = follows the default. */
  quality: Quality | undefined
  /** Quality the stream is actually running at, when known. */
  actualQuality: string | null
  onQuality: (q: Quality | undefined) => void
  ccOn: boolean
  onCc: (on: boolean) => void
  ccTracks: CaptionTrackInfo[]
  ccTrack: string | null
  onCcTrack: (id: string | null) => void
  /** Second audio (SAP): shown only when the stream has 2+ tracks. */
  audioTracks: AudioTrackInfo[]
  audioTrack: string | null
  onAudioTrack: (id: string) => void
  stats: boolean
  onStats: (on: boolean) => void
  index: number
  count: number
  onMove: (to: number) => void
  /** Volume row with a slider; undefined hides it (hover devices have the slider by the speaker; iPhone can't set volume). */
  volume?: number
  onVolume: (v: number) => void
}

type View = 'main' | 'quality' | 'audio' | 'captions' | 'move'

export const QUALITY_LABEL: Record<Quality, string> = { low: 'Low · 360p', medium: 'Medium · 540p', high: 'High · 720p' }
const QUALITIES: Quality[] = ['low', 'medium', 'high']

/** The gear menu of a tile: a popover above the button, or a bottom sheet on phones. */
export function TileMenu(p: Props) {
  const [view, setView] = useState<View>('main')
  const rootRef = useRef<HTMLDivElement>(null)
  const sheet = useRef(typeof window !== 'undefined' && window.matchMedia('(max-width: 639px)').matches).current
  const pos = useRef(((): { right: number; bottom: number } => {
    const a = p.anchorRef.current?.getBoundingClientRect()
    return a
      ? { right: Math.max(8, window.innerWidth - a.right), bottom: Math.max(8, window.innerHeight - a.top + 8) }
      : { right: 8, bottom: 64 }
  })()).current

  useDialog(rootRef, { onClose: p.onClose, closeOnOutside: true, lockScroll: sheet, trap: sheet, ignore: p.anchorRef })

  // Move focus into the new panel when it changes (the first time, useDialog does it).
  const first = useRef(true)
  useEffect(() => {
    if (first.current) { first.current = false; return }
    const root = rootRef.current
    if (!root) return
    const back = view === 'main' ? root.querySelector<HTMLElement>(`[data-row="${prev.current}"]`) : null
    ;(back ?? root.querySelector<HTMLElement>('[role^="menuitem"]'))?.focus()
  }, [view])
  const prev = useRef<View>('main')
  const go = (v: View) => { prev.current = view; setView(v) }

  function onKeyDown(e: KeyboardEvent) {
    const items = Array.from(rootRef.current?.querySelectorAll<HTMLElement>('[role^="menuitem"]') ?? [])
    const i = items.indexOf(document.activeElement as HTMLElement)
    let next: number | null = null
    if (e.key === 'ArrowDown') next = (i + 1) % items.length
    else if (e.key === 'ArrowUp') next = (i - 1 + items.length) % items.length
    else if (e.key === 'Home') next = 0
    else if (e.key === 'End') next = items.length - 1
    else if (e.key === 'ArrowLeft' && view !== 'main') { go('main'); e.preventDefault(); return }
    if (next === null || items.length === 0) return
    e.preventDefault()
    items[next].focus()
  }

  const effective = p.quality
    ? QUALITY_LABEL[p.quality]
    : p.actualQuality && p.actualQuality in QUALITY_LABEL
      ? `Auto (${QUALITY_LABEL[p.actualQuality as Quality].split(' ')[0]})`
      : 'Auto'
  const ccValue = !p.ccOn ? 'Off' : p.ccTrack ? p.ccTracks.find((t) => t.id === p.ccTrack)?.label ?? 'On' : 'On'

  const title = { main: 'Settings', quality: 'Quality', audio: 'Audio', captions: 'Captions', move: 'Move' }[view]
  const body = (
    <div
      role="menu"
      aria-label={`${title}, ${p.label}`}
      className="py-1 text-sm"
      onKeyDown={onKeyDown}
    >
      {view === 'main' ? (
        <div>
          {p.volume !== undefined && (
            <div className="flex items-center gap-3 px-4 py-2.5" data-row="volume">
              <span className="text-muted">{p.volume === 0 ? <VolumeX className="w-4 h-4" /> : <Volume2 className="w-4 h-4" />}</span>
              <label htmlFor="td-tile-volume" className="flex-1">Volume</label>
              <input
                id="td-tile-volume"
                type="range"
                min={0}
                max={100}
                step={1}
                value={p.volume}
                aria-valuetext={`${p.volume}%`}
                className="w-32 cursor-pointer"
                style={{ accentColor: 'var(--color-accent)' }}
                onInput={(e) => p.onVolume(Number((e.target as HTMLInputElement).value))}
                onChange={() => {}}
              />
              <span className="text-muted text-xs w-9 text-right">{p.volume}%</span>
            </div>
          )}
          <Row id="quality" icon={<Gauge className="w-4 h-4" />} label="Quality" value={effective} onClick={() => go('quality')} />
          {p.audioTracks.length > 1 && (
            <Row id="audio" icon={<AudioLines className="w-4 h-4" />} label="Audio" value={p.audioTracks.find((t) => t.id === p.audioTrack)?.label ?? ''} onClick={() => go('audio')} />
          )}
          <Row id="captions" icon={<Captions className="w-4 h-4" />} label="Captions" value={ccValue} onClick={() => go('captions')} />
          <Row
            id="stats"
            role="menuitemcheckbox"
            checked={p.stats}
            icon={<Activity className="w-4 h-4" />}
            label="Stats for nerds"
            value={p.stats ? 'On' : 'Off'}
            onClick={() => p.onStats(!p.stats)}
          />
          {p.count > 1 && <Row id="move" icon={<MoveHorizontal className="w-4 h-4" />} label="Move" value={`Position ${p.index + 1}`} onClick={() => go('move')} />}
        </div>
      ) : (
        <div key={view} className="td-slide-in">
          <Back title={title} onClick={() => go('main')} />
          {view === 'quality' && (
            <>
              <Choice label="Auto" hint="Follows Settings → Playback" checked={!p.quality} onClick={() => { p.onQuality(undefined); p.onClose() }} />
              {QUALITIES.map((q) => (
                <Choice key={q} label={QUALITY_LABEL[q]} checked={p.quality === q} onClick={() => { p.onQuality(q); p.onClose() }} />
              ))}
              <div className="px-4 py-1.5 text-xs text-muted">Changing quality restarts this tile's stream only.</div>
            </>
          )}
          {view === 'audio' && p.audioTracks.map((t) => (
            <Choice key={t.id} label={t.label} checked={p.audioTrack === t.id} onClick={() => p.onAudioTrack(t.id)} />
          ))}
          {view === 'captions' && (
            <>
              <Choice label="Off" checked={!p.ccOn} onClick={() => p.onCc(false)} />
              <Choice label={p.ccTracks.length > 1 ? 'On (all tracks)' : 'On'} checked={p.ccOn && !p.ccTrack} onClick={() => { p.onCcTrack(null); p.onCc(true) }} />
              {p.ccTracks.length > 1 &&
                p.ccTracks.map((t) => (
                  <Choice key={t.id} label={t.label} checked={p.ccOn && p.ccTrack === t.id} onClick={() => { p.onCcTrack(t.id); p.onCc(true) }} />
                ))}
            </>
          )}
          {view === 'move' && (
            <>
              <Item label="Move left" disabled={p.index === 0} onClick={() => { p.onMove(p.index - 1); p.onClose() }} />
              <Item label="Move right" disabled={p.index === p.count - 1} onClick={() => { p.onMove(p.index + 1); p.onClose() }} />
              <div className="border-t border-surface-4 my-1" role="separator" />
              {Array.from({ length: p.count }, (_, n) => (
                <Choice key={n} label={`Position ${n + 1}`} checked={n === p.index} onClick={() => { p.onMove(n); p.onClose() }} />
              ))}
            </>
          )}
        </div>
      )}
    </div>
  )

  const stop = { onClick: (e: { stopPropagation: () => void }) => e.stopPropagation(), onDoubleClick: (e: { stopPropagation: () => void }) => e.stopPropagation(), onPointerMove: (e: { stopPropagation: () => void }) => e.stopPropagation() }
  const host = p.container ?? document.body

  if (sheet) {
    return createPortal(
      <div className="fixed inset-0 z-[70] flex flex-col justify-end bg-black/50" onClick={(e) => { e.stopPropagation(); p.onClose() }} onDoubleClick={(e) => e.stopPropagation()}>
        <div
          ref={rootRef}
          role="dialog"
          aria-modal="true"
          aria-label={`Settings for ${p.label}`}
          className="td-sheet-up bg-surface-2 text-gray-100 rounded-t-2xl max-h-[70dvh] overflow-y-auto pb-safe shadow-2xl border-t border-surface-4"
          onClick={(e) => e.stopPropagation()}
        >
          {body}
        </div>
      </div>,
      host,
    )
  }
  return createPortal(
    <div
      ref={rootRef}
      {...stop}
      style={{ right: pos.right, bottom: pos.bottom }}
      className="fixed z-[70] w-64 max-w-[calc(100vw-1rem)] max-h-[70dvh] overflow-y-auto rounded-xl border border-surface-4 bg-surface-2 text-gray-100 shadow-2xl"
    >
      {body}
    </div>,
    host,
  )
}

const itemCls =
  'w-full flex items-center gap-3 px-4 py-2.5 text-left hover:bg-surface-3 focus-visible:outline-none focus-visible:bg-surface-3 focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent disabled:opacity-40 disabled:hover:bg-transparent'

function Row({ id, icon, label, value, onClick, role = 'menuitem', checked }: {
  id: string; icon: ReactNode; label: string; value: string; onClick: () => void; role?: 'menuitem' | 'menuitemcheckbox'; checked?: boolean
}) {
  return (
    <button type="button" role={role} aria-checked={role === 'menuitemcheckbox' ? !!checked : undefined} aria-haspopup={role === 'menuitem' ? 'menu' : undefined} data-row={id} className={itemCls} onClick={onClick}>
      <span className="text-muted">{icon}</span>
      <span className="flex-1">{label}</span>
      <span className="text-muted text-xs">{value}</span>
      {role === 'menuitem' && <ChevronRight className="w-4 h-4 text-muted" aria-hidden />}
    </button>
  )
}

function Back({ title, onClick }: { title: string; onClick: () => void }) {
  return (
    <button type="button" role="menuitem" className={`${itemCls} font-semibold border-b border-surface-4`} onClick={onClick} aria-label={`Back to settings, ${title}`}>
      <ChevronLeft className="w-4 h-4" aria-hidden />
      <span>{title}</span>
    </button>
  )
}

function Choice({ label, hint, checked, onClick }: { label: string; hint?: string; checked: boolean; onClick: () => void }) {
  return (
    <button type="button" role="menuitemradio" aria-checked={checked} className={itemCls} onClick={onClick}>
      <span className="w-4 h-4 flex-shrink-0">{checked && <Check className="w-4 h-4 text-accent" aria-hidden />}</span>
      <span className="flex-1">
        {label}
        {hint && <span className="block text-xs text-muted">{hint}</span>}
      </span>
    </button>
  )
}

function Item({ label, disabled, onClick }: { label: string; disabled?: boolean; onClick: () => void }) {
  return (
    <button type="button" role="menuitem" disabled={disabled} className={itemCls} onClick={onClick}>
      <span className="w-4 h-4 flex-shrink-0" />
      <span className="flex-1">{label}</span>
    </button>
  )
}
