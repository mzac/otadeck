import { withBase } from '../base'

export function Logo({ large = false }: { large?: boolean }) {
  return (
    <div className="flex items-center gap-2.5 select-none">
      <img src={withBase('/icon.svg')} alt="" className={large ? 'w-11 h-11' : 'w-8 h-8'} />
      <div className="leading-none">
        <div className={`font-semibold tracking-tight ${large ? 'text-xl' : 'text-base'}`}>TunerDeck</div>
        {large && <div className="text-xs text-muted mt-1">Live TV in your browser</div>}
      </div>
    </div>
  )
}
