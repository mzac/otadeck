import { FormEvent, useRef, useState } from 'react'
import { KeyRound } from 'lucide-react'
import { api } from '../api'
import { useAuth } from '../store/auth'
import { useDialog } from '../lib/dialog'

export function ChangePasswordModal({ forced = false, onClose }: { forced?: boolean; onClose?: () => void }) {
  const { user, setUser } = useAuth()
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [confirm, setConfirm] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const box = useRef<HTMLFormElement>(null)
  useDialog(box, { onClose: forced ? undefined : onClose, lockScroll: true, trap: true })

  async function submit(e: FormEvent) {
    e.preventDefault()
    setError('')
    if (next.length < 6) return setError('Use at least 6 characters')
    if (next !== confirm) return setError("Passwords don't match")
    setBusy(true)
    try {
      await api.changePassword(current, next)
      if (user) setUser({ ...user, must_change_password: false })
      onClose?.()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="fixed inset-0 z-[60] bg-black/60 flex items-center justify-center p-4" onClick={() => !forced && onClose?.()}>
      <form ref={box} role="dialog" aria-modal="true" aria-labelledby="pw-title" className="card p-5 w-full max-w-sm space-y-4" onSubmit={submit} onClick={(e) => e.stopPropagation()}>
        <div className="flex items-center gap-2">
          <KeyRound className="w-5 h-5 text-accent" />
          <h2 id="pw-title" className="font-semibold">{forced ? 'Choose a new password' : 'Change password'}</h2>
        </div>
        {forced && <p className="text-sm text-muted">Your password was set by an administrator or is the default. Pick a new one to continue.</p>}
        <div>
          <label className="label" htmlFor="cur">{forced ? 'Password you just signed in with' : 'Current password'}</label>
          <input id="cur" type="password" className="input" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} required autoFocus />
        </div>
        <div>
          <label className="label" htmlFor="new">New password</label>
          <input id="new" type="password" className="input" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} required />
        </div>
        <div>
          <label className="label" htmlFor="conf">Confirm</label>
          <input id="conf" type="password" className="input" autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} required />
        </div>
        {error && <div className="text-sm text-danger">{error}</div>}
        <div className="flex gap-2 justify-end">
          {!forced && <button type="button" className="btn-ghost" onClick={onClose}>Cancel</button>}
          <button className="btn-primary" disabled={busy}>{busy ? 'Saving…' : 'Save password'}</button>
        </div>
      </form>
    </div>
  )
}
