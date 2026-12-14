import { FormEvent, useEffect, useRef, useState } from 'react'
import { Check, Copy, Download, ShieldCheck } from 'lucide-react'
import { api, TwoFactorSetup } from '../api'
import { useAuth } from '../store/auth'
import { copyText } from './Updates'
import { useDialog } from '../lib/dialog'

/** Shows the 10 recovery codes once, with copy and download. */
function RecoveryCodes({ codes, onDone }: { codes: string[]; onDone: () => void }) {
  const [copied, setCopied] = useState(false)
  const text = codes.join('\n')
  function download() {
    const url = URL.createObjectURL(new Blob([`TunerDeck recovery codes\nEach code works once.\n\n${text}\n`], { type: 'text/plain' }))
    const a = document.createElement('a')
    a.href = url
    a.download = 'tunerdeck-recovery-codes.txt'
    a.click()
    URL.revokeObjectURL(url)
  }
  return (
    <div className="space-y-3" data-testid="recovery-codes">
      <p className="text-sm">Save these recovery codes somewhere safe. Each one works once if you lose your phone. They won't be shown again.</p>
      <ul className="grid grid-cols-2 gap-1 font-mono text-sm bg-surface-2 rounded-md p-3">
        {codes.map((c) => <li key={c} data-testid="recovery-code">{c}</li>)}
      </ul>
      <div className="flex flex-wrap gap-2">
        <button type="button" className="btn-ghost" onClick={async () => { if (await copyText(text)) { setCopied(true); window.setTimeout(() => setCopied(false), 1500) } }}>
          {copied ? <Check className="w-4 h-4" /> : <Copy className="w-4 h-4" />} {copied ? 'Copied' : 'Copy'}
        </button>
        <button type="button" className="btn-ghost" onClick={download}><Download className="w-4 h-4" /> Download</button>
        <button type="button" className="btn-primary ml-auto" onClick={onDone}>I've saved them</button>
      </div>
    </div>
  )
}

/** Scan the QR code (or type the secret), confirm with a code, then save the recovery codes. */
export function TwoFactorSetupFlow({ onDone, onCancel }: { onDone: () => void; onCancel?: () => void }) {
  const [setup, setSetup] = useState<TwoFactorSetup | null>(null)
  const [code, setCode] = useState('')
  const [codes, setCodes] = useState<string[] | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    api.twoFactorSetup().then(setSetup).catch((e) => setError(e instanceof Error ? e.message : 'Failed'))
  }, [])

  async function confirm(e: FormEvent) {
    e.preventDefault()
    setError('')
    setBusy(true)
    try {
      setCodes((await api.twoFactorEnable(code.trim())).recovery_codes)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed')
    } finally {
      setBusy(false)
    }
  }

  if (codes) return <RecoveryCodes codes={codes} onDone={onDone} />
  return (
    <form className="space-y-3" onSubmit={confirm}>
      <p className="text-sm">Scan this with an authenticator app (Google Authenticator, Authy, 1Password, Aegis…).</p>
      {setup && (
        <div className="flex flex-col items-center gap-2">
          <img src={`data:image/svg+xml;utf8,${encodeURIComponent(setup.qr_svg)}`} alt="QR code for your authenticator app" className="w-44 h-44 rounded-md bg-white" data-testid="totp-qr" />
          <div className="text-xs text-muted text-center">Can't scan? Enter this key by hand:</div>
          <code className="font-mono text-sm break-all text-center select-all" data-testid="totp-secret">{setup.secret}</code>
        </div>
      )}
      <div>
        <label className="label" htmlFor="totp-confirm">Code from the app</label>
        <input id="totp-confirm" className="input font-mono tracking-widest" inputMode="numeric" pattern="[0-9 ]*" autoComplete="one-time-code" maxLength={7} value={code} onChange={(e) => setCode(e.target.value)} placeholder="123456" required />
      </div>
      {error && <div className="text-sm text-danger">{error}</div>}
      <div className="flex gap-2 justify-end">
        {onCancel && <button type="button" className="btn-ghost" onClick={onCancel}>Cancel</button>}
        <button className="btn-primary" disabled={busy || !setup}>{busy ? 'Checking…' : 'Turn on'}</button>
      </div>
    </form>
  )
}

/** Account → Two-factor sign-in. */
export function TwoFactorPanel() {
  const { user, setUser } = useAuth()
  const [status, setStatus] = useState<{ enabled: boolean; recovery_codes_left: number; required: boolean } | null>(null)
  const [mode, setMode] = useState<'idle' | 'setup' | 'disable' | 'regen'>('idle')
  const [password, setPassword] = useState('')
  const [code, setCode] = useState('')
  const [codes, setCodes] = useState<string[] | null>(null)
  const [error, setError] = useState('')

  const refresh = () => api.twoFactorStatus().then((s) => { setStatus(s); if (user) setUser({ ...user, two_factor: s.enabled }) }).catch(() => {})
  useEffect(() => { refresh() }, [])  // eslint-disable-line react-hooks/exhaustive-deps
  if (!status) return null

  const reset = () => { setMode('idle'); setPassword(''); setCode(''); setError('') }
  async function disable(e: FormEvent) {
    e.preventDefault()
    setError('')
    try { await api.twoFactorDisable(password, code.trim()); reset(); await refresh() } catch (err) { setError(err instanceof Error ? err.message : 'Failed') }
  }
  async function regen(e: FormEvent) {
    e.preventDefault()
    setError('')
    try { setCodes((await api.twoFactorRecoveryCodes(code.trim())).recovery_codes); reset(); await refresh() } catch (err) { setError(err instanceof Error ? err.message : 'Failed') }
  }

  return (
    <div className="border-t border-surface-4 pt-4 space-y-3" data-testid="two-factor">
      <div className="flex flex-wrap items-center gap-3">
        <ShieldCheck className={`w-5 h-5 ${status.enabled ? 'text-accent' : 'text-muted'}`} />
        <div className="flex-1 min-w-0">
          <div className="font-medium">Two-factor sign-in</div>
          <div className="text-xs text-muted">
            {status.enabled ? `On. ${status.recovery_codes_left} recovery codes left.` : 'Off. Add a code from an authenticator app to your password.'}
          </div>
        </div>
        {mode === 'idle' && !codes && (status.enabled ? (
          <>
            <button className="btn-ghost" onClick={() => setMode('regen')}>New recovery codes</button>
            <button className="btn-ghost" onClick={() => setMode('disable')}>Turn off</button>
          </>
        ) : (
          <button className="btn-primary" onClick={() => setMode('setup')}>Turn on</button>
        ))}
      </div>
      {mode === 'setup' && <TwoFactorSetupFlow onCancel={reset} onDone={() => { reset(); refresh() }} />}
      {codes && <RecoveryCodes codes={codes} onDone={() => setCodes(null)} />}
      {(mode === 'disable' || mode === 'regen') && (
        <form className="space-y-3" onSubmit={mode === 'disable' ? disable : regen}>
          {mode === 'disable' && (
            <div>
              <label className="label" htmlFor="tf-pw">Password</label>
              <input id="tf-pw" type="password" className="input" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
            </div>
          )}
          <div>
            <label className="label" htmlFor="tf-code">Current code from the app</label>
            <input id="tf-code" className="input font-mono tracking-widest" inputMode="numeric" pattern="[0-9 ]*" autoComplete="one-time-code" maxLength={7} value={code} onChange={(e) => setCode(e.target.value)} required />
          </div>
          {error && <div className="text-sm text-danger">{error}</div>}
          <div className="flex gap-2 justify-end">
            <button type="button" className="btn-ghost" onClick={reset}>Cancel</button>
            <button className="btn-primary">{mode === 'disable' ? 'Turn off' : 'Make new codes'}</button>
          </div>
        </form>
      )}
    </div>
  )
}

/** Blocks the app for an admin who must set up two-factor (the "Require two-factor for admins" setting). */
export function ForcedTwoFactorSetup() {
  const { user, setUser, logout } = useAuth()
  const box = useRef<HTMLDivElement>(null)
  useDialog(box, { lockScroll: true, trap: true })
  return (
    <div className="fixed inset-0 z-[60] bg-black/60 flex items-center justify-center p-4 overflow-y-auto">
      <div ref={box} role="dialog" aria-modal="true" aria-labelledby="forced-2fa-title" className="card p-5 w-full max-w-sm space-y-4 max-h-full overflow-y-auto" data-testid="forced-2fa">
        <div className="flex items-center gap-2">
          <ShieldCheck className="w-5 h-5 text-accent" />
          <h2 id="forced-2fa-title" className="font-semibold">Set up two-factor sign-in</h2>
        </div>
        <p className="text-sm text-muted">This server requires admins to use two-factor sign-in. Set it up to continue.</p>
        <TwoFactorSetupFlow onDone={() => user && setUser({ ...user, two_factor: true, two_factor_setup_required: false })} />
        <button className="text-xs text-muted hover:underline" onClick={logout}>Sign out instead</button>
      </div>
    </div>
  )
}
