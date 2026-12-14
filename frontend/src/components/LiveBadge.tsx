import type { LiveInfo } from '../lib/live'

/** "● 2 watching" in red; renders nothing when nobody watches the channel. */
export function LiveBadge({ info, className = '', short = false }: { info: LiveInfo; className?: string; short?: boolean }) {
  if (!info.label) return null
  return (
    <span title={info.label} aria-label={info.label} data-testid="live-badge" className={`inline-flex items-center gap-1 shrink-0 text-[10px] font-semibold text-danger whitespace-nowrap ${className}`}>
      <span aria-hidden className="w-1.5 h-1.5 rounded-full bg-danger" />
      {short ? info.watching : info.label}
    </span>
  )
}
