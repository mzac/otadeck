import { useEffect, useState } from 'react'
import { nowUnix } from './time'

/** Current time in unix seconds, refreshed every `ms` (and when the tab becomes visible again),
 *  so "now playing" and progress bars move without a network call. */
export function useNow(ms = 30_000): number {
  const [now, setNow] = useState(nowUnix)
  useEffect(() => {
    const tick = () => setNow(nowUnix())
    const id = window.setInterval(tick, ms)
    document.addEventListener('visibilitychange', tick)
    return () => {
      window.clearInterval(id)
      document.removeEventListener('visibilitychange', tick)
    }
  }, [ms])
  return now
}
