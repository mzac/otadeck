import { RefObject, useEffect, useRef } from 'react'

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'

// Recently focused elements: a dialog's own autofocus runs before its effect, so the
// opener has to be remembered from before that.
const recentFocus: HTMLElement[] = []
if (typeof document !== 'undefined') {
  document.addEventListener('focusin', (e) => {
    if (e.target instanceof HTMLElement) {
      recentFocus.push(e.target)
      if (recentFocus.length > 8) recentFocus.shift()
    }
  })
}

interface Options {
  /** Esc and (when closeOnOutside) a click outside call this. Omit for dialogs that must be answered. */
  onClose?: () => void
  closeOnOutside?: boolean
  /** Stop the page behind from scrolling (sheets and modals). */
  lockScroll?: boolean
  /** Keep Tab inside the dialog (modal dialogs and sheets, not popovers). */
  trap?: boolean
  /** Elements that count as "inside" for outside clicks (e.g. the button that opens a popover). */
  ignore?: RefObject<HTMLElement | null>
}

/**
 * Dialog basics shared by every modal, sheet and popover: focus moves in on open and
 * returns to whatever opened it on close, Esc closes, an outside click closes popovers,
 * Tab is trapped in modals, and sheets lock the page scroll.
 */
export function useDialog(ref: RefObject<HTMLElement | null>, opts: Options = {}) {
  const o = useRef(opts)
  o.current = opts

  useEffect(() => {
    const root = ref.current
    if (!root) return
    const opener = [...recentFocus].reverse().find((el) => el.isConnected && !root.contains(el) && el !== document.body) ?? null
    if (!root.contains(document.activeElement)) {
      const first = root.querySelector<HTMLElement>(FOCUSABLE)
      if (first) first.focus()
      else {
        if (!root.hasAttribute('tabindex')) root.tabIndex = -1
        root.focus()
      }
    }
    const prevOverflow = document.body.style.overflow
    if (o.current.lockScroll) document.body.style.overflow = 'hidden'

    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && o.current.onClose) {
        e.preventDefault()
        e.stopPropagation()
        o.current.onClose()
      } else if (e.key === 'Tab' && o.current.trap) {
        const items = Array.from(root.querySelectorAll<HTMLElement>(FOCUSABLE)).filter((el) => el.offsetParent !== null)
        if (items.length === 0) return e.preventDefault()
        const first = items[0]
        const last = items[items.length - 1]
        const active = document.activeElement
        if (e.shiftKey && (active === first || !root.contains(active))) { e.preventDefault(); last.focus() }
        else if (!e.shiftKey && (active === last || !root.contains(active))) { e.preventDefault(); first.focus() }
      }
    }
    const onPointer = (e: PointerEvent) => {
      if (!o.current.closeOnOutside || !o.current.onClose) return
      const t = e.target as Node
      if (root.contains(t) || o.current.ignore?.current?.contains(t)) return
      o.current.onClose()
    }
    document.addEventListener('keydown', onKey, true)
    document.addEventListener('pointerdown', onPointer, true)
    return () => {
      document.removeEventListener('keydown', onKey, true)
      document.removeEventListener('pointerdown', onPointer, true)
      document.body.style.overflow = prevOverflow
      // Back to the trigger, unless the user already moved focus somewhere else on purpose.
      const a = document.activeElement
      if (opener && opener.isConnected && (!a || a === document.body || root.contains(a))) opener.focus()
    }
  }, [ref])
}
