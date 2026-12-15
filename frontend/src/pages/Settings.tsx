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
  Lock,
  ListVideo,
  Loader2,
  MonitorPlay,
  Palette,
  Radar,
  RefreshCw,
  Scan,
  Square,
  Trash2,
  Tv,
  UserPlus,
  UserRound,
  Users,
  Eye,
} from 'lucide-react'
import { api, DeviceInfo, Permission, ViewAsRole, LineupStatus, ManagedUser, Program, Quality, Role, Settings, StreamInfo, Tuner } from '../api'
import { useAuth } from '../store/auth'
import { useTv } from '../store/tv'
import { CaptionMode, useWatch } from '../store/watch'
import { CAPTION_OPTIONS, CaptionStyle, captionFontSize, captionTextStyle } from '../lib/captionStyle'
import { GridMode, RetroSlider, RetroValues, FX_PRESETS, CameraSlider, ThemeMode, TroubleLevel, useGridMode, useRetro, useRetroFx, useRetroGl, useTheme, useTvToys } from '../store/theme'
import { PER_SCREEN_OPTIONS, PerScreen, useBigScreen, usePerScreen } from '../lib/tileCount'
import { RetroPreview } from '../components/RetroPreview'
import { useReducedMotion } from '../components/RetroEffect'
import { webglSupported } from '../components/RetroGL'
import { ChangePasswordModal } from '../components/ChangePasswordModal'
import { TwoFactorPanel } from '../components/TwoFactor'
import { ExternalAppsSection } from '../components/ExternalApps'
import { copyText } from '../components/Updates'
import { UpdatesSection } from '../components/Updates'
import { ConfigTransfer } from '../components/ConfigTransfer'
import { SignInSection } from '../components/SignIn'
import { withBase } from '../base'
import { LANGUAGES } from '../lib/lang'

const QUALITY_LABEL: Record<Quality, string> = { low: 'Low · 360p', medium: 'Medium · 540p', high: 'High · 720p' }

type SectionId = 'account' | 'playback' | 'appearance' | 'apps' | 'updates' | 'backup' | 'device' | 'streams' | 'users' | 'signin'

interface MenuItem {
  id: SectionId
  label: string
  description: string
  icon: typeof UserRound
  /** Menu group for admins; viewers see every item they can open under the general group */
  group: 'general' | 'admin'
  /** Label for admins when it differs (the streams section shows everyone's streams) */
  adminLabel?: string
  /** the permission that shows this section (the server still enforces it) */
  permission: Permission
  render: () => React.ReactNode
}

const MENU: MenuItem[] = [
  { id: 'account', group: 'general', label: 'Account', description: 'Password, two-factor', icon: UserRound, permission: 'account', render: () => <AccountSection /> },
  { id: 'appearance', group: 'general', label: 'Appearance', description: 'Theme and Retro TV look on this device', icon: Palette, permission: 'preferences', render: () => <AppearanceSection /> },
  { id: 'apps', group: 'general', label: 'Other apps', description: 'Links for VLC, Kodi, TiviMate…', icon: ListVideo, permission: 'playlists', render: () => <ExternalAppsSection /> },
  { id: 'playback', group: 'general', label: 'Playback', description: 'Quality and captions on this device', icon: MonitorPlay, permission: 'preferences', render: () => <PlaybackSection /> },
  { id: 'updates', group: 'general', label: 'Updates', description: 'OTADeck version and tuner firmware', icon: ArrowUpCircle, permission: 'device_info', render: () => <UpdatesSection /> },
  { id: 'backup', group: 'admin', label: 'Backup', description: 'Download your data, restore', icon: Archive, permission: 'admin', render: () => <BackupSection /> },
  { id: 'device', group: 'admin', label: 'HDHomeRun', description: 'Tuner, channels, signal', icon: Tv, permission: 'admin', render: () => <DeviceSection /> },
  { id: 'streams', group: 'admin', label: 'My streams', adminLabel: 'Active streams', description: 'What is playing right now', icon: Activity, permission: 'streams', render: () => <StreamsSection /> },
  { id: 'users', group: 'admin', label: 'Users', description: 'Accounts and roles', icon: Users, permission: 'admin', render: () => <UsersSection /> },
  { id: 'signin', group: 'admin', label: 'Sign-in', description: 'Single sign-on with your provider', icon: KeyRound, permission: 'admin', render: () => <SignInSection /> },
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
  const items = MENU.filter((m) => user?.permissions.includes(m.permission))
    .map((m) => (user?.is_admin && m.adminLabel ? { ...m, label: m.adminLabel } : m))
    .sort((a, b) => a.label.localeCompare(b.label))
  const admin = user?.is_admin ? items.filter((m) => m.group === 'admin') : []
  const general = items.filter((m) => !admin.includes(m))
  const current = items.find((m) => m.id === section)
  const desktop = useIsDesktop()
  if (!current && (section || desktop) && items.length > 0) return <Navigate to={`/settings/${items[0].id}`} replace />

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

/** Admins only: look at OTADeck as a viewer or guest would (the server applies that role to every request). */
function ViewAsPanel() {
  const { user, viewAs } = useAuth()
  const [busy, setBusy] = useState(false)
  if (!user?.permissions.includes('admin')) return null
  const go = (role: ViewAsRole) => { setBusy(true); viewAs(role).catch(() => setBusy(false)) }
  return (
    <div className="flex flex-wrap items-center gap-2 text-sm">
      <span className="text-muted flex-1 min-w-[10rem]">See what others see. You stay signed in and can exit any time.</span>
      <button className="btn-ghost" disabled={busy} onClick={() => go('viewer')}><Eye className="w-4 h-4" /> View as viewer</button>
      <button className="btn-ghost" disabled={busy} onClick={() => go('guest')}><Eye className="w-4 h-4" /> View as guest</button>
    </div>
  )
}

function AccountSection() {
  const { user } = useAuth()
  const [pw, setPw] = useState(false)
  return (
    <Section title="Account">
      <div className="flex flex-wrap items-center gap-3">
        <div className="flex-1 min-w-0">
          <div className="font-medium">{user?.username}</div>
          <div className="text-xs text-muted capitalize">{user?.role}</div>
        </div>
        {!user?.sso && <button className="btn-ghost" onClick={() => setPw(true)}><KeyRound className="w-4 h-4" /> Password</button>}
      </div>
      {!user?.sso && user?.permissions.includes('account') && <TwoFactorPanel />}
      <ViewAsPanel />
      {pw && <ChangePasswordModal onClose={() => setPw(false)} />}
    </Section>
  )
}

function PlaybackSection() {
  const { quality, setQuality, captions, setCaptions, audioLang, setAudioLang } = useWatch()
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
          <option value="both">On, with channel list</option>
          <option value="muted">Only on muted tiles</option>
        </select>
        <p className="text-xs text-muted mt-1">Shows the broadcast's captions when the channel has them. The CC button on each tile overrides this for that tile.</p>
      </div>
      <CaptionStyleEditor />
      <div>
        <label className="label" htmlFor="audio-lang">Preferred audio language</label>
        <select id="audio-lang" className="input" value={audioLang} onChange={(e) => setAudioLang(e.target.value)}>
          <option value="">Automatic (the broadcast's default)</option>
          {LANGUAGES.map((l) => <option key={l.code} value={l.code}>{l.name}</option>)}
        </select>
        <p className="text-xs text-muted mt-1">For channels with a second audio program (SAP), start on this language when the channel has it. You can switch per tile in the tile's gear menu → Audio.</p>
      </div>
    </Section>
  )
}

const CAPTION_FIELDS: [keyof CaptionStyle, string][] = [
  ['size', 'Size'], ['color', 'Text colour'], ['edge', 'Edge'], ['background', 'Background'], ['font', 'Font'],
]

function CaptionStyleEditor() {
  const { captionStyle, setCaptionStyle, resetCaptionStyle } = useWatch()
  return (
    <div data-testid="caption-style">
      <h3 className="label">Caption style</h3>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
        {CAPTION_FIELDS.map(([key, label]) => (
          <div key={key}>
            <label className="label" htmlFor={`cs-${key}`}>{label}</label>
            <select
              id={`cs-${key}`}
              className="input"
              value={captionStyle[key]}
              onChange={(e) => setCaptionStyle({ [key]: e.target.value } as Partial<CaptionStyle>)}
            >
              {CAPTION_OPTIONS[key].map(([value, name]) => <option key={value} value={value}>{name}</option>)}
            </select>
          </div>
        ))}
      </div>
      <div
        className="mt-3 h-36 rounded-lg overflow-hidden relative flex items-end justify-center pb-4 px-2 border border-surface-4"
        style={{ background: 'linear-gradient(135deg, #f5f1e0 0%, #9ec5e8 35%, #3b5c3a 65%, #151515 100%)' }}
        data-testid="caption-preview"
        aria-label="Caption preview"
      >
        <div className="text-center max-w-full" style={{ fontSize: captionFontSize(360, captionStyle.size), lineHeight: 1.35 }}>
          <span data-testid="caption-preview-text" style={captionTextStyle(captionStyle)}>This is how captions will look.</span>
        </div>
      </div>
      <div className="flex items-center gap-3 mt-2">
        <button type="button" className="btn-ghost" onClick={resetCaptionStyle}>Reset to default</button>
        <p className="text-xs text-muted">Applies on this device only. iPhone full screen uses the system style (see Help).</p>
      </div>
    </div>
  )
}

function AppearanceSection() {
  const { mode, setMode } = useTheme()
  const { retro, setRetro } = useRetro()
  const { mode: gridMode, setMode: setGridMode } = useGridMode()
  const big = useBigScreen()
  const perScreen = usePerScreen()
  return (
    <Section title="Appearance on this device">
      {big && (
        <div>
          <label className="label" htmlFor="per-screen">Players per screen</label>
          <select id="per-screen" className="input" value={perScreen.value} onChange={(e) => perScreen.set(Number(e.target.value) as PerScreen)}>
            {PER_SCREEN_OPTIONS.map((n) => (
              <option key={n} value={n}>{n === 4 ? '4 (2×2)' : n === 6 ? '6 (3×2)' : '9 (3×3)'}</option>
            ))}
          </select>
          <p className="text-xs text-muted mt-1">How many channels you can watch side by side in this browser. Tiles from the fifth on start at Low quality. Still limited by your tuners and the server's transcode limit. Only offered on large screens; remembered on this device only.</p>
        </div>
      )}
      <div>
        <label className="label" htmlFor="theme">Theme</label>
        <select id="theme" className="input" value={mode} onChange={(e) => setMode(e.target.value as ThemeMode)}>
          <option value="dark">Dark</option>
          <option value="light">Light</option>
          <option value="system">Match device</option>
        </select>
        <p className="text-xs text-muted mt-1">Match device follows your phone or computer's light/dark setting, also when it changes. Remembered on this device only.</p>
      </div>
      <div>
        <label className="label" htmlFor="grid-mode">Channel grid on Watch</label>
        <select id="grid-mode" className="input" value={gridMode} onChange={(e) => setGridMode(e.target.value as GridMode)}>
          <option value="on">On</option>
          <option value="large">Large screens only</option>
          <option value="off">Off</option>
        </select>
        <p className="text-xs text-muted mt-1">When no channel is playing, fill the empty space with a box per channel showing its logo, what is on now and what is next. Tap a box to watch. "On, with channel list" keeps the channel list beside the grid on large screens (phones show the grid only). Remembered on this device only.</p>
      </div>
      <div>
        <label className="flex items-center gap-2 text-sm cursor-pointer">
          <input id="retro" type="checkbox" className="w-4 h-4 accent-accent" checked={retro} onChange={(e) => setRetro(e.target.checked)} />
          Retro TV mode
        </label>
        <p className="text-xs text-muted mt-1">
          Shows the picture on an old-style 4:3 tube screen with scanlines and grain, plus a green channel number in the corner when a channel starts, like old Sony TVs. Only changes how it looks; remembered on this device only.
        </p>
      </div>
      {retro && <RetroFxControls />}
      {retro && <RetroToys />}
    </Section>
  )
}

function RetroToys() {
  const { knobs, setKnobs, trouble, setTrouble, sounds, setSounds, fixed } = useTvToys()
  return (
    <div className="space-y-3" data-testid="retro-toys">
      <label className="flex items-center gap-2 text-sm cursor-pointer">
        <input id="retro-knobs" type="checkbox" className="w-4 h-4 accent-accent" checked={knobs} onChange={(e) => setKnobs(e.target.checked)} />
        Show TV knobs in fullscreen
      </label>
      <div>
        <label className="label" htmlFor="retro-trouble">TV trouble</label>
        <select id="retro-trouble" className="input" value={trouble} onChange={(e) => setTrouble(e.target.value as TroubleLevel)}>
          <option value="off">Off</option>
          <option value="sometimes">Now and then</option>
          <option value="often">Often</option>
        </select>
        <p className="text-xs text-muted mt-1">
          Once in a while the picture goes wonky, like an old set: it rolls, tears, fills with snow or shrinks. Fix it with the knobs, the rabbit ears or a whack. Only changes how it looks; the stream is never affected. TVs fixed so far: {fixed}.
        </p>
      </div>
      <label className="flex items-center gap-2 text-sm cursor-pointer">
        <input id="retro-sounds" type="checkbox" className="w-4 h-4 accent-accent" checked={sounds} onChange={(e) => setSounds(e.target.checked)} />
        Knob and TV sounds
      </label>
    </div>
  )
}

const FX_SLIDERS: { key: RetroSlider; label: string; hint: string }[] = [
  { key: 'scan', label: 'Scanlines', hint: 'Dark lines between the picture lines' },
  { key: 'mask', label: 'Phosphor mask', hint: 'Fine red, green and blue stripes' },
  { key: 'glow', label: 'Glow', hint: 'Bright, punchy colour with a soft bloom' },
  { key: 'curve', label: 'Tube curve', hint: 'Round corners, dark edges, a glare spot' },
  { key: 'snow', label: 'Snow', hint: 'Grain, like a weak signal' },
  { key: 'flicker', label: 'Flicker and hum bar', hint: 'Slight shimmer and a dark band drifting up' },
  { key: 'vhold', label: 'Vertical hold', hint: 'The picture rolls up now and then, and on every channel change' },
  { key: 'hhold', label: 'Horizontal hold', hint: 'The picture leans sideways now and then, then snaps back' },
  { key: 'vhs', label: 'VHS tracking', hint: 'A noisy band at the bottom, and a bar that travels up' },
]
const CAMERA_SLIDERS: { key: CameraSlider; label: string; hint: string }[] = [
  { key: 'fringe', label: 'Colour fringes (3-tube camera)', hint: 'Red and blue outlines around people and objects, like a misaligned three-tube camera' },
  { key: 'comet', label: 'Comet tails (tube lag)', hint: 'Bright things leave a fading trail as they move' },
  { key: 'bloom', label: 'Blooming', hint: 'Bright spots glow into their surroundings' },
  { key: 'ghost', label: 'Ghosting (antenna echo)', hint: 'A faint copy of the picture a little to the right' },
  { key: 'chroma', label: 'Chroma bleed', hint: 'Colour smears sideways while the black-and-white detail stays sharp' },
]
const FX_TOGGLES: { key: 'screen43' | 'burst' | 'osd' | 'warmup'; label: string }[] = [
  { key: 'screen43', label: '4:3 tube screen (off: full widescreen picture)' },
  { key: 'burst', label: 'Static when the channel changes' },
  { key: 'osd', label: 'On-screen display (channel number, MUTE, volume)' },
  { key: 'warmup', label: 'Power-on warm-up' },
]

function RetroFxControls() {
  const { preset, values, setPreset, set } = useRetroFx()
  const reduced = useReducedMotion()
  const { on: camera, setOn: setCamera, failed: glFailed } = useRetroGl()
  const noGl = glFailed || !webglSupported()
  const [poke, setPoke] = useState(0)
  const [channel, setChannel] = useState(7)
  const [changes, setChanges] = useState(0)
  const slipOnRelease = (key: RetroSlider) => { if (key === 'vhold' || key === 'hhold') setPoke((n) => n + 1) }
  return (
    <div className="space-y-3" data-testid="retro-fx">
      <div className="flex flex-wrap gap-2" role="group" aria-label="Retro TV presets">
        {FX_PRESETS.map((p) => (
          <button
            key={p.id}
            type="button"
            aria-pressed={preset === p.id}
            onClick={() => setPreset(p.id)}
            className={`rounded-full border px-3 py-1.5 text-sm min-h-[36px] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent ${
              preset === p.id ? 'border-accent bg-accent/15' : 'border-surface-4 text-muted hover:text-gray-100'
            }`}
          >
            {p.label}
          </button>
        ))}
        {preset === 'custom' && (
          <span className="rounded-full border border-accent bg-accent/15 px-3 py-1.5 text-sm min-h-[36px]">Custom</span>
        )}
      </div>
      <div>
        <label className="flex items-center gap-2 text-sm cursor-pointer min-h-[44px]">
          <input id="retro-gl" type="checkbox" className="w-4 h-4 accent-accent" checked={camera} onChange={(e) => setCamera(e.target.checked)} />
          Camera and signal effects (uses more graphics power)
        </label>
        {noGl && <p className="text-xs text-warning" data-testid="retro-gl-note">Not supported on this device</p>}
        <p className="text-xs text-muted">Colour fringes, comet tails, blooming, ghosting and chroma bleed. Sliders appear under Customize effects.</p>
      </div>
      {reduced && (
        <p className="text-xs text-warning" data-testid="retro-reduced-note">
          Your device asks for reduced motion, so moving effects (hold, flicker, grain, tracking, static, warm-up) are off. Scanlines, mask, curve and the on-screen display still show.
        </p>
      )}
      <details className="rounded-lg border border-surface-4" data-testid="retro-customize">
        <summary className="cursor-pointer px-3 py-2 text-sm font-medium min-h-[44px] flex items-center">Customize effects</summary>
        <div className="grid gap-4 p-3 lg:grid-cols-[minmax(0,24rem)_1fr]">
          <div className="sticky top-0 z-10 bg-surface-2 pb-2 lg:top-4 lg:self-start">
            <RetroPreview fx={values} poke={poke} channel={channel + changes} gl={camera} />
            <button type="button" className="btn-ghost mt-2" onClick={() => { setChanges((n) => n + 1); setChannel((c) => (c % 60) + 1) }}>
              Change channel
            </button>
          </div>
          <div className="space-y-3 min-w-0">
            {FX_SLIDERS.map((s) => (
              <div key={s.key}>
                <div className="flex justify-between text-sm">
                  <label htmlFor={`fx-${s.key}`}>{s.label}</label>
                  <span className="text-muted tabular-nums">{values[s.key] === 0 ? 'Off' : values[s.key]}</span>
                </div>
                <input
                  id={`fx-${s.key}`}
                  type="range"
                  min={0}
                  max={100}
                  step={10}
                  className="w-full h-11 accent-accent"
                  value={values[s.key]}
                  onChange={(e) => set(s.key, Number(e.target.value))}
                  onPointerUp={() => slipOnRelease(s.key)}
                  onKeyUp={() => slipOnRelease(s.key)}
                />
                <p className="text-xs text-muted">{s.hint}</p>
              </div>
            ))}
            {camera && !noGl && (
              <div className="space-y-3" data-testid="retro-camera-sliders">
                {CAMERA_SLIDERS.map((s) => (
                  <div key={s.key}>
                    <div className="flex justify-between text-sm">
                      <label htmlFor={`fx-${s.key}`}>{s.label}</label>
                      <span className="text-muted tabular-nums">{values[s.key] === 0 ? 'Off' : values[s.key]}</span>
                    </div>
                    <input id={`fx-${s.key}`} type="range" min={0} max={100} step={10} className="w-full h-11 accent-accent" value={values[s.key]} onChange={(e) => set(s.key, Number(e.target.value))} />
                    <p className="text-xs text-muted">{s.hint}</p>
                  </div>
                ))}
              </div>
            )}
            <div>
              <label className="label" htmlFor="fx-color">Colour</label>
              <select id="fx-color" className="input" value={values.color} onChange={(e) => set('color', e.target.value as RetroValues['color'])}>
                <option value="normal">Normal</option>
                <option value="warm">Warm</option>
                <option value="washed">Washed-out</option>
                <option value="bw">Black &amp; white</option>
              </select>
            </div>
            {FX_TOGGLES.map((t) => (
              <label key={t.key} className="flex items-center gap-2 text-sm cursor-pointer min-h-[44px]">
                <input type="checkbox" className="w-4 h-4 accent-accent" checked={values[t.key]} onChange={(e) => set(t.key, e.target.checked)} />
                {t.label}
              </label>
            ))}
          </div>
        </div>
      </details>
    </div>
  )
}

const CAP_NONE = 32 // server ceiling = "no cap": use every tuner of the reachable devices

/** The saved address that belongs to a device (ids are "host", or "host:port" when the port isn't 80). */
const sameDevice = (entry: string, d: DeviceInfo) => {
  const e = entry.trim()
  return e === d.id || e === d.host || e.replace(/:80$/, '') === d.id
}

function DeviceSection() {
  const { device, load } = useTv()
  const [s, setS] = useState<Settings | null>(null)
  const [address, setAddress] = useState('')
  const [busy, setBusy] = useState(false)
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(false)
  const [error, setError] = useState('')
  const [found, setFound] = useState<{ DeviceID: string; LocalIP: string }[] | null>(null)
  const [finding, setFinding] = useState(false)

  useEffect(() => { api.settings().then(setS).catch(() => {}) }, [])

  if (!s) return <Section title="HDHomeRun"><Loader2 className="w-5 h-5 animate-spin text-muted" /></Section>
  const locked = (k: string) => s.locked.includes(k)
  const hostsLocked = locked('hdhomerun_hosts')
  const devices = device?.devices ?? []
  const online = devices.filter((d) => d.online).length
  const totalTuners = devices.reduce((n, d) => n + (d.online ? d.TunerCount ?? 0 : 0), 0)

  /** Save a new device list straight away, then reload the lineup so channels appear (or go) without a restart. */
  async function setHosts(hosts: string[]) {
    setBusy(true); setError('')
    try {
      setS(await api.saveSettings({ hdhomerun_hosts: hosts }))
      await load()
      return true
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Save failed')
      return false
    } finally {
      setBusy(false)
    }
  }

  async function add(addr: string) {
    const a = addr.trim()
    if (!a || !s) return
    if (devices.some((d) => sameDevice(a, d)) || s.hdhomerun_hosts.includes(a)) { setError('That HDHomeRun is already added'); return }
    if (await setHosts([...s.hdhomerun_hosts, a])) {
      setAddress('')
      setFound((f) => f && f.filter((x) => x.LocalIP !== a))
    }
  }

  async function remove(d: DeviceInfo) {
    if (!s || !window.confirm(`Remove ${d.FriendlyName ?? d.name} (${d.host}) from OTADeck?\n\nIts channels disappear from OTADeck. The device itself is not changed.`)) return
    await setHosts(s.hdhomerun_hosts.filter((h) => !sameDevice(h, d)))
  }

  async function find() {
    setFinding(true)
    try { setFound((await api.discoverDevices()).devices) } catch { setFound([]) } finally { setFinding(false) }
  }

  async function saveLimits(e: FormEvent) {
    e.preventDefault()
    if (!s) return
    setSaving(true); setError(''); setSaved(false)
    try {
      setS(await api.saveSettings({ max_streams: s.max_streams, default_quality: s.default_quality }))
      setSaved(true)
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Save failed')
    } finally {
      setSaving(false)
    }
  }

  const notAdded = (found ?? []).filter((f) => !devices.some((d) => d.host === f.LocalIP || d.DeviceID === f.DeviceID))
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
      {devices.length === 0 && <p className="text-sm text-muted">No HDHomeRun added yet. Enter its IP address below, or use Find devices.</p>}
      <div className="space-y-3" data-testid="device-list">
        {devices.map((d) => (
          <DeviceCard key={d.id} d={d} many={devices.length > 1} canRemove={!hostsLocked && !busy} onRemove={() => remove(d)} />
        ))}
      </div>

      {hostsLocked ? (
        <div className="space-y-2" data-testid="devices-locked">
          <div>
            <label className="label" htmlFor="host-0">IP address or hostname</label>
            <div className="space-y-2">
              {s.hdhomerun_hosts.map((h, i) => (
                <input key={i} id={`host-${i}`} className="input" value={h} disabled readOnly aria-label={`HDHomeRun ${i + 1} address`} />
              ))}
            </div>
          </div>
          <p className="text-xs text-muted flex items-center gap-1.5">
            <Lock className="w-3.5 h-3.5" /> Set by the HDHOMERUN_HOST environment variable or the Home Assistant app options; change it there to add or remove devices.
          </p>
        </div>
      ) : (
        <div className="space-y-2 text-sm">
          <form className="flex flex-wrap gap-2 items-end" onSubmit={(e) => { e.preventDefault(); add(address) }}>
            <div className="flex-1 min-w-[12rem]">
              <label className="label" htmlFor="new-host">IP address or hostname{devices.length > 0 && ' of another HDHomeRun'}</label>
              <input id="new-host" className="input" placeholder="192.168.1.101" value={address} onChange={(e) => setAddress(e.target.value)} autoCapitalize="none" autoCorrect="off" />
            </div>
            <button className="btn-primary" disabled={busy || !address.trim()}>
              {busy ? <Loader2 className="w-4 h-4 animate-spin" /> : <UserPlus className="w-4 h-4" />} Add device
            </button>
            <button type="button" className="btn-ghost" onClick={find} disabled={finding}>
              {finding ? <Loader2 className="w-4 h-4 animate-spin" /> : <Radar className="w-4 h-4" />} Find devices
            </button>
          </form>
          <p className="text-xs text-muted">Use <code className="font-mono">host:port</code> if a device isn't on port 80.</p>
          {found && (
            <div className="flex flex-wrap gap-2 items-center" data-testid="found-devices">
              {notAdded.length === 0 && <span className="text-muted text-xs">{found.length === 0 ? "None found — enter the IP from your router's device list." : 'No other devices found; every device found is already added.'}</span>}
              {notAdded.map((f) => (
                <button type="button" key={f.DeviceID} className="btn-ghost text-xs" disabled={busy} onClick={() => add(f.LocalIP)}>
                  <UserPlus className="w-3.5 h-3.5" /> Add {f.DeviceID} · {f.LocalIP}
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      <form className="space-y-4 border-t border-surface-4 pt-4" onSubmit={saveLimits}>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div>
            <label className="label" htmlFor="max">Tuner limit</label>
            <select id="max" className="input" value={s.max_streams} disabled={locked('max_streams')} onChange={(e) => setS({ ...s, max_streams: Number(e.target.value) })}>
              {capOptions.map((n) => <option key={n} value={n}>{n === CAP_NONE ? `No limit${totalTuners ? ` (all ${totalTuners} tuners)` : ''}` : n}</option>)}
            </select>
            <p className="text-xs text-muted mt-1">
              The most tuners OTADeck may use, in total across all devices; leave it at the total to use every tuner.
              Viewers on the same channel share one tuner, so this only limits how many different channels are open at once.
            </p>
          </div>
          <div>
            <label className="label" htmlFor="dq">Default quality</label>
            <select id="dq" className="input" value={s.default_quality} disabled={locked('default_quality')} onChange={(e) => setS({ ...s, default_quality: e.target.value as Quality })}>
              {(Object.keys(QUALITY_LABEL) as Quality[]).map((q) => <option key={q} value={q}>{QUALITY_LABEL[q]}</option>)}
            </select>
          </div>
        </div>
        {s.locked.length > 0 && <p className="text-xs text-muted">Greyed-out fields are set by environment variables or the Home Assistant app options.</p>}
        {error && <div className="text-sm text-danger" role="alert">{error}</div>}
        <div className="flex items-center gap-3">
          <button className="btn-primary" disabled={saving}>{saving ? <Loader2 className="w-4 h-4 animate-spin" /> : saved ? <Check className="w-4 h-4" /> : null} Save</button>
        </div>
      </form>
    </Section>
  )
}

/** One HDHomeRun as a collapsible card: summary in the header; Device ID, tuners and channel scan inside. */
function DeviceCard({ d, many, canRemove, onRemove }: { d: DeviceInfo; many: boolean; canRemove: boolean; onRemove: () => void }) {
  const { load } = useTv()
  // One device: open, as the page always was. Several: collapsed until asked.
  const [open, setOpen] = useState(!many)
  const [tuners, setTuners] = useState<Tuner[]>([])
  const [scanMsg, setScanMsg] = useState('')
  const [lineup, setLineup] = useState<LineupStatus | null>(null)
  const [scanning, setScanning] = useState(false)
  const scanStart = useRef(0)
  const seenRunning = useRef(false)
  const bodyId = `dev-${d.id.replace(/[^a-zA-Z0-9]/g, '-')}`
  const active = open && d.online

  // Once on open: pick up a scan that is already running (and read Source/SourceList).
  useEffect(() => {
    if (!active) return
    api.lineupStatus(d.id).then((st) => {
      setLineup(st)
      if (st.ScanInProgress) {
        scanStart.current = Date.now()
        seenRunning.current = true
        setScanning(true)
      }
    }).catch(() => {})
  }, [d.id, active])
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
    if (!active) return
    const poll = () => api.tuners(d.id).then((r) => setTuners(r.tuners)).catch(() => {})
    poll()
    const id = window.setInterval(poll, 5000)
    return () => window.clearInterval(id)
  }, [d.id, active])

  const title = d.FriendlyName ?? d.name
  const summary = [d.ModelNumber, d.host, d.online && d.TunerCount != null ? `${d.TunerCount} ${d.TunerCount === 1 ? 'tuner' : 'tuners'}` : null, d.FirmwareVersion ? `firmware ${d.FirmwareVersion}` : null]
    .filter(Boolean).join(' · ')

  return (
    <div className="rounded-lg border border-surface-4 bg-surface-2/40" data-testid="device-card">
      <div className="flex items-center gap-2 p-2 sm:p-3">
        <button
          type="button"
          className="flex-1 min-w-0 flex items-start gap-2 text-left rounded-md focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent"
          aria-expanded={open}
          aria-controls={bodyId}
          onClick={() => setOpen(!open)}
        >
          <ChevronRight className={`w-4 h-4 mt-1 shrink-0 text-muted transition-transform ${open ? 'rotate-90' : ''}`} />
          <span className="min-w-0">
            <span className="block font-medium break-words">
              {title}{' '}
              {d.online ? <span className="text-success text-xs">● Online</span> : <span className="text-danger text-xs">● Offline</span>}
              {d.firmware_update && <span className="ml-2 text-warning text-xs" data-testid="fw-badge">● Firmware update</span>}
            </span>
            <span className="block text-xs text-muted break-words">{summary || d.host}</span>
          </span>
        </button>
        {canRemove && (
          <button type="button" className="btn-ghost px-2 shrink-0" aria-label={`Remove ${title}`} title="Remove this device" onClick={onRemove}>
            <Trash2 className="w-4 h-4" /> <span className="hidden sm:inline">Remove</span>
          </button>
        )}
      </div>
      {open && (
        <div id={bodyId} className="border-t border-surface-4 p-3 space-y-3">
          {!d.online ? (
            <div className="text-sm text-muted">{d.error ?? "Can't reach this device right now."} Its channels come back when it is online again.</div>
          ) : (
            <>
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
              {d.firmware_update && (
                <div className="text-sm text-warning flex flex-wrap items-center gap-x-2">
                  <ArrowUpCircle className="w-4 h-4" /> {d.firmware_update === 'available' ? 'A firmware update' : `Firmware ${d.firmware_update}`} is ready.
                  <Link to="/settings/updates" className="text-accent hover:underline">Install and reboot in Updates</Link>
                </div>
              )}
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
                  <Scan className="w-4 h-4" /> Scan channels{many ? ` on ${title}` : ''}
                </button>
              </div>
              {scanning ? (
                <div className="text-xs text-muted flex items-center gap-1.5" role="status">
                  <Loader2 className="w-3 h-3 animate-spin" />
                  {lineup?.Progress != null && lineup?.Found != null ? `Scanning… ${lineup.Progress}% · ${lineup.Found} channels found` : lineup?.Progress != null ? `Scanning… ${lineup.Progress}%` : 'Scanning…'}
                </div>
              ) : scanMsg && <div className="text-xs text-muted" role="status">{scanMsg}</div>}
            </>
          )}
        </div>
      )}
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
  const many = (useTv((s) => s.device?.devices?.length) ?? 0) > 1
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
                  <div className="text-xs text-muted">
                    {many && viewers[0].device && <>on {viewers[0].device.name} · </>}1 tuner · {viewers.length} {viewers.length === 1 ? 'viewer' : 'viewers'}</div>
                </div>
                <button className="btn-danger px-2 py-1 text-xs" onClick={() => stopChannel(channel)} aria-label={`Stop channel ${channel} ${viewers[0].channel_name}`}>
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
                    <button className="btn-danger px-2 py-1 text-xs" onClick={() => stop(s)} aria-label={`Stop ${s.username}'s stream of ${s.channel} ${s.channel_name}`}>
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
              <button className="btn-danger px-2 py-1 text-xs" onClick={() => stop(s)} aria-label={`Stop ${s.channel} ${s.channel_name}`}>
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
docker compose run --rm -v "$PWD:/in" otadeck python -m backend.cli restore /in/otadeck-backup-<time>.zip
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
        Keep it private. OTADeck also saves a copy by itself before every upgrade that changes the database.
      </p>
      <a className="btn-primary inline-flex items-center gap-2" href={withBase('/api/system/backup')} download>
        <Download className="w-4 h-4" /> Download backup
      </a>
      <ConfigTransfer />
      <div className="text-sm space-y-2">
        <div className="font-medium">Restore</div>
        <p className="text-muted">
          Restoring is done on the server, and OTADeck must be stopped first (the restore command can't tell if it is
          still running). Put the downloaded file in the folder you run the commands from, and replace{' '}
          <code className="font-mono">&lt;time&gt;</code> with the time in its name
          (for example <code className="font-mono">otadeck-backup-20260101T120000Z.zip</code>).
        </p>
        <pre className="text-xs bg-surface-3 border border-surface-4 text-gray-200 rounded-lg p-3 font-mono whitespace-pre-wrap break-all">{RESTORE_COMMAND}</pre>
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
  const [guest, setGuest] = useState<Settings | null>(null)
  useEffect(() => { api.settings().then(setGuest).catch(() => {}) }, [])
  const saveGuest = (u: Partial<Settings>) =>
    api.saveSettings(u).then(setGuest).catch((e) => setError(e instanceof Error ? e.message : 'Failed'))

  async function run(fn: () => Promise<unknown>) {
    setError('')
    try { await fn(); await refresh() } catch (e) { setError(e instanceof Error ? e.message : 'Failed') }
  }

  const activeAdmins = users.filter((u) => u.role === 'admin' && u.is_active).length
  return (
    <Section title="Users">
      <ViewAsPanel />
      <ul className="divide-y divide-surface-4 -my-2">
        {users.map((u) => {
          const self = u.id === me?.id
          const lastAdmin = u.role === 'admin' && u.is_active && activeAdmins <= 1
          const lock = self ? "You can't do this to your own account" : lastAdmin ? "OTADeck needs at least one active admin" : undefined
          return (
          <li key={u.id} className="flex flex-wrap items-center gap-2 py-2.5 text-sm">
            <div className="flex-1 min-w-[8rem]">
              <span className={u.is_active ? '' : 'line-through text-muted'}>{u.username}</span>
              {self && <span className="text-xs text-muted"> (you)</span>}
              <span className={`text-xs ml-2 ${u.two_factor ? 'text-accent' : 'text-muted'}`} data-testid={`2fa-${u.two_factor ? 'on' : 'off'}-${u.username}`}>{u.two_factor ? '2FA on' : '2FA off'}</span>
              {lock && <div className="text-xs text-muted">{self ? "You can't change your own role, disable or delete your own account." : 'The last active admin can\'t be changed.'}</div>}
            </div>
            <select
              className="input w-auto py-1"
              aria-label={`Role of ${u.username}`}
              value={u.role}
              disabled={!!lock}
              title={lock}
              onChange={(e) => run(() => api.updateUser(u.id, { role: e.target.value as Role }))}
            >
              <option value="viewer">Viewer</option>
              <option value="admin">Admin</option>
            </select>
            <button
              className="btn-ghost px-2 py-1 text-xs"
              disabled={!!lock && u.is_active}
              title={u.is_active ? lock : undefined}
              onClick={() => run(() => api.updateUser(u.id, { is_active: !u.is_active }))}
            >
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
            {u.two_factor && !self && (
              <button
                className="btn-ghost px-2 py-1 text-xs"
                onClick={() => {
                  if (window.confirm(`Turn off two-factor for ${u.username}? They can set it up again after signing in.`)) {
                    run(() => api.resetTwoFactor(u.id))
                  }
                }}
              >
                Reset 2FA
              </button>
            )}
            <button
              className="icon-btn text-danger disabled:opacity-40"
              aria-label={`Delete ${u.username}`}
              disabled={!!lock}
              title={lock}
              onClick={() => window.confirm(`Delete ${u.username}?`) && run(() => api.deleteUser(u.id))}
            >
              <Trash2 className="w-4 h-4" />
            </button>
          </li>
          )
        })}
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
      {guest && (
        <div className="border-t border-surface-4 pt-4 space-y-3" data-testid="guest-settings">
          <label className="flex items-start gap-3 text-sm">
            <input
              type="checkbox"
              role="switch"
              className="mt-1"
              aria-label="Guest access"
              checked={!!guest.guest_access}
              disabled={guest.locked.includes('guest_access')}
              onChange={(e) => saveGuest({ guest_access: e.target.checked })}
            />
            <span>
              <span className="font-medium">Guest access</span>
              {guest.locked.includes('guest_access') && <span className="text-xs text-muted"> (set by GUEST_ACCESS)</span>}
              <span className="block text-xs text-muted">
                Adds a "Watch as guest" button to the sign-in page. Guests can watch, but have no account, playlists or settings, and never take the last free tuner from signed-in users. Turning this off signs every guest out and stops their streams.
              </span>
            </span>
          </label>
          {guest.guest_access && (
            <div>
              <label className="label" htmlFor="guest-tuners">Tuners guests may use</label>
              <input
                id="guest-tuners"
                type="number"
                min={1}
                max={32}
                className="input w-24"
                defaultValue={guest.guest_tuners ?? 1}
                key={guest.guest_tuners}
                onBlur={(e) => {
                  const n = Math.max(1, Math.min(32, Math.round(Number(e.target.value) || 1)))
                  if (n !== guest.guest_tuners) saveGuest({ guest_tuners: n })
                }}
              />
              <p className="text-xs text-muted mt-1">How many different channels guests can watch at once. Guests who join a channel that is already playing use no extra tuner.</p>
            </div>
          )}
        </div>
      )}
      {guest && (
        <label className="flex items-start gap-3 text-sm border-t border-surface-4 pt-4">
          <input
            type="checkbox"
            role="switch"
            className="mt-1"
            aria-label="Require two-factor for admins"
            checked={!!guest.require_2fa_admins}
            onChange={(e) => saveGuest({ require_2fa_admins: e.target.checked })}
          />
          <span>
            <span className="font-medium">Require two-factor for admins</span>
            <span className="block text-xs text-muted">
              An admin without two-factor sign-in is asked to set it up right after signing in and can't use OTADeck until they do. Turn it on only after setting up your own.
            </span>
          </span>
        </label>
      )}
      {error && <div className="text-sm text-danger">{error}</div>}
      <p className="text-xs text-muted">Viewers can watch and use the guide. Admins can also change device settings, stop streams and manage users.</p>
    </Section>
  )
}
