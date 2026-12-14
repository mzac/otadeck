import { FormEvent, useEffect, useState } from 'react'
import { Navigate, useNavigate, useSearchParams } from 'react-router-dom'
import { Eye, KeyRound, Moon, Sun } from 'lucide-react'
import { api } from '../api'
import { useAuth } from '../store/auth'
import { useTheme } from '../store/theme'
import { Logo } from '../components/Logo'
import { withBase } from '../base'

export function LoginPage() {
  const { user, login, loginCode, guestLogin } = useAuth()
  const { theme, toggle } = useTheme()
  const navigate = useNavigate()
  const [params, setParams] = useSearchParams()
  const ch = params.get('ch')
  const home = ch ? `/?ch=${encodeURIComponent(ch)}` : '/'
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [defaults, setDefaults] = useState<{ username: string; password: string } | null>(null)
  const [guestAccess, setGuestAccess] = useState(false)
  const [sso, setSso] = useState<{ label: string; hide_password: boolean } | null>(null)
  // Second step for accounts with two-factor: the ticket from the password step, and the code typed so far.
  const [ticket, setTicket] = useState<string | null>(null)
  const [code, setCode] = useState('')
  const [recovery, setRecovery] = useState(false)

  // Fresh install: show the default login right here instead of making people
  // look it up. Disappears once the admin sets their own password.
  useEffect(() => {
    api.setupHint().then((r) => { setDefaults(r.default_login); setGuestAccess(!!r.guest_access); setSso(r.sso ?? null) }).catch(() => {})
  }, [])

  // A failed single sign-on comes back as /login?sso_error=...: show it once, then tidy the address.
  useEffect(() => {
    const e = params.get('sso_error')
    if (e) {
      setError(e)
      const next = new URLSearchParams(params)
      next.delete('sso_error')
      setParams(next, { replace: true })
    }
  }, [params, setParams])

  if (user) return <Navigate to={home} replace />

  async function submit(e: FormEvent) {
    e.preventDefault()
    setError('')
    setBusy(true)
    try {
      const t = await login(username.trim(), password)
      if (t) { setTicket(t); setCode(''); setRecovery(false) } else navigate(home)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Sign in failed')
    } finally {
      setBusy(false)
    }
  }

  async function submitCode(e: FormEvent) {
    e.preventDefault()
    if (!ticket) return
    setError('')
    setBusy(true)
    try {
      await loginCode(ticket, code.trim())
      navigate(home)
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Sign in failed'
      setError(msg)
      if (/start again/i.test(msg)) { setTicket(null); setPassword('') }
    } finally {
      setBusy(false)
    }
  }

  function backToPassword() {
    setTicket(null); setCode(''); setError(''); setPassword('')
  }

  async function watchAsGuest() {
    setError('')
    setBusy(true)
    try {
      await guestLogin()
      navigate(home)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not start a guest session')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="min-h-[100dvh] flex items-center justify-center px-4 pt-safe pb-safe">
      <button onClick={toggle} className="fixed top-4 right-4 icon-btn" aria-label="Toggle theme">
        {theme === 'dark' ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
      </button>
      <div className="w-full max-w-sm">
        <div className="flex justify-center mb-8"><Logo large /></div>
        {ticket ? (
        <form className="card p-6 space-y-4" onSubmit={submitCode} data-testid="code-step">
          <h1 className="font-semibold">Two-factor sign-in</h1>
          <p className="text-sm text-muted">
            {recovery ? 'Enter one of your recovery codes. Each works once.' : 'Enter the 6-digit code from your authenticator app.'}
          </p>
          <div>
            <label className="label" htmlFor="code">{recovery ? 'Recovery code' : 'Code'}</label>
            {recovery ? (
              <input id="code" className="input font-mono" autoComplete="off" autoCapitalize="none" autoCorrect="off" spellCheck={false} autoFocus value={code} onChange={(e) => setCode(e.target.value)} placeholder="xxxxx-xxxxx" required />
            ) : (
              <input id="code" className="input font-mono tracking-widest text-center text-lg" inputMode="numeric" pattern="[0-9 ]*" autoComplete="one-time-code" maxLength={7} autoFocus value={code} onChange={(e) => setCode(e.target.value)} placeholder="123456" required />
            )}
          </div>
          {error && <div className="text-sm text-danger bg-danger/10 border border-danger/30 rounded-md px-3 py-2">{error}</div>}
          <button className="btn-primary w-full py-2.5" disabled={busy}>{busy ? 'Checking…' : 'Verify'}</button>
          <div className="flex items-center justify-between text-sm">
            <button type="button" className="text-accent hover:underline" onClick={() => { setRecovery(!recovery); setCode(''); setError('') }}>
              {recovery ? 'Use an authenticator code' : 'Use a recovery code'}
            </button>
            <button type="button" className="text-muted hover:underline" onClick={backToPassword}>Back</button>
          </div>
        </form>
        ) : (
        <form className="card p-6 space-y-4" onSubmit={submit}>
          <h1 className="font-semibold">Sign in</h1>
          {sso && (
            <div className="space-y-3">
              <a
                className="btn-primary w-full py-2.5 justify-center"
                data-testid="sso-button"
                href={withBase(`/api/auth/oidc/login${ch ? `?ch=${encodeURIComponent(ch)}` : ''}`)}
              >
                <KeyRound className="w-4 h-4" /> Sign in with {sso.label}
              </a>
              {error && sso.hide_password && <div className="text-sm text-danger bg-danger/10 border border-danger/30 rounded-md px-3 py-2">{error}</div>}
              {!sso.hide_password && <div className="text-xs text-muted text-center">or use your TunerDeck password</div>}
            </div>
          )}
          {(!sso || !sso.hide_password) && (<>
          {defaults && (
            <div className="rounded-md border border-accent/40 bg-accent/10 p-3 text-sm space-y-2">
              <div className="flex items-center gap-2 font-medium">
                <KeyRound className="w-4 h-4 text-accent" /> First time here? Use the default login:
              </div>
              <div className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
                <span className="text-muted">Username</span>
                <code className="font-mono font-semibold" data-testid="default-username">{defaults.username}</code>
                <span className="text-muted">Password</span>
                <code className="font-mono font-semibold" data-testid="default-password">{defaults.password}</code>
              </div>
              <button
                type="button"
                className="btn-ghost w-full py-1.5"
                onClick={() => { setUsername(defaults.username); setPassword(defaults.password) }}
              >
                Fill in for me
              </button>
              <div className="text-xs text-muted">You'll choose your own password right after signing in.</div>
            </div>
          )}
          <div>
            <label className="label" htmlFor="username">Username</label>
            <input id="username" className="input" autoComplete="username" autoCapitalize="none" autoCorrect="off" autoFocus value={username} onChange={(e) => setUsername(e.target.value)} required />
          </div>
          <div>
            <label className="label" htmlFor="password">Password</label>
            <input id="password" type="password" className="input" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
          </div>
          {error && <div className="text-sm text-danger bg-danger/10 border border-danger/30 rounded-md px-3 py-2">{error}</div>}
          <button className="btn-primary w-full py-2.5" disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</button>
          </>)}
        </form>
        )}
        {guestAccess && !ticket && (
          <div className="mt-4 text-center space-y-1">
            <button type="button" className="btn-ghost w-full py-2.5" disabled={busy} onClick={watchAsGuest}>
              <Eye className="w-4 h-4" /> Watch as guest
            </button>
            <div className="text-xs text-muted">No account needed. Guests can watch, but not change anything else.</div>
          </div>
        )}
      </div>
    </div>
  )
}
