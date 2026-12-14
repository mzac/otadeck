import { ReactNode, useRef } from 'react'
import { useDialog } from '../lib/dialog'

/** A modal dialog or bottom sheet: dimmed backdrop (click closes), Esc closes, focus is trapped and restored. */
export function Dialog({ label, onClose, overlayClass, className, children }: {
  label: string
  onClose: () => void
  overlayClass: string
  className: string
  children: ReactNode
}) {
  const box = useRef<HTMLDivElement>(null)
  useDialog(box, { onClose, lockScroll: true, trap: true })
  return (
    <div className={overlayClass} onClick={onClose}>
      <div ref={box} role="dialog" aria-modal="true" aria-label={label} className={className} onClick={(e) => e.stopPropagation()}>
        {children}
      </div>
    </div>
  )
}
