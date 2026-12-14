import { useEffect, useRef, useState } from 'react'
import { HandFist } from 'lucide-react'
import { VOLUME_STEP } from '../lib/volume'
import { KnobId, KnobValues } from './tvTrouble'
import { useTvToys } from '../store/theme'

/** Two rabbit ears on a little base. */
export function RabbitEars({ className = 'w-6 h-6' }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" className={className} fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden>
      <path d="M12 17 4 3M12 17 20 5M12 17v3M7 21h10" />
      <circle cx="4" cy="3" r="1" fill="currentColor" />
      <circle cx="20" cy="5" r="1" fill="currentColor" />
    </svg>
  )
}

interface KnobProps {
  label: string
  /** 0..1 position of the pointer, or undefined for a click-stop dial that just spins. */
  frac?: number
  now: number
  min: number
  max: number
  text?: string
  /** Degrees of turning per step when dragging. */
  degPerStep: number
  onDelta: (steps: number) => void
  testId: string
}

/** A chrome rotary knob that is a real slider: arrows, wheel, drag to rotate, tap the left or right half for -/+. */
function Knob({ label, frac, now, min, max, text, degPerStep, onDelta, testId }: KnobProps) {
  const [spin, setSpin] = useState(0)
  const drag = useRef<{ x: number; y: number; angle: number; acc: number; moved: number; id: number } | null>(null)
  const step = (d: number) => {
    if (!d) return
    if (frac === undefined) setSpin((s) => s + d * degPerStep)
    onDelta(d)
  }
  const angleOf = (e: React.PointerEvent) => {
    const r = (e.currentTarget as HTMLElement).getBoundingClientRect()
    return (Math.atan2(e.clientY - (r.top + r.height / 2), e.clientX - (r.left + r.width / 2)) * 180) / Math.PI
  }
  const rot = frac === undefined ? spin : -135 + frac * 270
  return (
    <div className="flex flex-col items-center gap-1 select-none">
      <div
        role="slider"
        tabIndex={0}
        aria-label={label}
        aria-valuemin={min}
        aria-valuemax={max}
        aria-valuenow={now}
        aria-valuetext={text}
        data-testid={testId}
        className="tv-knob relative w-12 h-12 rounded-full touch-none cursor-grab active:cursor-grabbing focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
        onClick={(e) => e.stopPropagation()}
        onKeyDown={(e) => {
          const d = e.key === 'ArrowRight' || e.key === 'ArrowUp' ? 1 : e.key === 'ArrowLeft' || e.key === 'ArrowDown' ? -1 : 0
          if (!d) return
          e.preventDefault()
          e.stopPropagation()
          step(d)
        }}
        onWheel={(e) => step(e.deltaY < 0 ? 1 : -1)}
        onPointerDown={(e) => {
          e.stopPropagation()
          e.currentTarget.setPointerCapture?.(e.pointerId)
          drag.current = { x: e.clientX, y: e.clientY, angle: angleOf(e), acc: 0, moved: 0, id: e.pointerId }
        }}
        onPointerMove={(e) => {
          const d = drag.current
          if (!d || d.id !== e.pointerId) return
          d.moved = Math.max(d.moved, Math.hypot(e.clientX - d.x, e.clientY - d.y))
          const a = angleOf(e)
          let diff = a - d.angle
          if (diff > 180) diff -= 360
          if (diff < -180) diff += 360
          d.angle = a
          d.acc += diff
          const n = Math.trunc(d.acc / degPerStep)
          if (n) { d.acc -= n * degPerStep; step(n) }
        }}
        onPointerUp={(e) => {
          const d = drag.current
          drag.current = null
          if (d && d.moved < 5) {
            const r = e.currentTarget.getBoundingClientRect()
            step(e.clientX < r.left + r.width / 2 ? -1 : 1)
          }
        }}
        onPointerCancel={() => { drag.current = null }}
      >
        <span className="tv-knob-cap absolute inset-0 rounded-full" style={{ transform: `rotate(${rot}deg)` }}>
          <span className="absolute left-1/2 top-[6px] h-3.5 w-[3px] -translate-x-1/2 rounded bg-black/70" />
        </span>
      </div>
      <span className="tv-engrave text-[10px] font-semibold tracking-[0.14em] uppercase">{label}</span>
    </div>
  )
}

interface Props {
  /** Tile volume 0-100 (0 while muted), or undefined where the device can't set volume (iOS): no VOLUME knob. */
  volume?: number
  knobs: KnobValues
  /** Tell the user which knob needs turning (a fault is on). */
  trouble: boolean
  visible: boolean
  onVolume: (v: number) => void
  onTurn: (id: KnobId, v: number) => void
  onWhack: () => void
  onClick: () => void
  /** Optional sound hook for each click-stop. */
  onTick: () => void
  /** Reports the panel height so the tile's control bar can sit above it. */
  onHeight?: (h: number) => void
}

/** The 80s TV panel along the bottom of a fullscreen tile (Retro + "Show TV knobs"). */
export function TvKnobs({ volume, knobs, trouble, visible, onVolume, onTurn, onWhack, onClick, onTick, onHeight }: Props) {
  const [antenna, setAntenna] = useState(false)
  const panel = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const el = panel.current
    if (!el || !onHeight) return
    onHeight(el.offsetHeight)
    if (typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(() => onHeight(el.offsetHeight))
    ro.observe(el)
    return () => { ro.disconnect(); onHeight(0) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  const color = useTvToys((s) => s.color)
  const hue = useTvToys((s) => s.hue)
  const mono = useTvToys((s) => s.mono)
  const setPicture = useTvToys((s) => s.setPicture)
  const vol = Math.round(volume ?? 0)
  const frac = (v: number) => v / 100
  return (
    <div
      ref={panel}
      data-testid="tv-knobs"
      className={`tv-panel fixed inset-x-0 bottom-0 z-40 flex flex-wrap items-end justify-center gap-x-4 gap-y-2 px-3 py-2 transition-opacity duration-300 ${
        visible ? 'opacity-100' : 'opacity-0 pointer-events-none'
      }`}
      onClick={(e) => { e.stopPropagation(); onClick() }}
      onDoubleClick={(e) => e.stopPropagation()}
      onKeyDown={onClick}
    >
      {volume !== undefined && (
        <Knob label="Volume" testId="tv-knob-volume" frac={vol / 100} now={vol} min={0} max={100} text={`${vol}%`} degPerStep={27}
          onDelta={(d) => { onTick(); onVolume(Math.min(100, Math.max(0, vol + d * 2 * VOLUME_STEP))) }} />
      )}
      <Knob label="Color" testId="tv-knob-color" frac={color / 100} now={color} min={0} max={100} text={`Color ${color}`} degPerStep={13.5}
        onDelta={(d) => { onTick(); setPicture({ color: Math.min(100, Math.max(0, color + d * 5)) }) }} />
      <Knob label="Hue" testId="tv-knob-hue" frac={hue / 100} now={hue} min={0} max={100} text={`Hue ${hue}`} degPerStep={13.5}
        onDelta={(d) => { onTick(); setPicture({ hue: Math.min(100, Math.max(0, hue + d * 5)) }) }} />
      <Knob label="V-Hold" testId="tv-knob-vhold" frac={frac(knobs.v)} now={knobs.v} min={0} max={100} degPerStep={13.5}
        onDelta={(d) => { onTick(); onTurn('v', knobs.v + d * 5) }} />
      <Knob label="H-Hold" testId="tv-knob-hhold" frac={frac(knobs.h)} now={knobs.h} min={0} max={100} degPerStep={13.5}
        onDelta={(d) => { onTick(); onTurn('h', knobs.h + d * 5) }} />
      <div className="flex items-end gap-2">
        <button
          type="button"
          data-testid="tv-mono-btn"
          aria-pressed={mono}
          title="Color or black & white"
          className="tv-btn min-w-[44px] min-h-[44px] px-2 flex flex-col items-center justify-center gap-0.5 rounded-md"
          onClick={(e) => { e.stopPropagation(); onTick(); setPicture({ mono: !mono }) }}
        >
          <span className="text-[11px] font-bold leading-none tracking-wide">
            <span className={mono ? 'opacity-40' : ''}>COLOR</span> · <span className={mono ? '' : 'opacity-40'}>B&amp;W</span>
          </span>
          <span className="text-[10px] font-semibold leading-none">{mono ? 'Black & white' : 'Color'}</span>
        </button>
        <button
          type="button"
          data-testid="tv-antenna-btn"
          aria-expanded={antenna}
          className={`tv-btn min-w-[44px] min-h-[44px] px-2 flex flex-col items-center justify-center gap-0.5 rounded-md ${trouble ? 'ring-1 ring-accent' : ''}`}
          onClick={(e) => { e.stopPropagation(); setAntenna((a) => !a) }}
        >
          <RabbitEars className="w-5 h-5" />
          <span className="text-[10px] font-semibold leading-none">Adjust antenna</span>
        </button>
        <button
          type="button"
          data-testid="tv-whack-btn"
          className="tv-btn min-w-[44px] min-h-[44px] px-2 flex flex-col items-center justify-center gap-0.5 rounded-md"
          onClick={(e) => { e.stopPropagation(); onWhack() }}
        >
          <HandFist className="w-5 h-5" aria-hidden />
          <span className="text-[10px] font-semibold leading-none">Give it a whack</span>
        </button>
      </div>
      {antenna && <AntennaTray value={knobs.a} onChange={(v) => onTurn('a', v)} />}
    </div>
  )
}

/** A strip you drag the rabbit ears along; one animation frame at a time. */
export function AntennaTray({ value, onChange }: { value: number; onChange: (v: number) => void }) {
  const track = useRef<HTMLDivElement>(null)
  const pending = useRef<number | null>(null)
  const raf = useRef(0)
  const dragging = useRef(false)
  const emit = (v: number) => {
    pending.current = v
    if (raf.current) return
    raf.current = requestAnimationFrame(() => {
      raf.current = 0
      if (pending.current !== null) onChange(pending.current)
      pending.current = null
    })
  }
  const fromX = (x: number) => {
    const r = track.current!.getBoundingClientRect()
    return Math.min(100, Math.max(0, ((x - r.left) / r.width) * 100))
  }
  return (
    <div className="basis-full flex justify-center">
      <div
        ref={track}
        role="slider"
        tabIndex={0}
        aria-label="Antenna angle"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(value)}
        data-testid="tv-antenna"
        className="tv-btn relative h-12 w-full max-w-sm rounded-md touch-none cursor-ew-resize focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
        onClick={(e) => e.stopPropagation()}
        onKeyDown={(e) => {
          const d = e.key === 'ArrowRight' || e.key === 'ArrowUp' ? 1 : e.key === 'ArrowLeft' || e.key === 'ArrowDown' ? -1 : 0
          if (!d) return
          e.preventDefault()
          e.stopPropagation()
          onChange(Math.min(100, Math.max(0, value + d * 2)))
        }}
        onPointerDown={(e) => { e.stopPropagation(); e.currentTarget.setPointerCapture?.(e.pointerId); dragging.current = true; emit(fromX(e.clientX)) }}
        onPointerMove={(e) => { if (dragging.current) emit(fromX(e.clientX)) }}
        onPointerUp={() => { dragging.current = false }}
        onPointerCancel={() => { dragging.current = false }}
      >
        <span className="absolute inset-x-3 top-1/2 h-px bg-white/30" />
        <span className="absolute top-1/2 -translate-x-1/2 -translate-y-1/2 text-white" style={{ left: `${6 + value * 0.88}%`, transform: `translate(-50%, -50%) rotate(${(value - 50) * 0.5}deg)` }}>
          <RabbitEars className="w-8 h-8" />
        </span>
      </div>
    </div>
  )
}
