import { useState } from 'react'
import { Tv } from 'lucide-react'

export function ChannelLogo({ src, size = 'md', name }: { src?: string; size?: 'sm' | 'md' | 'lg'; name?: string }) {
  const [broken, setBroken] = useState(false)
  const cls = size === 'sm' ? 'w-6 h-6' : size === 'lg' ? 'w-14 h-14' : 'w-9 h-9'
  if ((!src || broken) && name) {
    const initials = (name.match(/[A-Za-z0-9]+/g) ?? []).join('').slice(0, 3).toUpperCase() || name.slice(0, 2)
    return (
      <div data-testid="logo-initials" className={`${cls} ch-initials flex-shrink-0 rounded bg-surface-3/60 text-muted flex items-center justify-center ${size === 'lg' ? 'text-sm' : 'text-[10px]'} font-bold`}>
        {initials}
      </div>
    )
  }
  if (!src || broken) {
    return (
      <div className={`${cls} flex-shrink-0 rounded bg-surface-3/60 flex items-center justify-center`}>
        <Tv className={size === 'sm' ? 'w-3.5 h-3.5 text-muted' : 'w-4 h-4 text-muted'} />
      </div>
    )
  }
  return <img src={src} alt="" loading="lazy" className={`${cls} flex-shrink-0 object-contain`} onError={() => setBroken(true)} />
}
