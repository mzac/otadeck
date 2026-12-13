import { useState } from 'react'
import { ArrowUpCircle, Check, CheckCircle2, ClipboardCopy, ExternalLink, Loader2 } from 'lucide-react'
import { api, DeviceInfo } from '../api'
import { useAuth } from '../store/auth'
import { useTv } from '../store/tv'

const REPO_URL = 'https://github.com/mzac/tunerdeck'

/** Clipboard write with the CopyField fallback (select + execCommand) for plain-HTTP origins. */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch { /* fall through */ }
  const ta = document.createElement('textarea')
  ta.value = text
  ta.readOnly = true
  ta.className = 'fixed -left-[9999px] w-px h-px opacity-0'
  document.body.appendChild(ta)
  ta.focus()
  ta.select()
  ta.setSelectionRange(0, text.length)
  let ok = false
  try { ok = document.execCommand('copy') } catch { ok = false }
  ta.remove()
  return ok
}

const yn = (v: unknown) => (v ? 'yes' : 'no')

function diagnosticsMarkdown(d: Record<string, any>): string {
  const list: Record<string, any>[] = d.devices?.length ? d.devices : d.device?.configured ? [d.device] : []
  const describe = (dev: Record<string, any>) =>
    dev.online
      ? `online, ${dev.ModelNumber ?? '?'} fw ${dev.FirmwareVersion ?? '?'}, ${dev.TunerCount ?? '?'} tuners`
      : `offline${dev.error ? ` (${dev.error})` : ''}`
  const device = list.length === 0 ? 'not configured' : list.length === 1 ? describe(list[0]) : list.map((x, i) => `\n  - #${i + 1}: ${describe(x)}`).join('')
  return [
    '### TunerDeck diagnostics',
    `- Version: ${d.version}`,
    `- ffmpeg: ${d.ffmpeg?.found ? d.ffmpeg.version ?? 'found' : 'not found'}`,
    `- Data dir writable: ${yn(d.data_dir_writable)}`,
    `- HLS dir writable: ${yn(d.hls_dir_writable)}`,
    `- ${list.length > 1 ? 'Devices' : 'Device'}: ${device}`,
    `- Guide: ${d.guide?.available ? 'available' : `unavailable (${d.guide?.reason ?? 'unknown'})`}`,
    `- Streams: ${d.streams?.active}/${d.streams?.limit}`,
    `- Settings locked by env: ${(d.locked ?? []).join(', ') || 'none'}`,
    `- PUBLIC_URL set: ${yn(d.public_url_set)}`,
    `- COOKIE_SECURE: ${yn(d.cookie_secure)}`,
    `- Browser: ${navigator.userAgent}`,
  ].join('\n')
}

/** TunerDeck version + GitHub release check, and HDHomeRun firmware status. */
export function UpdatesSection() {
  const user = useAuth((s) => s.user)
  const { version, device, load, loadVersion } = useTv()
  const [installing, setInstalling] = useState<string | null>(null)
  const [message, setMessage] = useState('')
  const [diag, setDiag] = useState<'idle' | 'busy' | 'copied' | 'failed'>('idle')

  async function copyDiagnostics() {
    setDiag('busy')
    try {
      const ok = await copyText(diagnosticsMarkdown(await api.diagnostics()))
      setDiag(ok ? 'copied' : 'failed')
    } catch {
      setDiag('failed')
    }
    window.setTimeout(() => setDiag('idle'), 2000)
  }

  async function install(dev: DeviceInfo) {
    if (!window.confirm(
      `Install HDHomeRun firmware ${dev.firmware_update} on ${dev.FriendlyName ?? dev.name}?\n\nThe tuner reboots. Every stream from it stops for about a minute, including on TVs and other apps.`,
    )) return
    setInstalling(dev.id)
    setMessage('')
    try {
      await api.installFirmware(dev.id)
      setMessage('Installing… the HDHomeRun is rebooting. This page updates in about a minute.')
      window.setTimeout(() => { load(); setInstalling(null) }, 60_000)
    } catch (e) {
      setMessage(e instanceof Error ? e.message : 'Install failed')
      setInstalling(null)
    }
  }

  const onlineDevices = (device?.devices ?? []).filter((x) => x.online)
  return (
    <section id="updates">
      <h2 className="section-title">Updates</h2>
      <div className="card divide-y divide-surface-4">
        {/* TunerDeck */}
        <div className="p-4 flex flex-wrap items-start gap-3">
          <div className="flex-1 min-w-[12rem]">
            <div className="font-medium">TunerDeck</div>
            <div className="text-sm text-muted">Running <span className="font-mono text-gray-200">{version?.version ?? '…'}</span></div>
          </div>
          {!version ? (
            <Loader2 className="w-4 h-4 animate-spin text-muted" />
          ) : version.update_available && version.latest ? (
            <div className="text-sm space-y-1 sm:text-right">
              <div className="flex items-center gap-1.5 text-warning font-medium sm:justify-end">
                <ArrowUpCircle className="w-4 h-4" /> {version.latest.version} is available
              </div>
              <a className="inline-flex items-center gap-1 text-accent hover:underline" href={version.latest.url ?? `${REPO_URL}/releases`} target="_blank" rel="noreferrer">
                What's new <ExternalLink className="w-3.5 h-3.5" />
              </a>
              {user?.is_admin && (
                <div className="text-xs text-muted">Update: <code className="font-mono">docker compose pull &amp;&amp; docker compose up -d</code></div>
              )}
            </div>
          ) : version.latest && !version.release_build ? (
            <div className="text-xs text-muted sm:text-right">Development build · latest release is {version.latest.version}</div>
          ) : version.latest ? (
            <div className="flex items-center gap-1.5 text-sm text-success"><CheckCircle2 className="w-4 h-4" /> Up to date</div>
          ) : (
            <div className="text-xs text-muted max-w-xs sm:text-right">
              {version.check_enabled ? "Couldn't check GitHub for new releases right now." : 'Release check is turned off (UPDATE_CHECK=false).'}{' '}
              <a className="text-accent hover:underline" href={`${REPO_URL}/releases`} target="_blank" rel="noreferrer">See releases</a>
            </div>
          )}
        </div>

        {/* HDHomeRun firmware, one row per device (admins) */}
        {user?.is_admin && onlineDevices.map((dev) => {
          const fw = dev.firmware_update
          return (
            <div key={dev.id} className="p-4 flex flex-wrap items-start gap-3">
              <div className="flex-1 min-w-[12rem]">
                <div className="font-medium">HDHomeRun firmware</div>
                <div className="text-sm text-muted">
                  {dev.FriendlyName ?? dev.name} · running <span className="font-mono text-gray-200">{dev.FirmwareVersion ?? '?'}</span>
                </div>
              </div>
              {fw ? (
                <div className="text-sm space-y-2 sm:text-right">
                  <div className="flex items-center gap-1.5 text-warning font-medium sm:justify-end">
                    <ArrowUpCircle className="w-4 h-4" /> {fw === 'available' ? 'An update' : fw} is ready to install
                  </div>
                  <div className="flex flex-wrap gap-2 sm:justify-end">
                    <button className="btn-primary py-1.5" disabled={installing !== null} onClick={() => install(dev)}>
                      {installing === dev.id && <Loader2 className="w-4 h-4 animate-spin" />} Install and reboot
                    </button>
                    {dev.BaseURL && (
                      <a className="btn-ghost py-1.5" href={dev.BaseURL} target="_blank" rel="noreferrer">
                        Device page <ExternalLink className="w-3.5 h-3.5" />
                      </a>
                    )}
                  </div>
                </div>
              ) : (
                <div className="flex items-center gap-1.5 text-sm text-success"><CheckCircle2 className="w-4 h-4" /> Up to date</div>
              )}
            </div>
          )
        })}
        {user?.is_admin && message && <div className="p-4 text-sm text-muted">{message}</div>}
      </div>
      {user?.is_admin && (
        <div className="mt-2 flex flex-wrap items-center gap-3">
          <button className="text-xs text-muted hover:text-gray-200" onClick={() => { loadVersion(); load() }}>Check again</button>
          <button type="button" className="btn-ghost px-2 py-1 text-xs" disabled={diag === 'busy'} onClick={copyDiagnostics}>
            {diag === 'copied' ? <Check className="w-3.5 h-3.5 text-success" /> : <ClipboardCopy className="w-3.5 h-3.5" />}
            {diag === 'copied' ? 'Copied' : diag === 'failed' ? "Couldn't copy" : 'Copy diagnostics'}
          </button>
        </div>
      )}
    </section>
  )
}
