import { FormEvent, useEffect, useRef, useState } from 'react'
import { Link, Navigate, NavLink, useParams } from 'react-router-dom'
import {
  Activity,
  ArrowUpCircle,
  Archive,
  Download,
  Check,
  ClipboardCopy,
  ChevronRight,
  KeyRound,
  ListVideo,
  Loader2,
  LogOut,
  MonitorPlay,
  Radar,
  RefreshCw,
  Scan,
  Square,
  Trash2,
  Tv,
  UserPlus,
  UserRound,
  Users,
} from 'lucide-react'
import { api, DeviceInfo, LineupStatus, ManagedUser, Program, Quality, Role, Settings, StreamInfo, Tuner } from '../api'
import { useAuth } from '../store/auth'
import { useTv } from '../store/tv'
import { CaptionMode, useWatch } from '../store/watch'
import { ChangePasswordModal } from '../components/ChangePasswordModal'
import { ExternalAppsSection } from '../components/ExternalApps'
import { copyText } from '../components/Updates'
import { UpdatesSection } from '../components/Updates'

const QUALITY_LABEL: Record<Quality, string> = { low: 'Low · 360p', medium: 'Medium · 540p', high: 'High · 720p' }

type SectionId = 'account' | 'playback' | 'apps' | 'updates' | 'backup' | 'device' | 'streams' | 'users'

interface MenuItem {
  id: SectionId
  label: string
  description: string
  icon: typeof UserRound
  /** Menu group for admins; viewers see every item they can open under the general group */
  group: 'general' | 'admin'
  /** Label for admins when it differs (the streams section shows everyone's streams) */
  adminLabel?: string
  adminOnly?: boolean
  render: () => React.ReactNode
}

const MENU: MenuItem[] = [
  { id: 'account', group: 'general', label: 'Account', description: 'Password, sign out', icon: UserRound, render: () => <AccountSection /> },
  { id: 'playback', group: 'general', label: 'Playback', description: 'Quality and captions on this device', icon: MonitorPlay, render: () => <PlaybackSection /> },
  { id: 'apps', group: 'general', label: 'Other apps', description: 'Links for VLC, Kodi, TiviMate…', icon: ListVideo, render: () => <ExternalAppsSection /> },
  { id: 'updates', group: 'general', label: 'Updates', description: 'TunerDeck version and tuner firmware', icon: ArrowUpCircle, render: () => <UpdatesSection /> },
  { id: 'backup', group: 'admin', label: 'Backup', description: 'Download your data, restore', icon: Archive, adminOnly: true, render: () => <BackupSection /> },
  { id: 'device', group: 'admin', label: 'HDHomeRun', description: 'Tuner, channels, signal', icon: Tv, adminOnly: true, render: () => <DeviceSection /> },
  { id: 'streams', group: 'admin', label: 'My streams', adminLabel: 'Active streams', description: 'What is playing right now', icon: Activity, render: () => <StreamsSection /> },
  { id: 'users', group: 'admin', label: 'Users', description: 'Accounts and roles', icon: Users, adminOnly: true, render: () => <UsersSection /> },
]

/** md+ (768 px): left menu. Below: list → one section per page. */
function useIsDesktop() {
  const query = '(min-width: 768px)'
  const [desktop, setDesktop] = useState(() => window.matchMedia(query).matches)
  useEffect(() => {
    const mq = window.matchMedia(query)
    const on = () => setDesktop(mq.matches)
    mq.addEventListener('change', on)
    return () => mq.removeEventListener('change', on)
  }, [])
  return desktop
}

/** Settings, one section at a time: a menu on the left (on phones a list of
 *  sections that opens each one as its own page), each section at its own address — /settings/apps, /settings/updates… */
export function SettingsPage() {
  const user = useAuth((s) => s.user)
  const { section } = useParams()
  const { version, device } = useTv()
  // Alphabetical by the label this user sees (computed, so new sections and
  // role-dependent names like "My streams"/"Active streams" fall into place).
  const items = MENU.filter((m) => !m.adminOnly || user?.is_admin)
    .map((m) => (user?.is_admin && m.adminLabel ? { ...m, label: m.adminLabel } : m))
    .sort((a, b) => a.label.localeCompare(b.label))
  const admin = user?.is_admin ? items.filter((m) => m.group === 'admin') : []
  const general = items.filter((m) => !admin.includes(m))
  const current = items.find((m) => m.id === section)
  const desktop = useIsDesktop()
  if (!current && (section || desktop)) return <Navigate to="/settings/account" replace />

  // Dot on the menu entries that have something waiting.
  const attention: Partial<Record<SectionId, boolean>> = {
    updates: !!(version?.update_available || (user?.is_admin && device?.firmware_update)),
  }

  const link = (m: MenuItem) => (
    <NavLink
      key={m.id}
      to={`/settings/${m.id}`}
      className={({ isActive }) =>
        `flex items-center gap-2.5 px-3 py-2 rounded-md text-sm transition-colors ${
          isActive ? 'bg-surface-3 text-gray-100 font-medium' : 'text-muted hover:text-gray-100 hover:bg-surface-3/50'
        }`
      }
    >
      <m.icon className="w-4 h-4" />
      {m.label}
      {attention[m.id] && <span className="w-2 h-2 rounded-full bg-warning ml-auto" aria-label="needs attention" />}
    </NavLink>
  )

  // Phones: a list of sections (like iOS/Android Settings) → one section per page.
  if (!desktop) {
    if (!current) {
      const group = (title: string, list: MenuItem[]) =>
        list.length > 0 && (
          <div>
            <div className="px-1 pb-2 text-xs font-semibold uppercase tracking-wider text-muted">{title}</div>
            <div className="card divide-y divide-surface-4 overflow-hidden">
              {list.map((m) => (
                <Link key={m.id} to={`/settings/${m.id}`} className="flex items-center gap-3 px-4 py-3 min-h-[56px] active:bg-surface-3">
                  <span className="w-8 h-8 rounded-lg bg-accent/15 text-accent flex items-center justify-center flex-shrink-0">
                    <m.icon className="w-4 h-4" />
                  </span>
                  <span className="flex-1 min-w-0">
                    <span className="block text-sm font-medium">{m.label}</span>
                    <span className="block text-xs text-muted truncate">{m.description}</span>
                  </span>
                  {attention[m.id] && <span className="w-2 h-2 rounded-full bg-warning" aria-label="needs attention" />}
                  <ChevronRight className="w-4 h-4 text-muted flex-shrink-0" />
                </Link>
              ))}
            </div>
          </div>
        )
      return (
        <div className="h-full overflow-y-auto">
          <div className="p-3 space-y-5 pb-10">
            {group('Settings', general)}
            {group('Admin', admin)}
          </div>
        </div>
      )
    }
    return (
      <div className="h-full flex flex-col min-h-0">
        <div className="flex-shrink-0 flex items-center gap-1 px-1 h-12 border-b border-surface-4 bg-surface-1">
          <Link to="/settings" className="inline-flex items-center gap-0.5 px-2 h-10 text-accent text-sm font-medium">
            <span aria-hidden className="text-2xl leading-none -mt-0.5">‹</span> Settings
          </Link>
          <span className="flex-1 text-center text-sm font-semibold pr-24 truncate">{current.label}</span>
        </div>
        <div className="flex-1 min-h-0 overflow-y-auto">
          <div className="p-3 pb-10">{current.render()}</div>
        </div>
      </div>
    )
  }

  return (
    <div className="h-full flex min-h-0">
      {/* Desktop: left menu */}
      <aside className="hidden md:flex flex-col w-56 flex-shrink-0 border-r border-surface-4 bg-surface-1 p-3 gap-1 overflow-y-auto" aria-label="Settings sections">
        <div className="px-3 pt-1 pb-2 text-xs font-semibold uppercase tracking-wider text-muted">Settings</div>
        {general.map((m) => link(m))}
        {admin.length > 0 && (
          <>
            <div className="px-3 pt-4 pb-2 text-xs font-semibold uppercase tracking-wider text-muted">Admin</div>
            {admin.map((m) => link(m))}
          </>
        )}
      </aside>
      <div className="flex-1 min-h-0 overflow-y-auto">
        <div className="max-w-3xl p-3 sm:p-6 pb-10">{current?.render()}</div>
      </div>
    </div>
  )
}

function Section({ title, children, action }: { title: string; children: React.ReactNode; action?: React.ReactNode }) {
  return (
    <section>
      <div className="flex items-center justify-between">
        <h2 className="section-title">{title}</h2>
        {action}
      </div>
      <div className="card p-4 space-y-4">{children}</div>
    </section>
  )
}

function AccountSection() {
  const { user, logout } = useAuth()
  const [pw, setPw] = useState(false)
  return (
    <Section title="Account">
      <div className="flex flex-wrap items-center gap-3">
        <div className="flex-1 min-w-0">
          <div className="font-medium">{user?.username}</div>
          <div className="text-xs text-muted capitalize">{user?.role}</div>
        </div>
        <button className="btn-ghost" onClick={() => setPw(true)}><KeyRound className="w-4 h-4" /> Password</button>
        <button className="btn-ghost" onClick={logout}><LogOut className="w-4 h-4" /> Sign out</button>
      </div>
      {pw && <ChangePasswordModal onClose={() => setPw(false)} />}
    </Section>
  )
}

function PlaybackSection() {
  const { quality, setQuality, captions, setCaptions } = useWatch()
  return (
    <Section title="Playback on this device">
      <div>
        <label className="label" htmlFor="q">Stream quality</label>
        <select id="q" className="input" value={quality ?? ''} onChange={(e) => setQuality((e.target.value || null) as Quality | null)}>
          <option value="">Server default</option>
          {(Object.keys(QUALITY_LABEL) as Quality[]).map((q) => <option key={q} value={q}>{QUALITY_LABEL[q]}</option>)}
        </select>
        <p className="text-xs text-muted mt-1">Lower quality uses less data on mobile and less CPU on the server. Applies to newly started streams.</p>
      </div>
      <div>
        <label className="label" htmlFor="cc">Closed captions</label>
        <select id="cc" className="input" value={captions} onChange={(e) => setCaptions(e.target.value as CaptionMode)}>
          <option value="off">Off</option>
          <option value="on">On</option>
          <option value="muted">Only on muted tiles</option>
        </select>
        <p className="text-xs text-muted mt-1">Shows the broadcast's captions when the channel has them. The CC button on each tile overrides this for that tile.</p>
      </div>
    </Section>
  )
}

const CAP_NONE = 32 // server ceiling = "no cap": use every tuner of the reachable devices

function DeviceSection() {
  const { device, load } = useTv()
  const [s, setS] = useState<Settings | null>(null)
  const [hosts, setHosts] = useState<string[]>([''])
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(false)
  const [error, setError] = useState('')
  const [found, setFound] = useState<{ DeviceID: string; LocalIP: string }[] | null>(null)
  const [finding, setFinding] = useState(false)

  useEffect(() => {
    api.settings().then((st) => { setS(st); setHosts(st.hdhomerun_hosts.length ? st.hdhomerun_hosts : ['']) }).catch(() => {})
  }, [])

  if (!s) return <Section title="HDHomeRun"><Loader2 className="w-5 h-5 animate-spin text-muted" /></Section>
  const locked = (k: string) => s.locked.includes(k)
  const devices = device?.devices ?? []
  const online = devices.filter((d) => d.online).length

  async function save(e: FormEvent) {
    e.preventDefault()
    if (!s) return
    setSaving(true); setError(''); setSaved(false)
    try {
      const clean = hosts.map((h) => h.trim()).filter(Boolean)
      const st = await api.saveSettings({ hdhomerun_hosts: clean, max_streams: s.max_streams, default_quality: s.default_quality })
      setS(st)
      setHosts(st.hdhomerun_hosts.length ? st.hdhomerun_hosts : [''])
      setSaved(true)
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Save failed')
    } finally {
      setSaving(false)
    }
  }

  async function find() {
    setFinding(true)
    try { setFound((await api.discoverDevices()).devices) } catch { setFound([]) } finally { setFinding(false) }
  }

  function addFound(ip: string) {
    setHosts((cur) => {
      if (cur.some((h) => h.trim() === ip)) return cur
      const clean = cur.filter((h) => h.trim())
      return [...clean, ip]
    })
  }

  const capOptions = [CAP_NONE, ...Array.from({ length: 16 }, (_, i) => i + 1)]
  if (!capOptions.includes(s.max_streams)) capOptions.push(s.max_streams)

  return (
    <Section
      title="HDHomeRun"
      action={
        device?.configured && (
          <span className={`text-xs ${online === devices.length && online > 0 ? 'text-success' : online ? 'text-warning' : 'text-danger'}`}>
            {devices.length > 1 ? `● ${online} of ${devices.length} online` : device.online ? '● Online' : '● Offline'}
          </span>
        )
      }
    >
      <form className="space-y-4" onSubmit={save}>
        <div>
          <label className="label" htmlFor="host-0">IP address or hostname</label>
          <div className="space-y-2">
            {hosts.map((h, i) => (
              <div key={i} className="flex gap-2">
                <input id={`host-${i}`} className="input" placeholder={i === 0 ? '192.168.1.100' : '192.168.1.101'} value={h} disabled={locked('hdhomerun_hosts')}
                  aria-label={`HDHomeRun ${i + 1} address`}
                  onChange={(e) => setHosts(hosts.map((x, j) => (j === i ? e.target.value : x)))} autoCapitalize="none" autoCorrect="off" />
                {!locked('hdhomerun_hosts') && hosts.length > 1 && (
                  <button type="button" className="btn-ghost px-2" aria-label={`Remove HDHomeRun ${i + 1}`} onClick={() => setHosts(hosts.filter((_, j) => j !== i))}>
                    <Trash2 className="w-4 h-4" />
                  </button>
                )}
              </div>
            ))}
          </div>
          <p className="text-xs text-muted mt-1">
            Have more than one HDHomeRun? Add each one: TunerDeck uses all their tuners as one pool. Use <code className="font-mono">host:port</code> if a device isn't on port 80.
          </p>
        </div>
        {!locked('hdhomerun_hosts') && (
          <div className="text-sm">
            <div className="flex flex-wrap gap-2">
              <button type="button" className="btn-ghost" onClick={() => setHosts([...hosts, ''])}>
                <UserPlus className="w-4 h-4" /> Add another HDHomeRun
              </button>
              <button type="button" className="btn-ghost" onClick={find} disabled={finding}>
                {finding ? <Loader2 className="w-4 h-4 animate-spin" /> : <Radar className="w-4 h-4" />} Find my HDHomeRuns
              </button>
            </div>
            {found && (
              <div className="mt-2 flex flex-wrap gap-2">
                {found.length === 0 && <span className="text-muted text-xs">None found — enter the IP from your router's device list.</span>}
                {found.map((d) => (
                  <button type="button" key={d.DeviceID} className="btn-ghost text-xs" onClick={() => addFound(d.LocalIP)}>
                    Add {d.DeviceID} · {d.LocalIP}
                  </button>
                ))}
              </div>
            )}
          </div>
        )}
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div>
            <label className="label" htmlFor="max">Most tuners TunerDeck may use</label>
            <select id="max" className="input" value={s.max_streams} disabled={locked('max_streams')} onChange={(e) => setS({ ...s, max_streams: Number(e.target.value) })}>
              {capOptions.map((n) => <option key={n} value={n}>{n === CAP_NONE ? 'No limit (all tuners)' : n}</option>)}
            </select>
            <p className="text-xs text-muted mt-1">Viewers watching the same channel share one tuner, so any number of people can watch a channel that is already playing. This only limits how many different channels are open at once. By default that is every tuner on every reachable HDHomeRun.</p>
          </div>
          <div>
            <label className="label" htmlFor="dq">Default quality</label>
            <select id="dq" className="input" value={s.default_quality} disabled={locked('default_quality')} onChange={(e) => setS({ ...s, default_quality: e.target.value as Quality })}>
              {(Object.keys(QUALITY_LABEL) as Quality[]).map((q) => <option key={q} value={q}>{QUALITY_LABEL[q]}</option>)}
            </select>
          </div>
        </div>
        {s.locked.length > 0 && <p className="text-xs text-muted">Greyed-out fields are set by environment variables.</p>}
        {error && <div className="text-sm text-danger">{error}</div>}
        <div className="flex items-center gap-3">
          <button className="btn-primary" disabled={saving}>{saving ? <Loader2 className="w-4 h-4 animate-spin" /> : saved ? <Check className="w-4 h-4" /> : null} Save</button>
        </div>
      </form>

      {devices.map((d) => <DeviceCard key={d.id} d={d} many={devices.length > 1} />)}
    </Section>
  )
}

/** One HDHomeRun: details, its tuners, and a channel scan. */
function DeviceCard({ d, many }: { d: DeviceInfo; many: boolean }) {
  const { load } = useTv()
  const [tuners, setTuners] = useState<Tuner[]>([])
  const [scanMsg, setScanMsg] = useState('')
  const [lineup, setLineup] = useState<LineupStatus | null>(null)
  const [scanning, setScanning] = useState(false)
  const scanStart = useRef(0)
  const seenRunning = useRef(false)

  // Once on mount: pick up a scan that is already running (and read Source/SourceList).
  useEffect(() => {
    if (!d.online) return
    api.lineupStatus(d.id).then((st) => {
      setLineup(st)
      if (st.ScanInProgress) {
        scanStart.current = Date.now()
        seenRunning.current = true
        setScanning(true)
      }
    }).catch(() => {})
  }, [d.id, d.online])
  useEffect(() => {
    if (!scanning) return
    let stopped = false
    const id = window.setInterval(async () => {
      if (Date.now() - scanStart.current > 15 * 60 * 1000) {
        setScanning(false)
        setScanMsg('')
        return
      }
      try {
        const st = await api.lineupStatus(d.id)
        if (stopped) return
        setLineup(st)
        if (st.ScanInProgress) { seenRunning.current = true; return }
        // The device may need a moment to report the scan it was just asked to start.
        if (!seenRunning.current && Date.now() - scanStart.current < 6000) return
        stopped = true
        window.clearInterval(id)
        await load()
        setScanMsg(`Scan complete — ${useTv.getState().channels.length} channels in total`)
        setScanning(false)
      } catch { /* keep polling */ }
    }, 2000)
    return () => { stopped = true; window.clearInterval(id) }
  }, [scanning, load, d.id])

  useEffect(() => {
    if (!d.online) return
    const poll = () => api.tuners(d.id).then((r) => setTuners(r.tuners)).catch(() => {})
    poll()
    const id = window.setInterval(poll, 5000)
    return () => window.clearInterval(id)
  }, [d.id, d.online])

  if (!d.online) {
    return (
      <div className="border-t border-surface-4 pt-4 text-sm">
        <div className="font-medium">{many ? d.host : 'HDHomeRun'} <span className="text-danger text-xs">● Offline</span></div>
        {d.error && <div className="text-xs text-muted">{d.error}</div>}
      </div>
    )
  }
  return (
    <div className="border-t border-surface-4 pt-4 space-y-3" data-testid="device-card">
      {many && <div className="font-medium">{d.FriendlyName ?? d.name} <span className="text-success text-xs">● Online</span></div>}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-sm">
        <Info label="Name" value={d.FriendlyName} />
        <Info label="Model" value={d.ModelNumber} />
        <Info label="Device ID" value={d.DeviceID} />
        <Info label="Firmware" value={d.FirmwareVersion} />
        <Info label="Tuners" value={d.TunerCount?.toString()} />
        <div className="min-w-0">
          <div className="text-xs text-muted">Base URL</div>
          <div className="truncate">
            {d.BaseURL ? <a className="text-accent hover:underline" href={d.BaseURL} target="_blank" rel="noreferrer">{d.BaseURL}</a> : '—'}
          </div>
        </div>
        <Info label="Source" value={lineup?.Source} />
        <Info label="Source list" value={lineup?.SourceList?.join(', ')} />
      </div>
      {tuners.length > 0 && (
        <div className="space-y-2">
          {tuners.map((t) => <TunerRow key={t.number} t={t} />)}
        </div>
      )}
      <div className="flex items-center gap-3">
        <button
          type="button"
          className="btn-ghost"
          disabled={scanning || lineup?.ScanPossible === 0}
          title={lineup?.ScanPossible === 0 ? 'The device says a scan is not possible right now' : undefined}
          onClick={async () => {
            setScanMsg('')
            try {
              await api.scan(d.id)
              scanStart.current = Date.now()
              seenRunning.current = false
              setLineup({ ...lineup, ScanInProgress: 1 })
              setScanning(true)
            } catch (e) { setScanMsg(e instanceof Error ? e.message : 'Scan failed') }
          }}
        >
          <Scan className="w-4 h-4" /> Scan channels{many ? ` on ${d.FriendlyName ?? d.name}` : ''}
        </button>
      </div>
      {scanning ? (
        <div className="text-xs text-muted flex items-center gap-1.5" role="status">
          <Loader2 className="w-3 h-3 animate-spin" />
          {lineup?.Progress != null && lineup?.Found != null ? `Scanning… ${lineup.Progress}% · ${lineup.Found} channels found` : lineup?.Progress != null ? `Scanning… ${lineup.Progress}%` : 'Scanning…'}
        </div>
      ) : scanMsg && <div className="text-xs text-muted" role="status">{scanMsg}</div>}
    </div>
  )
}

function Info({ label, value }: { label: string; value?: string }) {
  return (
    <div className="min-w-0">
      <div className="text-xs text-muted">{label}</div>
      <div className="truncate">{value || '—'}</div>
    </div>
  )
}

function Bar({ label, v = 0 }: { label: string; v?: number }) {
  const color = v >= 80 ? 'bg-success' : v >= 50 ? 'bg-warning' : 'bg-danger'
  return (
    <div className="flex items-center gap-1.5 flex-1 min-w-[7rem]" title={`${label} ${v}%`} data-testid="signal-bar">
      <span className="text-[10px] text-muted w-14 shrink-0">{label}</span>
      <div className="flex-1 h-1.5 bg-surface-4 rounded-full overflow-hidden"><div className={`h-full ${color}`} style={{ width: `${v}%` }} /></div>
    </div>
  )
}

function TunerRow({ t }: { t: Tuner }) {
  const guide = useTv((s) => (t.VctNumber ? s.guideMap.get(t.VctNumber) : undefined))
  const now = Date.now() / 1000
  const airing: Program | undefined = guide?.Guide.find((p) => p.StartTime <= now && now < p.EndTime)
  return (
    <div className="text-sm space-y-1" data-testid="tuner-row">
      <div className="flex items-baseline gap-3 flex-wrap">
        <span className="w-16 text-muted shrink-0">Tuner {t.number}</span>
        {t.VctNumber ? (
          <>
            <span className="truncate">{t.VctNumber} {t.VctName}</span>
            {airing && <span className="text-muted truncate">{airing.Title}</span>}
            <span className="text-xs text-muted ml-auto">
              {t.TargetIP}{t.NetworkRate != null && ` · ${(t.NetworkRate / 1e6).toFixed(1)} Mbps`}
            </span>
          </>
        ) : (
          <span className="text-muted italic">idle</span>
        )}
      </div>
      {t.VctNumber && (
        <div className="flex flex-wrap gap-x-4 gap-y-1 sm:pl-[4.75rem]">
          <Bar label="Signal" v={t.SignalStrengthPercent} />
          <Bar label="SNQ" v={t.SignalQualityPercent} />
          <Bar label="Symbol quality" v={t.SymbolQualityPercent} />
        </div>
      )}
    </div>
  )
}

function StreamsSection() {
  const [streams, setStreams] = useState<StreamInfo[]>([])
  const refreshCounter = useTv((s) => s.refreshStreams)
  const isAdmin = useAuth((s) => s.user?.is_admin)
  const refresh = () => api.streams().then((r) => setStreams(r.streams)).catch(() => {})
  useEffect(() => {
    refresh()
    const id = window.setInterval(refresh, 5000)
    return () => window.clearInterval(id)
  }, [])
  const stop = async (s: StreamInfo) => { await api.stopStream(s.id).catch(() => {}); refresh(); refreshCounter() }
  const stopChannel = async (channel: string) => { await api.stopChannel(channel).catch(() => {}); refresh(); refreshCounter() }
  const since = (s: StreamInfo) => new Date(s.started_at * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
  const quality = (s: StreamInfo) => (s.quality === 'source' ? 'original' : s.quality)

  // Admins see viewers grouped under the channel (= the tuner) they share.
  const groups = new Map<string, StreamInfo[]>()
  for (const s of streams) groups.set(s.channel, [...(groups.get(s.channel) ?? []), s])

  return (
    <Section title={isAdmin ? 'Active streams' : 'My streams'} action={<button className="icon-btn" onClick={refresh} aria-label="Refresh"><RefreshCw className="w-4 h-4" /></button>}>
      {streams.length === 0 ? (
        <div className="text-sm text-muted">{isAdmin ? 'Nobody is watching right now.' : 'You have no streams running.'}</div>
      ) : isAdmin ? (
        <div className="space-y-4" data-testid="active-streams">
          {[...groups.entries()].map(([channel, viewers]) => (
            <div key={channel} data-testid="stream-group">
              <div className="flex items-center gap-2 text-sm">
                <div className="flex-1 min-w-0">
                  <div className="truncate font-medium"><span className="font-mono text-muted">{channel}</span> {viewers[0].channel_name}</div>
                  <div className="text-xs text-muted">1 tuner · {viewers.length} {viewers.length === 1 ? 'viewer' : 'viewers'}</div>
                </div>
                <button className="btn-danger px-2 py-1 text-xs" onClick={() => stopChannel(channel)}>
                  <Square className="w-3 h-3" /> Stop channel
                </button>
              </div>
              <ul className="divide-y divide-surface-4 mt-1 border-l-2 border-surface-4 pl-3">
                {viewers.map((s) => (
                  <li key={s.id} className="flex items-center gap-3 py-2 text-sm">
                    <span className={`w-2 h-2 rounded-full shrink-0 ${s.error ? 'bg-danger' : 'bg-success'}`} />
                    <div className="flex-1 min-w-0 text-xs text-muted">
                      <span className="font-medium">{s.username}</span> · {s.kind === 'direct' ? 'external app · ' : ''}{quality(s)} · since {since(s)}
                      {s.error && <span className="text-danger"> · {s.error}</span>}
                    </div>
                    <button className="btn-danger px-2 py-1 text-xs" onClick={() => stop(s)}>
                      <Square className="w-3 h-3" /> Stop
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      ) : (
        <ul className="divide-y divide-surface-4 -my-2">
          {streams.map((s) => (
            <li key={s.id} className="flex items-center gap-3 py-2 text-sm">
              <span className={`w-2 h-2 rounded-full ${s.error ? 'bg-danger' : 'bg-success'}`} />
              <div className="flex-1 min-w-0">
                <div className="truncate"><span className="font-mono text-muted">{s.channel}</span> {s.channel_name}</div>
                <div className="text-xs text-muted">{s.kind === 'direct' ? 'external app · ' : ''}{quality(s)} · since {since(s)}{s.shared_with > 0 ? ' · shared tuner' : ''}</div>
              </div>
              <button className="btn-danger px-2 py-1 text-xs" onClick={() => stop(s)}>
                <Square className="w-3 h-3" /> Stop
              </button>
            </li>
          ))}
        </ul>
      )}
    </Section>
  )
}

const RESTORE_COMMAND = `docker compose stop
docker compose run --rm -v "$PWD:/in" tunerdeck python -m backend.cli restore /in/tunerdeck-backup-<time>.zip
docker compose start`

function BackupSection() {
  const [copied, setCopied] = useState(false)
  async function copy() {
    if (await copyText(RESTORE_COMMAND)) {
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1500)
    }
  }
  return (
    <Section title="Backup">
      <p className="text-sm text-muted">
        A backup is a zip with your users, favorites, settings and the sign-in secret (so people stay signed in after a restore).
        Keep it private. TunerDeck also saves a copy by itself before every upgrade that changes the database.
      </p>
      <a className="btn-primary inline-flex items-center gap-2" href="/api/system/backup" download>
        <Download className="w-4 h-4" /> Download backup
      </a>
      <div className="text-sm space-y-2">
        <div className="font-medium">Restore</div>
        <p className="text-muted">
          Restoring is done on the server, and TunerDeck must be stopped first (the restore command can't tell if it is
          still running). Put the downloaded file in the folder you run the commands from, and replace{' '}
          <code className="font-mono">&lt;time&gt;</code> with the time in its name
          (for example <code className="font-mono">tunerdeck-backup-20260101T120000Z.zip</code>).
        </p>
        <pre className="text-xs bg-surface-2 text-gray-200 rounded-lg p-3 font-mono whitespace-pre-wrap break-all">{RESTORE_COMMAND}</pre>
        <button type="button" className="btn-ghost px-2 py-1 text-xs" onClick={copy}>
          {copied ? <Check className="w-3.5 h-3.5 text-success" /> : <ClipboardCopy className="w-3.5 h-3.5" />}
          {copied ? 'Copied' : 'Copy commands'}
        </button>
      </div>
    </Section>
  )
}

function UsersSection() {
  const me = useAuth((s) => s.user)
  const [users, setUsers] = useState<ManagedUser[]>([])
  const [error, setError] = useState('')
  const [name, setName] = useState('')
  const [pass, setPass] = useState('')
  const [role, setRole] = useState<Role>('viewer')

  const refresh = () => api.users().then((r) => setUsers(r.users)).catch(() => {})
  useEffect(() => { refresh() }, [])

  async function run(fn: () => Promise<unknown>) {
    setError('')
    try { await fn(); await refresh() } catch (e) { setError(e instanceof Error ? e.message : 'Failed') }
  }

  return (
    <Section title="Users">
      <ul className="divide-y divide-surface-4 -my-2">
        {users.map((u) => (
          <li key={u.id} className="flex flex-wrap items-center gap-2 py-2.5 text-sm">
            <div className="flex-1 min-w-[8rem]">
              <span className={u.is_active ? '' : 'line-through text-muted'}>{u.username}</span>
              {u.id === me?.id && <span className="text-xs text-muted"> (you)</span>}
            </div>
            <select className="input w-auto py-1" value={u.role} onChange={(e) => run(() => api.updateUser(u.id, { role: e.target.value as Role }))}>
              <option value="viewer">Viewer</option>
              <option value="admin">Admin</option>
            </select>
            <button className="btn-ghost px-2 py-1 text-xs" onClick={() => run(() => api.updateUser(u.id, { is_active: !u.is_active }))}>
              {u.is_active ? 'Disable' : 'Enable'}
            </button>
            <button
              className="btn-ghost px-2 py-1 text-xs"
              onClick={() => {
                const pw = window.prompt(`New password for ${u.username} (min 6 characters):`)
                if (pw) run(() => api.updateUser(u.id, { password: pw }))
              }}
            >
              Reset password
            </button>
            {u.id !== me?.id && (
              <button className="icon-btn text-danger" aria-label="Delete user" onClick={() => window.confirm(`Delete ${u.username}?`) && run(() => api.deleteUser(u.id))}>
                <Trash2 className="w-4 h-4" />
              </button>
            )}
          </li>
        ))}
      </ul>
      <form
        className="grid grid-cols-1 sm:grid-cols-[1fr_1fr_auto_auto] gap-2 border-t border-surface-4 pt-4"
        onSubmit={(e) => { e.preventDefault(); run(async () => { await api.createUser(name.trim(), pass, role); setName(''); setPass('') }) }}
      >
        <input className="input" placeholder="Username" value={name} onChange={(e) => setName(e.target.value)} autoCapitalize="none" required />
        <input className="input" type="password" placeholder="Password (6+)" value={pass} onChange={(e) => setPass(e.target.value)} autoComplete="new-password" required />
        <select className="input sm:w-auto" value={role} onChange={(e) => setRole(e.target.value as Role)}>
          <option value="viewer">Viewer</option>
          <option value="admin">Admin</option>
        </select>
        <button className="btn-primary"><UserPlus className="w-4 h-4" /> Add</button>
      </form>
      {error && <div className="text-sm text-danger">{error}</div>}
      <p className="text-xs text-muted">Viewers can watch and use the guide. Admins can also change device settings, stop streams and manage users.</p>
    </Section>
  )
}
