import { useEffect, useState } from 'react'
import { Loader2 } from 'lucide-react'
import { api, OidcSettings } from '../api'
import { CopyField } from './CopyField'

const ENV_NAME: Record<string, string> = {
  issuer: 'OIDC_ISSUER',
  client_id: 'OIDC_CLIENT_ID',
  client_secret: 'OIDC_CLIENT_SECRET',
  scopes: 'OIDC_SCOPES',
  button_label: 'OIDC_BUTTON_LABEL',
  auto_create: 'OIDC_AUTO_CREATE',
  default_role: 'OIDC_DEFAULT_ROLE',
  admin_groups: 'OIDC_ADMIN_GROUPS',
  allowed_groups: 'OIDC_ALLOWED_GROUPS',
  username_claim: 'OIDC_USERNAME_CLAIM',
  groups_claim: 'OIDC_GROUPS_CLAIM',
}

type Draft = Omit<OidcSettings, 'client_secret_set' | 'locked' | 'enabled' | 'redirect_uri' | 'can_hide_password' | 'local_login'> & { client_secret: string }

/** Settings → Sign-in (admins): single sign-on with an OpenID Connect provider. */
export function SignInSection() {
  const [s, setS] = useState<OidcSettings | null>(null)
  const [d, setD] = useState<Draft | null>(null)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState('')
  const [error, setError] = useState('')

  function load(o: OidcSettings) {
    setS(o)
    const { client_secret_set, locked, enabled, redirect_uri, can_hide_password, local_login, ...rest } = o
    void client_secret_set; void locked; void enabled; void redirect_uri; void can_hide_password; void local_login
    setD({ ...rest, client_secret: '' })
  }
  useEffect(() => { api.oidcSettings().then(load).catch((e) => setError(e instanceof Error ? e.message : 'Could not load')) }, [])

  if (!s || !d) return <section><h2 className="section-title">Sign-in</h2><div className="card p-4">{error ? <div className="text-sm text-danger">{error}</div> : <Loader2 className="w-5 h-5 animate-spin text-muted" />}</div></section>

  const locked = (k: string) => s.locked.includes(k)
  const set = <K extends keyof Draft>(k: K, v: Draft[K]) => setD({ ...d, [k]: v })
  const note = (k: string) => locked(k) && <span className="text-xs text-muted"> (set by {ENV_NAME[k]})</span>

  async function save() {
    if (!d) return
    setBusy(true); setError(''); setMsg('')
    try {
      const body: Record<string, unknown> = { ...d }
      for (const k of s ? s.locked : []) delete body[k]
      load(await api.saveOidcSettings(body))
      setMsg('Saved')
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not save')
    } finally {
      setBusy(false)
    }
  }

  const text = (k: 'issuer' | 'client_id' | 'scopes' | 'button_label' | 'username_claim' | 'groups_claim', label: string, hint?: string, ph?: string) => (
    <div>
      <label className="label" htmlFor={`oidc-${k}`}>{label}{note(k)}</label>
      <input id={`oidc-${k}`} className="input" value={d[k]} placeholder={ph} disabled={locked(k)} autoCapitalize="none" autoCorrect="off" spellCheck={false} onChange={(e) => set(k, e.target.value)} />
      {hint && <p className="text-xs text-muted mt-1">{hint}</p>}
    </div>
  )

  return (
    <section>
      <h2 className="section-title">Sign-in</h2>
      <div className="card p-4 space-y-4">
        <p className="text-sm text-muted">
          Let people sign in with your own login provider (Authentik, Keycloak, Authelia, Pocket ID, Google, Microsoft…). Password sign-in keeps working unless you hide it below.
        </p>
        <div>
          <div className="label">Redirect URI to register at your provider</div>
          <CopyField value={s.redirect_uri} />
          <p className="text-xs text-muted mt-1">It is built from PUBLIC_URL, or from the address you are using now. Register exactly this.</p>
        </div>
        {text('issuer', 'Issuer URL', 'The provider’s address, for example https://auth.example.com/application/o/tunerdeck/', 'https://auth.example.com')}
        {text('client_id', 'Client ID')}
        <div>
          <label className="label" htmlFor="oidc-secret">Client secret{note('client_secret')}</label>
          <input id="oidc-secret" type="password" className="input" autoComplete="new-password" value={d.client_secret} disabled={locked('client_secret')}
            placeholder={s.client_secret_set ? 'Saved. Type a new one to replace it' : ''} onChange={(e) => set('client_secret', e.target.value)} />
          <p className="text-xs text-muted mt-1">Write-only: TunerDeck never shows it again.</p>
        </div>
        {text('button_label', 'Button name', 'The sign-in page shows “Sign in with …”.', 'SSO')}
        {text('scopes', 'Scopes')}
        {text('username_claim', 'Username claim')}
        {text('groups_claim', 'Groups claim')}
        <div>
          <label className="label" htmlFor="oidc-allowed">Allowed groups{note('allowed_groups')}</label>
          <input id="oidc-allowed" className="input" value={d.allowed_groups} disabled={locked('allowed_groups')} placeholder="tv-users, family" onChange={(e) => set('allowed_groups', e.target.value)} />
          <p className="text-xs text-muted mt-1">Only members of one of these groups may sign in. Empty = everyone the provider lets in.</p>
        </div>
        <div>
          <label className="label" htmlFor="oidc-admin">Admin groups{note('admin_groups')}</label>
          <input id="oidc-admin" className="input" value={d.admin_groups} disabled={locked('admin_groups')} placeholder="tv-admins" onChange={(e) => set('admin_groups', e.target.value)} />
          <p className="text-xs text-muted mt-1">Members become admins at every sign-in; everyone else gets the default role. The last admin is never demoted. Empty = roles are only changed here, under Users.</p>
        </div>
        <div>
          <label className="label" htmlFor="oidc-role">Default role{note('default_role')}</label>
          <select id="oidc-role" className="input w-40" value={d.default_role} disabled={locked('default_role')} onChange={(e) => set('default_role', e.target.value)}>
            <option value="viewer">Viewer</option>
            <option value="admin">Admin</option>
          </select>
        </div>
        <label className="flex items-start gap-3 text-sm">
          <input type="checkbox" role="switch" className="mt-1" aria-label="Create accounts automatically" checked={d.auto_create} disabled={locked('auto_create')} onChange={(e) => set('auto_create', e.target.checked)} />
          <span><span className="font-medium">Create accounts automatically</span>{note('auto_create')}
            <span className="block text-xs text-muted">A person who signs in for the first time gets a new account. Off: they are told to ask you.</span></span>
        </label>
        <label className="flex items-start gap-3 text-sm">
          <input type="checkbox" role="switch" className="mt-1" aria-label="Link existing users by username" checked={d.link_users} onChange={(e) => set('link_users', e.target.checked)} />
          <span><span className="font-medium">Link existing users by username</span>
            <span className="block text-xs text-muted">A first sign-in whose username matches an existing TunerDeck account signs in to that account. Only turn this on if your provider checks usernames.</span></span>
        </label>
        <label className="flex items-start gap-3 text-sm">
          <input type="checkbox" role="switch" className="mt-1" aria-label="Hide password sign-in" checked={d.hide_password} onChange={(e) => set('hide_password', e.target.checked)} />
          <span><span className="font-medium">Hide password sign-in</span>
            <span className="block text-xs text-muted">
              Takes effect only while at least one admin has signed in with your provider{s.can_hide_password ? ' (one has)' : ' (none has yet)'}.
              Setting <code className="font-mono">LOCAL_LOGIN=true</code> on the server always shows the password form{s.local_login ? ' (it is set now)' : ''}.
            </span></span>
        </label>
        {error && <div className="text-sm text-danger">{error}</div>}
        {msg && <div className="text-sm text-success">{msg}</div>}
        <button className="btn-primary" disabled={busy} onClick={save}>{busy ? 'Saving…' : 'Save'}</button>
      </div>
    </section>
  )
}
