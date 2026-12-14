import { useRef, useState } from 'react'
import { Check, Copy } from 'lucide-react'

/** Read-only URL with a Copy button. navigator.clipboard only exists on HTTPS
 *  or localhost, so fall back to selecting the text and execCommand('copy');
 *  the field stays selectable for a manual long-press copy as a last resort. */
export function CopyField({ value, label, compact = false }: { value: string; label?: string; compact?: boolean }) {
  const ref = useRef<HTMLInputElement>(null)
  const [copied, setCopied] = useState(false)

  async function copy() {
    let ok = false
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(value)
        ok = true
      }
    } catch { /* fall through */ }
    if (!ok && ref.current) {
      ref.current.focus()
      ref.current.select()
      ref.current.setSelectionRange(0, value.length)
      try { ok = document.execCommand('copy') } catch { ok = false }
    }
    if (ok) {
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1500)
    }
  }

  if (compact) {
    // Just a button; the off-screen input is only there for the copy fallback.
    return (
      <>
        <input ref={ref} readOnly value={value} tabIndex={-1} aria-hidden className="fixed -left-[9999px] w-px h-px opacity-0" />
        <button type="button" className="btn-ghost px-2 py-1 text-xs flex-shrink-0" onClick={copy} aria-label={label} title={value}>
          {copied ? <Check className="w-3.5 h-3.5 text-success" /> : <Copy className="w-3.5 h-3.5" />}
          {copied ? 'Copied' : 'Copy link'}
        </button>
      </>
    )
  }

  return (
    <div className="flex gap-2 min-w-0">
      <input
        ref={ref}
        readOnly
        value={value}
        aria-label={label}
        className="input font-mono text-xs flex-1 min-w-0"
        onFocus={(e) => e.currentTarget.select()}
      />
      <button type="button" className="btn-ghost flex-shrink-0 w-24" onClick={copy}>
        {copied ? <Check className="w-4 h-4 text-success" /> : <Copy className="w-4 h-4" />}
        {copied ? 'Copied' : 'Copy'}
      </button>
    </div>
  )
}
