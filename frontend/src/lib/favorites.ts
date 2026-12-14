import { useMemo } from 'react'
import { api } from '../api'
import { useAuth } from '../store/auth'

/** The signed-in user's favourite channels, saved to their account so they
 *  follow them to every device (and into the favourites M3U). */
export function useFavorites() {
  const user = useAuth((s) => s.user)
  const setUser = useAuth((s) => s.setUser)
  const canFavorite = !!user?.permissions.includes('favorites')
  const favorites = useMemo(() => new Set(user?.favorites ?? []), [user])

  async function toggle(num: string) {
    if (!user || !canFavorite) return
    const next = favorites.has(num) ? [...favorites].filter((n) => n !== num) : [...favorites, num]
    setUser({ ...user, favorites: next }) // optimistic
    try {
      setUser(await api.saveFavorites(next))
    } catch { /* keep optimistic state; next load corrects it */ }
  }

  return { favorites, toggle, canFavorite }
}
