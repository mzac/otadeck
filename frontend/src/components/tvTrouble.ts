import { RefObject, useCallback, useEffect, useRef, useState } from 'react'
import { TroubleLevel, useTvToys } from '../store/theme'
import { hissStart, hissStop, whackThump } from './tvSound'

export type FaultKind = 'roll' | 'tear' | 'snow' | 'shrink'
/** manual: the viewer caused it by turning a knob off its locked spot (no random fault, not counted as a fix). */
export interface Fault { kind: FaultKind; sweet: number; whacks: number; manual?: boolean }
export type KnobId = 'v' | 'h' | 'a'
export interface KnobValues { v: number; h: number; a: number }

/** Within this many units of the sweet spot, the picture locks. */
export const LOCK = 5
const FIRST_QUIET_MS = 60_000
const MEAN_MS: Record<Exclude<TroubleLevel, 'off'>, number> = { sometimes: 600_000, often: 120_000 }
const FIXES: Record<string, KnobId> = { roll: 'v', tear: 'h', snow: 'a' }
const KIND: Record<KnobId, FaultKind> = { v: 'roll', h: 'tear', a: 'snow' }
const clamp = (n: number) => Math.min(100, Math.max(0, n))

/** Faults can be forced from tests: window.__tdForceFault(tile, kind). Only in dev builds or with ?tdtest / td-test-hooks. */
const testHooks = (() => {
  try {
    return import.meta.env.DEV || location.search.includes('tdtest') || localStorage.getItem('td-test-hooks') === '1'
  } catch { return false }
})()
interface Handle { force: (k: FaultKind) => Fault | null; fix: () => void; read: () => { fault: Fault | null; knobs: KnobValues } }
const handles = new Map<number, Handle>()
if (testHooks) {
  const w = window as unknown as Record<string, unknown>
  w.__tdForceFault = (i: number, kind: FaultKind) => handles.get(i)?.force(kind) ?? null
  w.__tdFixFault = (i: number) => handles.get(i)?.fix()
  w.__tdFault = (i: number) => handles.get(i)?.read() ?? null
}

interface Opts {
  boxRef: RefObject<HTMLElement | null>
  retro: boolean
  level: TroubleLevel
  reduced: boolean
  playing: boolean
  index: number
  /** Show a short green note on the screen. */
  flash: (text: string, force?: boolean) => void
  /** Wake the tile controls (so the knob panel shows when a fault starts). */
  wake: () => void
  /** Sounds allowed right now (the setting is on and the tile is not muted). */
  sound: boolean
}

/** One tile's TV trouble: random faults, the knob positions, and the fixes. Visual only: never touches the stream. */
export function useTvTrouble({ boxRef, retro, level, reduced, playing, index, flash, wake, sound }: Opts) {
  const [fault, setFault] = useState<Fault | null>(null)
  const [knobs, setKnobs] = useState<KnobValues>({ v: 50, h: 50, a: 50 })
  const faultRef = useRef(fault)
  faultRef.current = fault
  const knobsRef = useRef(knobs)
  knobsRef.current = knobs
  /** Where each knob locks the picture. Like a real set, turning a knob off this spot makes the picture roll, tear or
   *  snow, and turning it back locks it again. Fixing a fault moves the lock point to where the knob ended up. */
  const home = useRef<KnobValues>({ v: 50, h: 50, a: 50 })
  const addFixed = useTvToys((s) => s.addFixed)
  const flashRef = useRef(flash)
  flashRef.current = flash
  const wakeRef = useRef(wake)
  wakeRef.current = wake
  const reducedRef = useRef(reduced)
  reducedRef.current = reduced

  const fix = useCallback(() => {
    const f = faultRef.current
    const id = f && FIXES[f.kind]
    if (id) home.current = { ...home.current, [id]: knobsRef.current[id] }
    faultRef.current = null
    setFault(null)
    flashRef.current('PICTURE OK', true)
    if (!f?.manual) addFixed()
  }, [addFixed])

  const start = useCallback((kind: FaultKind): Fault | null => {
    if (faultRef.current) return null
    if (reducedRef.current && (kind === 'roll' || kind === 'tear')) return null
    const sweet = kind === 'shrink' ? 0 : 15 + 5 * Math.floor(Math.random() * 15) // 15..85
    const f: Fault = { kind, sweet, whacks: 0 }
    const id = FIXES[kind]
    if (id) {
      const far: number[] = []
      for (let x = 0; x <= 100; x += 5) if (Math.abs(x - sweet) >= 30) far.push(x)
      knobsRef.current = { ...knobsRef.current, [id]: far[Math.floor(Math.random() * far.length)] }
      setKnobs(knobsRef.current)
    }
    faultRef.current = f
    setFault(f)
    wakeRef.current()
    return f
  }, [])

  const turn = useCallback((id: KnobId, value: number) => {
    const v = clamp(value)
    knobsRef.current = { ...knobsRef.current, [id]: v }
    setKnobs(knobsRef.current)
    const f = faultRef.current
    if (f && FIXES[f.kind] === id && Math.abs(v - f.sweet) <= LOCK) fix()
    else if (!f && Math.abs(v - home.current[id]) > LOCK) {
      const kind = KIND[id]
      if (reducedRef.current && kind !== 'snow') return // no rolling or tearing with reduced motion
      const m: Fault = { kind, sweet: home.current[id], whacks: 0, manual: true }
      faultRef.current = m
      setFault(m)
    }
  }, [fix])

  const whack = useCallback(() => {
    const scr = boxRef.current?.querySelector<HTMLElement>('.retro-screen')
    if (scr) {
      delete scr.dataset.whack
      void scr.offsetWidth // restart the animation on a repeat whack
      scr.dataset.whack = '1'
      window.setTimeout(() => { delete scr.dataset.whack }, 400)
    }
    if (sound) whackThump()
    const f = faultRef.current
    if (!f) return
    if (f.kind === 'shrink') {
      const whacks = f.whacks + 1
      if (whacks >= 3 || Math.random() < 0.7) fix()
      else setFault({ ...f, whacks })
    } else if ((f.kind === 'roll' || f.kind === 'tear') && Math.random() < 0.5) fix()
  }, [boxRef, fix, sound])

  // No faults without Retro; a fault ends if Retro is switched off.
  useEffect(() => { if (!retro) setFault(null) }, [retro])

  // Show the fault on the screen: data-fault plus CSS variables (the CSS does the rest; no per-frame JS).
  useEffect(() => {
    const scr = boxRef.current?.querySelector<HTMLElement>('.retro-screen')
    if (!scr) return
    if (!fault || !retro) {
      delete scr.dataset.fault
      scr.style.removeProperty('--fault-sev')
      scr.style.removeProperty('--roll-dur')
      return
    }
    scr.dataset.fault = fault.kind
    const id = FIXES[fault.kind]
    const d = id ? Math.abs(knobs[id] - fault.sweet) : 100
    scr.style.setProperty('--fault-sev', String(Math.min(1, d / 60)))
    scr.style.setProperty('--roll-dur', `${(0.7 + d * 0.08).toFixed(2)}s`)
  }, [boxRef, fault, knobs, retro])
  useEffect(() => () => {
    const scr = boxRef.current?.querySelector<HTMLElement>('.retro-screen')
    if (scr) delete scr.dataset.fault
  }, [boxRef])

  // Random faults: one timeout chain per tile; quiet for the first 60 s, paused while the page is hidden.
  useEffect(() => {
    if (!retro || level === 'off' || !playing) return
    let t: number
    const next = (first: boolean) => {
      const wait = MEAN_MS[level] * (0.5 + Math.random()) + (first ? FIRST_QUIET_MS : 0)
      t = window.setTimeout(() => {
        if (!document.hidden) {
          const kinds: FaultKind[] = reducedRef.current ? ['snow', 'shrink'] : ['roll', 'tear', 'snow', 'shrink']
          start(kinds[Math.floor(Math.random() * kinds.length)])
        }
        next(false)
      }, wait)
    }
    next(true)
    return () => window.clearTimeout(t)
  }, [retro, level, playing, start])

  // A soft hiss during bad reception.
  const snowing = fault?.kind === 'snow'
  useEffect(() => {
    if (!snowing || !sound) return
    hissStart()
    return hissStop
  }, [snowing, sound])

  useEffect(() => {
    if (!testHooks) return
    handles.set(index, { force: start, fix: () => { if (faultRef.current) fix() }, read: () => ({ fault: faultRef.current, knobs: knobsRef.current }) })
    return () => { if (handles.get(index)?.force === start) handles.delete(index) }
  }, [index, start, fix])

  return { fault, knobs, turn, whack }
}
