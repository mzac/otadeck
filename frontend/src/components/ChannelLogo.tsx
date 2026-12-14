import { useState } from 'react'
import { Tv } from 'lucide-react'

export function ChannelLogo({ src, size = 'md' }: { src?: string; size?: 'sm' | 'md' | 'lg' }) {
  const [broken, setBroken] = useState(false)
  const cls = size === 'sm' ? 'w-6 h-6' : size === 'lg' ? 'w-12 h-12' : 'w-9 h-9'
  if (!src || broken) {
    return (
      <div className={`${cls} flex-shrink-0 rounded bg-surface-3/60 flex items-center justify-center`}>
        <Tv className={size === 'sm' ? 'w-3.5 h-3.5 text-muted' : 'w-4 h-4 text-muted'} />
      </div>
    )
  }
  return <img src={src} alt="" loading="lazy" className={`${cls} flex-shrink-0 object-contain`} onError={() => setBroken(true)} />
}
