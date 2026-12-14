import { useRef, useState } from 'react'
import { Download, Upload } from 'lucide-react'
import { withBase } from '../base'
import { api, ConfigImportResult, ConfigPreview } from '../api'

const fmt = (v: unknown) => (Array.isArray(v) ? v.join(', ') || '(none)' : v === '' || v == null ? '(empty)' : String(v))
const list = (names: string[]) => (names.length ? names.join(', ') : 'none')

/** Settings -> Backup: export settings and users as JSON, import them from a file. */
export function ConfigTransfer() {
  const [hashes, setHashes] = useState(false)
  const [data, setData] = useState<unknown>(null)
  const [fileName, setFileName] = useState('')
  const [mode, setMode] = useState<'merge' | 'replace'>('merge')
  const [overwrite, setOverwrite] = useState(false)
  const [preview, setPreview] = useState<ConfigPreview | null>(null)
  const [result, setResult] = useState<ConfigImportResult | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const input = useRef<HTMLInputElement>(null)

  async function look(d: unknown, m: string, o: boolean) {
    setError('')
    try {
      setPreview(await api.configImportPreview(d, m, o))
    } catch (e) {
      setPreview(null)
      setError(e instanceof Error ? e.message : 'Failed')
    }
  }

  async function pick(file: File | undefined) {
    setResult(null)
    setPreview(null)
    setData(null)
    if (!file) return
    setFileName(file.name)
    try {
      const d = JSON.parse(await file.text())
      setData(d)
      await look(d, mode, overwrite)
    } catch {
      setError('That file is not valid JSON.')
    }
  }

  async function apply() {
    setBusy(true)
    setError('')
    try {
      setResult(await api.configImport(data, mode, overwrite))
      setPreview(null)
      setData(null)
      setFileName('')
      if (input.current) input.current.value = ''
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed')
    }
    setBusy(false)
  }

  return (
    <div className="space-y-4" data-testid="config-transfer">
      <div className="space-y-2">
        <div className="text-sm font-medium">Export settings and users</div>
        <p className="text-sm text-muted">
          A JSON file with your settings (devices, guest access, sign-in settings) and users (role, favorites, preferences, single sign-on links).
          It never contains the sign-in secret, playlist links, the single sign-on client secret or two-factor data, so two-factor must be
          set up again after an import.
        </p>
        <label className="flex items-start gap-2 text-sm">
          <input type="checkbox" className="mt-1" checked={hashes} onChange={(e) => setHashes(e.target.checked)} />
          <span>
            Include password hashes
            {hashes && <span className="block text-warning text-xs">Hashes are sensitive: anyone with the file can try to crack the passwords. Keep it private.</span>}
            {!hashes && <span className="block text-muted text-xs">Without them, imported users get a one-time password.</span>}
          </span>
        </label>
        <a className="btn-ghost inline-flex items-center gap-2" href={withBase(`/api/system/config/export?include_password_hashes=${hashes}`)} download>
          <Download className="w-4 h-4" /> Export settings and users
        </a>
      </div>

      <div className="space-y-2">
        <div className="text-sm font-medium">Import</div>
        <input ref={input} type="file" accept="application/json,.json" aria-label="Config file" className="block text-sm max-w-full text-muted file:mr-3 file:rounded-lg file:border file:border-surface-4 file:bg-surface-2 file:px-3 file:py-1.5 file:text-sm file:font-medium hover:file:bg-surface-3 file:cursor-pointer" onChange={(e) => pick(e.target.files?.[0])} />
        {data !== null && (
          <div className="space-y-2 text-sm">
            <div className="flex flex-wrap gap-4">
              <label className="flex items-center gap-2">
                <input type="radio" name="cfg-mode" checked={mode === 'merge'} onChange={() => { setMode('merge'); look(data, 'merge', overwrite) }} /> Merge
              </label>
              <label className="flex items-center gap-2">
                <input type="radio" name="cfg-mode" checked={mode === 'replace'} onChange={() => { setMode('replace'); look(data, 'replace', overwrite) }} /> Replace
              </label>
            </div>
            <p className="text-muted text-xs">
              {mode === 'merge'
                ? 'Merge adds missing users and updates settings. Existing users stay as they are.'
                : 'Replace also removes users that are not in the file (never you, and never the last admin) and updates matching users.'}
            </p>
            {mode === 'merge' && (
              <label className="flex items-center gap-2">
                <input type="checkbox" checked={overwrite} onChange={(e) => { setOverwrite(e.target.checked); look(data, mode, e.target.checked) }} /> Overwrite matching users
              </label>
            )}
          </div>
        )}
        {preview && (
          <div className="rounded-lg bg-surface-2 p-3 text-sm space-y-2" data-testid="config-preview">
            <div className="text-xs text-muted">{fileName}</div>
            {preview.warnings.map((w) => <div key={w} className="text-warning">{w}</div>)}
            <div>Users to add: {list(preview.users.add)}</div>
            <div>Users to update: {list(preview.users.update)}</div>
            <div className={preview.users.remove.length ? 'text-danger' : ''}>Users to remove: {list(preview.users.remove)}</div>
            {preview.users.keep.length > 0 && <div className="text-muted">Left unchanged: {list(preview.users.keep)}</div>}
            {preview.users.protected.length > 0 && <div className="text-muted">Kept as they are: {list(preview.users.protected)}</div>}
            {preview.users.new_without_password.length > 0 && (
              <div className="text-muted">No password hash in the file: {list(preview.users.new_without_password)} {preview.users.new_without_password.length === 1 ? 'gets' : 'get'} a one-time password you will see once.</div>
            )}
            <div>
              Settings that change:{' '}
              {preview.settings.change.length ? (
                <ul className="list-disc pl-5">
                  {preview.settings.change.map((c) => <li key={c.key} className="break-words">{c.key}: {fmt(c.from)} → {fmt(c.to)}</li>)}
                </ul>
              ) : 'none'}
            </div>
            {preview.settings.skipped.length > 0 && (
              <div className="text-muted">Skipped (set by environment variables): {preview.settings.skipped.map((s) => s.key).join(', ')}</div>
            )}
            <p className="text-xs text-muted">A backup is saved automatically before anything changes.</p>
            <button className="btn-primary inline-flex items-center gap-2" disabled={busy || !preview.can_apply} onClick={apply}>
              <Upload className="w-4 h-4" /> {busy ? 'Importing…' : `Apply ${mode}`}
            </button>
          </div>
        )}
        {error && <div className="text-danger text-sm">{error}</div>}
        {result && (
          <div className="rounded-lg bg-surface-2 p-3 text-sm space-y-2" data-testid="config-result">
            <div className="text-success">
              Imported: {result.added.length} added, {result.updated.length} updated, {result.removed.length} removed, {result.settings_changed.length} settings changed.
            </div>
            {result.backup && <div className="text-xs text-muted">Backup saved as {result.backup} in the backups folder.</div>}
            {result.new_passwords.length > 0 && (
              <div>
                <div className="font-medium">One-time passwords (shown only now; each person must change theirs at first sign-in)</div>
                <ul className="font-mono text-xs">
                  {result.new_passwords.map((p) => <li key={p.username}>{p.username}: {p.password}</li>)}
                </ul>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  )
}
