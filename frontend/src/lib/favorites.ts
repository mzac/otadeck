import { useMemo } from 'react'
import { create } from 'zustand'
import { api } from '../api'
import { useAuth } from '../store/auth'

const KEY = 'td-guest-favorites'

function readLocal(): string[] {
  try {
    const v = JSON.parse(localStorage.getItem(KEY) ?? '[]')
    return Array.isArray(v) ? v.filter((x) => typeof x === 'string').slice(0, 500) : []
  } catch { return [] }
}

/** Guests have no account: their favourites stay in this browser only. */
const useLocalFavorites = create<{ list: string[]; set: (l: string[]) => void }>((set) => ({
  list: readLocal(),
  set: (list) => {
    try { localStorage.setItem(KEY, JSON.stringify(list)) } catch { /* storage blocked */ }
    set({ list })
  },
}))

/** The user's favourite channels. Signed-in users: saved to their account so they follow them to every device
 *  (and into the favourites M3U). Guests: kept in this browser only (localStorage), never sent to the server. */
export function useFavorites() {
  const user = useAuth((s) => s.user)
  const setUser = useAuth((s) => s.setUser)
  const local = useLocalFavorites()
  const isGuest = user?.kind === 'guest' && user.id === null
  const canFavorite = !!user?.permissions.includes('favorites') || isGuest
  const favorites = useMemo(() => new Set(isGuest ? local.list : user?.favorites ?? []), [user, isGuest, local.list])

  async function toggle(num: string) {
    if (!user || !canFavorite) return
    const next = favorites.has(num) ? [...favorites].filter((n) => n !== num) : [...favorites, num]
    if (isGuest) { local.set(next); return }
    setUser({ ...user, favorites: next }) // optimistic
    try {
      setUser(await api.saveFavorites(next))
    } catch { /* keep optimistic state; next load corrects it */ }
  }

  return { favorites, toggle, canFavorite }
}
