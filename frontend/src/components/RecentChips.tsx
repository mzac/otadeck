import { useEffect, useState } from 'react'
import { X } from 'lucide-react'
import { useTv } from '../store/tv'
import { useWatch } from '../store/watch'
import { ChannelLogo } from './ChannelLogo'

/** "Recently watched" chips. Each has a small ✕ in a circle (a sibling button, not nested) that forgets it;
 *  "Clear all" forgets the whole list, with an Undo for a few seconds. */
export function RecentChips() {
  const channels = useTv((s) => s.channels)
  const guideMap = useTv((s) => s.guideMap)
  const recent = useWatch((s) => s.recent)
  const tune = useWatch((s) => s.tune)
  const removeRecent = useWatch((s) => s.removeRecent)
  const setRecent = useWatch((s) => s.setRecent)
  const [undo, setUndo] = useState<string[] | null>(null)
  useEffect(() => {
    if (!undo) return
    const t = setTimeout(() => setUndo(null), 6000)
    return () => clearTimeout(t)
  }, [undo])
  const list = recent
    .map((num) => channels.find((c) => c.GuideNumber === num))
    .filter((c): c is NonNullable<typeof c> => !!c && !c.DRM)
    .slice(0, 4)
  if (list.length === 0) {
    if (!undo) return null
    return (
      <div data-testid="recent-cleared" role="status" className="text-sm text-muted flex items-center gap-2">
        Recently watched cleared.
        <button
          data-testid="recent-undo"
          className="text-accent hover:underline"
          onClick={() => {
            setRecent(undo)
            setUndo(null)
          }}
        >
          Undo
        </button>
      </div>
    )
  }
  return (
    <div data-testid="recent-chips">
      <div className="flex items-baseline justify-between gap-2 mb-2">
        <div className="text-xs uppercase tracking-wide text-muted">Recently watched</div>
        {list.length > 1 && (
          <button
            data-testid="recent-clear-all"
            className="text-xs text-muted hover:text-danger"
            title="Forget all recently watched channels"
            onClick={() => {
              setUndo(recent)
              setRecent([])
            }}
          >
            Clear all
          </button>
        )}
      </div>
      <div className="flex flex-wrap gap-2">
        {list.map((c) => (
          <div key={c.GuideNumber} data-testid="recent-chip" data-channel={c.GuideNumber} className="group relative max-w-full">
            <button className="btn-ghost py-1.5 px-3 text-sm gap-2 max-w-full" onClick={() => tune(c.GuideNumber)} title={`Watch ${c.GuideName}`}>
              <ChannelLogo src={guideMap.get(c.GuideNumber)?.ImageURL} size="sm" name={c.GuideName} />
              <span className="text-muted">{c.GuideNumber}</span>
              <span className="truncate">{c.GuideName}</span>
            </button>
            <button
              data-testid="recent-remove"
              aria-label={`Remove ${c.GuideName} from recently watched`}
              title="Remove from recently watched"
              onClick={() => removeRecent(c.GuideNumber)}
              className="absolute -top-2 -right-2 w-6 h-6 rounded-full border border-surface-4 bg-surface-2 text-muted hover:text-danger hover:border-danger flex items-center justify-center shadow transition-opacity opacity-0 group-hover:opacity-100 group-focus-within:opacity-100 focus:opacity-100 [@media(hover:none)]:opacity-100"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        ))}
      </div>
    </div>
  )
}
