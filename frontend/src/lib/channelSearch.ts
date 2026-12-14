import { create } from 'zustand'

/** The search box text, shared by the channel grid and the sidebar list (not saved). */
export const useChannelSearch = create<{ q: string; setQ: (q: string) => void }>((set) => ({
  q: '',
  setQ: (q) => set({ q }),
}))
