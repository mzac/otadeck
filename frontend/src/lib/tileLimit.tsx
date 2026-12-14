import { useEffect } from 'react'
import { create } from 'zustand'
import { useAuth } from '../store/auth'

/** Tiles a guest may have open at once (the admin's "Tuners guests may use"); null for everyone else. */
export function guestTileLimit(): number | null {
  const u = useAuth.getState().user
  if (u?.kind !== 'guest') return null
  return Math.max(1, Math.min(4, u.guest_tile_limit ?? 1))
}

export const useGuestTileLimit = (): number | null =>
  useAuth((s) => (s.user?.kind === 'guest' ? Math.max(1, Math.min(4, s.user.guest_tile_limit ?? 1)) : null))

export const guestLimitMessage = (limit: number) =>
  limit === 1
    ? 'Guests can watch 1 channel at a time. Tap a channel to switch.'
    : `Guests can watch ${limit} channels at a time. Tap a channel to switch.`

interface NoteState { text: string | null; show: (t: string) => void; clear: () => void }
export const useNote = create<NoteState>((set) => ({ text: null, show: (text) => set({ text }), clear: () => set({ text: null }) }))

/** Short note at the bottom of the screen (shown when a disabled + is tapped; works on touch where there is no hover). */
export function NoteHost() {
  const text = useNote((s) => s.text)
  const clear = useNote((s) => s.clear)
  useEffect(() => {
    if (!text) return
    const id = window.setTimeout(clear, 4000)
    return () => window.clearTimeout(id)
  }, [text, clear])
  if (!text) return null
  return (
    <div role="status" className="fixed z-50 left-1/2 -translate-x-1/2 bottom-20 md:bottom-6 max-w-[90vw] px-4 py-2 rounded-lg bg-surface-3 border border-surface-4 text-sm shadow-lg text-center">
      {text}
    </div>
  )
}
