import { useEffect, useMemo, useState } from 'react'
import { ChevronDown, KeyRound, ListVideo, Loader2, Power, Search } from 'lucide-react'
import { api, PlaylistInfo } from '../api'
import { useTv } from '../store/tv'
import { CopyField } from './CopyField'

type LinkQuality = 'source' | 'low' | 'medium' | 'high'

const QUALITY_OPTIONS: { value: LinkQuality; label: string }[] = [
  { value: 'source', label: 'Original (no transcoding, best on your home network)' },
  { value: 'low', label: 'Low · 360p (phones, remote)' },
  { value: 'medium', label: 'Medium · 540p' },
  { value: 'high', label: 'High · 720p' },
]

/** M3U playlists, XMLTV guide and per-channel stream links for VLC, Kodi,
 *  TiviMate, Jellyfin, Channels… (GitHub issue #6). */
export function ExternalAppsSection() {
  const channels = useTv((s) => s.channels)
  const [info, setInfo] = useState<PlaylistInfo | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [quality, setQuality] = useState<LinkQuality>('source')
  const [showChannels, setShowChannels] = useState(false)
  const [q, setQ] = useState('')

  useEffect(() => { api.playlists().then(setInfo).catch(() => setInfo({ enabled: false })) }, [])

  async function run(fn: () => Promise<PlaylistInfo>) {
    setBusy(true)
    setError('')
    try { setInfo(await fn()) } catch (e) { setError(e instanceof Error ? e.message : 'Failed') } finally { setBusy(false) }
  }

  const suffix = quality === 'source' ? '' : `?quality=${quality}`
  const watchable = useMemo(() => channels.filter((c) => !c.DRM), [channels])
  const filtered = watchable.filter((c) => {
    const s = q.trim().toLowerCase()
    return !s || c.GuideNumber.includes(s) || c.GuideName.toLowerCase().includes(s)
  })

  return (
    <section>
      <h2 className="section-title">Use with other apps</h2>
      <div className="card p-4 space-y-4">
        <p className="text-sm text-muted">
          Watch in <b className="text-gray-200">VLC, Kodi, TiviMate, Jellyfin, Channels</b> or any IPTV player with an M3U
          playlist and TV guide. Streams still count toward the stream limit.
        </p>

        {!info ? (
          <Loader2 className="w-5 h-5 animate-spin text-muted" />
        ) : !info.enabled || !info.links ? (
          <div className="space-y-2">
            <button className="btn-primary" disabled={busy} onClick={() => run(api.createPlaylistKey)}>
              <ListVideo className="w-4 h-4" /> Create my links
            </button>
            <p className="text-xs text-muted">
              Your links contain a private key. Anyone who has them can watch through your account, so share them like a
              password. You can replace or turn off the key at any time.
            </p>
          </div>
        ) : (
          <>
            <div>
              <label className="label" htmlFor="lq">Video quality for these links</label>
              <select id="lq" className="input" value={quality} onChange={(e) => setQuality(e.target.value as LinkQuality)}>
                {QUALITY_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
              </select>
            </div>

            <div className="space-y-3">
              <LinkRow title="All channels (M3U playlist)" value={info.links.channels + suffix} />
              <LinkRow title="Favorites (M3U playlist)" value={info.links.favorites + suffix} />
              <LinkRow title="TV guide (XMLTV)" hint="Most players find it automatically from the playlist." value={info.links.guide} />
            </div>

            <div className="border-t border-surface-4 pt-3">
              <button className="flex items-center gap-2 text-sm font-medium w-full text-left" onClick={() => setShowChannels((v) => !v)}>
                <ChevronDown className={`w-4 h-4 transition-transform ${showChannels ? '' : '-rotate-90'}`} />
                Link for a single channel
                <span className="text-muted font-normal">({watchable.length})</span>
              </button>
              {showChannels && (
                <div className="mt-3 space-y-2">
                  <div className="relative">
                    <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 w-4 h-4 text-muted pointer-events-none" />
                    <input className="input pl-8" placeholder="Find a channel" value={q} onChange={(e) => setQ(e.target.value)} />
                  </div>
                  <ul className="divide-y divide-surface-4 max-h-80 overflow-y-auto overscroll-contain rounded-md border border-surface-4">
                    {filtered.map((c) => (
                      <li key={c.GuideNumber} className="flex items-center gap-3 px-3 py-2 text-sm">
                        <span className="font-mono text-xs text-muted w-10">{c.GuideNumber}</span>
                        <span className="flex-1 truncate">{c.GuideName}</span>
                        <CopyField compact label={`Copy link for ${c.GuideName}`} value={`${info.links!.stream_base}/${c.GuideNumber}.ts${suffix}`} />
                      </li>
                    ))}
                    {filtered.length === 0 && <li className="px-3 py-4 text-sm text-muted text-center">No channels match.</li>}
                  </ul>
                  <p className="text-xs text-muted">In VLC: <i>Media → Open Network Stream</i>, then paste the link.</p>
                </div>
              )}
            </div>

            <div className="border-t border-surface-4 pt-3 flex flex-wrap items-center gap-2">
              <button
                className="btn-ghost"
                disabled={busy}
                onClick={() => window.confirm('Make a new key? Your current links will stop working.') && run(api.createPlaylistKey)}
              >
                <KeyRound className="w-4 h-4" /> New key
              </button>
              <button
                className="btn-danger"
                disabled={busy}
                onClick={() => window.confirm('Turn off your links? Apps using them will stop working.') && run(api.deletePlaylistKey)}
              >
                <Power className="w-4 h-4" /> Turn off
              </button>
              <p className="text-xs text-muted basis-full">
                Links contain your private key, so treat them like a password. They use the address you opened TunerDeck
                on. Admins can set <code className="font-mono">PUBLIC_URL</code> if players should use a different one.
              </p>
            </div>
          </>
        )}
        {error && <div className="text-sm text-danger">{error}</div>}
      </div>
    </section>
  )
}

function LinkRow({ title, value, hint }: { title: string; value: string; hint?: string }) {
  return (
    <div className="space-y-1">
      <div className="text-sm font-medium">{title}</div>
      <CopyField value={value} label={title} />
      {hint && <div className="text-xs text-muted">{hint}</div>}
    </div>
  )
}
