import { withBase } from '../base'
import { useTv } from '../store/tv'

interface StreamsEvent {
  channels: Record<string, number>
  tuners_in_use: number
  limit: number
  tuners_free: number | null
}

/** One EventSource per tab with our own reconnect (backoff 1 s up to 30 s). Returns a stop function. */
export function startEvents(): () => void {
  let es: EventSource | null = null
  let timer: number | undefined
  let delay = 1000
  let stopped = false

  const connect = () => {
    if (stopped) return
    es = new EventSource(withBase('/api/events'))
    es.onopen = () => {
      delay = 1000
      useTv.setState({ sseConnected: true })
    }
    es.addEventListener('streams', (e) => {
      try {
        const d: StreamsEvent = JSON.parse((e as MessageEvent).data)
        const prev = useTv.getState()
        useTv.setState({
          channelViewers: d.channels,
          activeStreams: d.tuners_in_use,
          streamLimit: d.limit,
          tunersFree: d.tuners_free ?? prev.tunersFree,
          viewers: Object.values(d.channels).reduce((a, b) => a + b, 0),
          sseConnected: true,
        })
      } catch { /* ignore a malformed event */ }
    })
    es.onerror = () => {
      es?.close()
      es = null
      useTv.setState({ sseConnected: false })
      timer = window.setTimeout(connect, delay)
      delay = Math.min(delay * 2, 30_000)
    }
  }
  connect()
  return () => {
    stopped = true
    window.clearTimeout(timer)
    es?.close()
    useTv.setState({ sseConnected: false })
  }
}
