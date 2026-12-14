import { useMemo } from 'react'
import { useChannelSearch } from './channelSearch'
import { useFavorites } from './favorites'
import { currentProgram } from './time'
import { useTv } from '../store/tv'
import { useWatch } from '../store/watch'

/** Search (number, name, current title) plus the Favorites filter shared through the watch store.
 *  Used by the sidebar channel list and the "What's on now" grid. */
export function useChannelFilter(now: number) {
  const channels = useTv((s) => s.channels)
  const guideMap = useTv((s) => s.guideMap)
  const { favorites, toggle, canFavorite } = useFavorites()
  const favOnly = useWatch((s) => s.favoritesOnly) && canFavorite
  const setFavOnly = useWatch((s) => s.setFavoritesOnly)
  const q = useChannelSearch((s) => s.q)
  const setQ = useChannelSearch((s) => s.setQ)

  const list = useMemo(() => {
    const s = q.trim().toLowerCase()
    return channels.filter((c) => {
      if (favOnly && !favorites.has(c.GuideNumber)) return false
      if (!s) return true
      const prog = currentProgram(guideMap.get(c.GuideNumber), now)
      return c.GuideNumber.includes(s) || c.GuideName.toLowerCase().includes(s) || !!prog?.Title.toLowerCase().includes(s)
    })
  }, [channels, guideMap, favorites, favOnly, q, now])

  return { q, setQ, list, favOnly, setFavOnly, favorites, toggleFav: toggle, canFavorite, guideMap, total: channels.length }
}
