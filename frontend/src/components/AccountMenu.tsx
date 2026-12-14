import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Eye, LogIn, LogOut, UserRound, UserCog } from 'lucide-react'
import { useAuth } from '../store/auth'

const COLOURS = ['#2563eb', '#7c3aed', '#db2777', '#dc2626', '#d97706', '#059669', '#0891b2', '#4f46e5']

function colourFor(name: string) {
  let h = 0
  for (const c of name) h = (h * 31 + c.charCodeAt(0)) >>> 0
  return COLOURS[h % COLOURS.length]
}

function initials(name: string) {
  const parts = name.trim().split(/[\s._-]+/).filter(Boolean)
  const s = parts.length > 1 ? parts[0][0] + parts[1][0] : (parts[0] ?? '?').slice(0, 2)
  return s.toUpperCase()
}

/** Round avatar button at the top right with a small menu: who you are, account settings, sign out. */
export function AccountMenu() {
  const user = useAuth((s) => s.user)
  const logout = useAuth((s) => s.logout)
  const viewAs = useAuth((s) => s.viewAs)
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const btn = useRef<HTMLButtonElement>(null)
  const menu = useRef<HTMLDivElement>(null)

  const isGuest = user?.kind === 'guest' && user.id === null
  const items = () => Array.from(menu.current?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? [])

  useEffect(() => {
    if (!open) return
    items()[0]?.focus()
    const onDown = (e: MouseEvent) => {
      const t = e.target as Node
      if (!menu.current?.contains(t) && !btn.current?.contains(t)) setOpen(false)
    }
    document.addEventListener('mousedown', onDown)
    return () => document.removeEventListener('mousedown', onDown)
  }, [open])

  if (!user) return null

  const close = (refocus = true) => {
    setOpen(false)
    if (refocus) btn.current?.focus()
  }
  const act = (fn: () => void) => () => { close(false); fn() }

  const onKey = (e: React.KeyboardEvent) => {
    const list = items()
    const i = list.indexOf(document.activeElement as HTMLElement)
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close() }
    else if (e.key === 'ArrowDown') { e.preventDefault(); list[(i + 1) % list.length]?.focus() }
    else if (e.key === 'ArrowUp') { e.preventDefault(); list[(i - 1 + list.length) % list.length]?.focus() }
    else if (e.key === 'Home') { e.preventDefault(); list[0]?.focus() }
    else if (e.key === 'End') { e.preventDefault(); list[list.length - 1]?.focus() }
    else if (e.key === 'Tab') close(false)
  }

  const bg = isGuest ? undefined : { backgroundColor: colourFor(user.username) }
  const roleLabel = user.view_as
    ? `Viewing as ${user.view_as}`
    : isGuest
      ? 'Guest'
      : `${user.username} · ${user.role === 'admin' ? 'Admin' : 'Viewer'}`
  const item = 'w-full flex items-center gap-2 px-3 py-2 text-sm text-left hover:bg-surface-3 focus:bg-surface-3 focus:outline-none'

  return (
    <div className="relative">
      <button
        ref={btn}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={`Account menu, ${roleLabel}`}
        onClick={() => setOpen((o) => !o)}
        onKeyDown={(e) => { if (e.key === 'ArrowDown' && !open) { e.preventDefault(); setOpen(true) } }}
        className="w-8 h-8 rounded-full flex items-center justify-center text-xs font-semibold text-white bg-surface-4 focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent"
        style={bg}
      >
        {isGuest ? <UserRound className="w-4 h-4" aria-hidden /> : initials(user.username)}
      </button>
      {open && (
        <div
          ref={menu}
          role="menu"
          aria-label="Account"
          onKeyDown={onKey}
          className="absolute right-0 top-full mt-2 z-50 w-56 rounded-lg border border-surface-4 bg-surface-2 shadow-xl py-1"
        >
          <div className="px-3 py-2 border-b border-surface-4" role="none">
            <div className="text-sm font-medium truncate">{isGuest ? 'Guest' : user.username}</div>
            <div className="text-xs text-muted">{user.view_as ? `Viewing as ${user.view_as}` : isGuest ? 'Watching without an account' : user.role === 'admin' ? 'Admin' : 'Viewer'}</div>
          </div>
          {user.view_as && (
            <button role="menuitem" className={item} onClick={act(() => viewAs(null))}><Eye className="w-4 h-4" /> Exit view as</button>
          )}
          {isGuest ? (
            <button role="menuitem" className={item} onClick={act(() => logout())}><LogIn className="w-4 h-4" /> Sign in</button>
          ) : (
            <>
              <button role="menuitem" className={item} onClick={act(() => navigate('/settings/account'))}><UserCog className="w-4 h-4" /> Account settings</button>
              {!user.ha && <button role="menuitem" className={item} onClick={act(() => logout())}><LogOut className="w-4 h-4" /> Sign out</button>}
            </>
          )}
        </div>
      )}
    </div>
  )
}
