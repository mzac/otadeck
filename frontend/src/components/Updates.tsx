import { useState } from 'react'
import { ArrowUpCircle, CheckCircle2, ExternalLink, Loader2 } from 'lucide-react'
import { api } from '../api'
import { useAuth } from '../store/auth'
import { useTv } from '../store/tv'

const REPO_URL = 'https://github.com/mzac/tunerdeck'

/** TunerDeck version + GitHub release check, and HDHomeRun firmware status. */
export function UpdatesSection() {
  const user = useAuth((s) => s.user)
  const { version, device, load, loadVersion } = useTv()
  const [installing, setInstalling] = useState(false)
  const [message, setMessage] = useState('')

  async function install() {
    if (!window.confirm(
      `Install HDHomeRun firmware ${device?.firmware_update}?\n\nThe tuner reboots. Every stream stops for about a minute, including on TVs and other apps.`,
    )) return
    setInstalling(true)
    setMessage('')
    try {
      await api.installFirmware()
      setMessage('Installing… the HDHomeRun is rebooting. This page updates in about a minute.')
      window.setTimeout(() => { load(); setInstalling(false) }, 60_000)
    } catch (e) {
      setMessage(e instanceof Error ? e.message : 'Install failed')
      setInstalling(false)
    }
  }

  const fw = device?.firmware_update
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

        {/* HDHomeRun firmware (admins) */}
        {user?.is_admin && device?.online && (
          <div className="p-4 flex flex-wrap items-start gap-3">
            <div className="flex-1 min-w-[12rem]">
              <div className="font-medium">HDHomeRun firmware</div>
              <div className="text-sm text-muted">
                {device.FriendlyName} · running <span className="font-mono text-gray-200">{device.FirmwareVersion ?? '?'}</span>
              </div>
            </div>
            {fw ? (
              <div className="text-sm space-y-2 sm:text-right">
                <div className="flex items-center gap-1.5 text-warning font-medium sm:justify-end">
                  <ArrowUpCircle className="w-4 h-4" /> {fw === 'available' ? 'An update' : fw} is ready to install
                </div>
                <div className="flex flex-wrap gap-2 sm:justify-end">
                  <button className="btn-primary py-1.5" disabled={installing} onClick={install}>
                    {installing && <Loader2 className="w-4 h-4 animate-spin" />} Install and reboot
                  </button>
                  {device.BaseURL && (
                    <a className="btn-ghost py-1.5" href={device.BaseURL} target="_blank" rel="noreferrer">
                      Device page <ExternalLink className="w-3.5 h-3.5" />
                    </a>
                  )}
                </div>
              </div>
            ) : (
              <div className="flex items-center gap-1.5 text-sm text-success"><CheckCircle2 className="w-4 h-4" /> Up to date</div>
            )}
            {message && <div className="basis-full text-sm text-muted">{message}</div>}
          </div>
        )}
      </div>
      {user?.is_admin && (
        <button className="mt-2 text-xs text-muted hover:text-gray-200" onClick={() => { loadVersion(); load() }}>Check again</button>
      )}
    </section>
  )
}
