import { useEffect, useState } from 'react'
import { create } from 'zustand'

/** Players per screen: a per-device choice, offered only on big screens with a mouse. */
export type PerScreen = 4 | 6 | 9
export const PER_SCREEN_OPTIONS: PerScreen[] = [4, 6, 9]

const BIG_SCREEN = '(min-width: 1280px) and (pointer: fine)'
const bigScreen = () => !!window.matchMedia?.(BIG_SCREEN).matches

export const usePerScreen = create<{ value: PerScreen; set: (n: PerScreen) => void }>((set) => ({
  value: (() => {
    try {
      const n = Number(localStorage.getItem('td-per-screen'))
      return n === 6 || n === 9 ? n : 4
    } catch { return 4 }
  })(),
  set: (value) => {
    try { localStorage.setItem('td-per-screen', String(value)) } catch { /* ignore */ }
    set({ value })
  },
}))

/** The most tiles this device may add right now (4 unless the screen is big and the user chose more). */
export const maxTiles = (): number => (bigScreen() ? usePerScreen.getState().value : 4)

/** True on screens where the setting is offered; follows window resizes. */
export function useBigScreen(): boolean {
  const [big, setBig] = useState(bigScreen)
  useEffect(() => {
    const mq = window.matchMedia(BIG_SCREEN)
    const on = () => setBig(mq.matches)
    mq.addEventListener('change', on)
    on()
    return () => mq.removeEventListener('change', on)
  }, [])
  return big
}

export function useMaxTiles(): number {
  const big = useBigScreen()
  const v = usePerScreen((s) => s.value)
  return big ? v : 4
}
