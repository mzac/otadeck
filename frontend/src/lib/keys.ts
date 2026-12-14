/** Shared guard for Watch keyboard shortcuts. True when the key should be left alone. */
export function ignoreKey(e: KeyboardEvent): boolean {
  if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey) return true
  const t = e.target instanceof Element ? e.target : null
  if (t) {
    if (t.closest('input, select, textarea, [role="slider"], [contenteditable=""], [contenteditable="true"]')) return true
  }
  if (document.querySelector('[role="dialog"]')) return true
  // Space activates focused buttons/links: don't also pause.
  if ((e.key === ' ' || e.code === 'Space') && t?.closest('button, a, summary, [role="button"]')) return true
  return false
}
