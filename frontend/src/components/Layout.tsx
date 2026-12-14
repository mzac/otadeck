import { useEffect } from 'react'
import { Link, NavLink, Outlet, useLocation } from 'react-router-dom'
import { ArrowUpCircle, Eye, CalendarDays, CircleHelp, Moon, MonitorPlay, Settings, Sun } from 'lucide-react'
import { useTheme } from '../store/theme'
import { startEvents } from '../lib/events'
import { useTv } from '../store/tv'
import { useAuth } from '../store/auth'
import { ChangePasswordModal } from './ChangePasswordModal'
import { ForcedTwoFactorSetup } from './TwoFactor'
import { Logo } from './Logo'
import { AccountMenu } from './AccountMenu'
import { NoteHost } from '../lib/tileLimit'

const NAV = [
  { to: '/', label: 'Watch', icon: MonitorPlay, end: true },
  { to: '/guide', label: 'Guide', icon: CalendarDays, end: false },
  { to: '/settings', label: 'Settings', icon: Settings, end: false },
  { to: '/help', label: 'Help', icon: CircleHelp, end: false },
]

export function Layout() {
  const { theme, toggle } = useTheme()
  const load = useTv((s) => s.load)
  const { activeStreams, streamLimit, tunersFree, viewers, refreshStreams, device, version, loadVersion } = useTv()
  const user = useAuth((s) => s.user)
  const viewAs = useAuth((s) => s.viewAs)
  const { pathname } = useLocation()

  useEffect(() => { load() }, [load])
  const isGuest = user?.kind === 'guest' && user.id === null
  const logout = useAuth((s) => s.logout)
  useEffect(() => { if (user?.permissions.includes('device_info')) loadVersion() }, [loadVersion, user])

  // Keep guide/channels fresh in long-open tabs.
  useEffect(() => {
    const GUIDE_MS = 15 * 60_000
    const DEVICE_MS = 5 * 60_000
    const tick = window.setInterval(() => useTv.getState().loadGuide(), GUIDE_MS)
    const onVisible = () => {
      if (document.visibilityState !== 'visible') return
      const s = useTv.getState()
      const now = Date.now()
      if (now - s.guideLoadedAt > GUIDE_MS) s.loadGuide()
      if (now - s.deviceLoadedAt > DEVICE_MS) s.load(true)
    }
    document.addEventListener('visibilitychange', onVisible)
    return () => { window.clearInterval(tick); document.removeEventListener('visibilitychange', onVisible) }
  }, [])

  // Admins get a nudge when TunerDeck or the HDHomeRun firmware can be updated.
  const updates = [
    version?.update_available && version.latest ? `TunerDeck ${version.latest.version}` : null,
    // one entry per device with a firmware update waiting
    ...(device?.devices ?? []).filter((d) => d.firmware_update).map((d) => `${d.FriendlyName ?? d.name} firmware`),
  ].filter(Boolean)
  const showUpdateBadge = !!user?.is_admin && updates.length > 0

  // Leaving Watch stops its players (frees tuners); re-count once they've stopped.
  useEffect(() => {
    // The event stream normally does this; the poll is only the fallback while it is down.
    const once = window.setTimeout(refreshStreams, 1500)
    const every = window.setInterval(() => { if (!useTv.getState().sseConnected) refreshStreams() }, 15_000)
    return () => { window.clearTimeout(once); window.clearInterval(every) }
  }, [pathname, refreshStreams])

  // Live updates: tuner counter, LIVE badges and dimming follow other people's streams without polling.
  useEffect(() => startEvents(), [])

  return (
    <div className="h-[100dvh] flex flex-col">
      {user?.view_as && (
        <div className="pt-safe flex-shrink-0 bg-warning text-black" role="status">
          <div className="min-h-9 px-3 py-1.5 flex items-center justify-center gap-2 text-sm font-medium">
            <Eye className="w-4 h-4 flex-shrink-0" />
            <span>Viewing as {user.view_as}</span>
            <span aria-hidden>·</span>
            <button className="underline underline-offset-2 font-semibold" onClick={() => viewAs(null)}>Exit</button>
          </div>
        </div>
      )}
      {isGuest && (
        <div className="pt-safe flex-shrink-0 bg-accent/15 border-b border-accent/30" role="status">
          <div className="min-h-9 px-3 py-1.5 flex items-center justify-center gap-2 text-sm">
            <Eye className="w-4 h-4 flex-shrink-0 text-accent" />
            <span>Watching as a guest</span>
            <span aria-hidden>·</span>
            <button className="underline underline-offset-2 font-semibold" onClick={logout}>Sign in</button>
          </div>
        </div>
      )}
      <header className={`${user?.view_as || isGuest ? '' : 'pt-safe '}flex-shrink-0 border-b border-surface-4 bg-surface-1`}>
        <div className="h-14 px-3 sm:px-4 flex items-center gap-4">
          <Logo />
          <nav className="hidden sm:flex items-center gap-1 ml-4">
            {NAV.map(({ to, label, icon: Icon, end }) => (
              <NavLink
                key={to}
                to={to}
                end={end}
                className={({ isActive }) =>
                  `flex items-center gap-2 px-3 py-1.5 rounded-md text-sm font-medium transition-colors ${
                    isActive ? 'bg-surface-3 text-gray-100' : 'text-muted hover:text-gray-100'
                  }`
                }
              >
                <Icon className="w-4 h-4" /> {label}
              </NavLink>
            ))}
          </nav>
          <div className="ml-auto flex items-center gap-2">
            {showUpdateBadge && (
              <Link
                to="/settings/updates"
                className="inline-flex items-center gap-1.5 text-xs px-2 py-1 rounded-full border border-warning/50 text-warning hover:bg-warning/10"
                title={`Update available: ${updates.join(', ')}`}
              >
                <ArrowUpCircle className="w-3.5 h-3.5" />
                <span className="hidden sm:inline">Update available</span>
              </Link>
            )}
            <span
              className={`text-xs px-2 py-1 rounded-full border tabular-nums ${
                activeStreams >= streamLimit ? 'border-warning/50 text-warning' : 'border-surface-4 text-muted'
              }`}
              title={`Tuners TunerDeck is using (all users) out of the most it may use. Viewers on the same channel share one tuner.${tunersFree != null ? ` Your HDHomeRun${(device?.devices?.length ?? 1) > 1 ? 's have' : ' has'} ${tunersFree} ${tunersFree === 1 ? 'tuner' : 'tuners'} free right now, counting TVs and other apps.` : ''}`}
            >
              {activeStreams}/{streamLimit}
              <span className="hidden sm:inline"> tuners</span>
              {viewers > activeStreams && (
                <>
                  {' · '}
                  {viewers}
                  <span className="hidden sm:inline"> viewers</span>
                </>
              )}
            </span>
            <button className="icon-btn" onClick={toggle} aria-label="Toggle theme">
              {theme === 'dark' ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
            </button>
            <AccountMenu />
          </div>
        </div>
      </header>

      <main className="flex-1 min-h-0 overflow-hidden">
        <Outlet />
      </main>

      {/* Phone tab bar */}
      <nav className="sm:hidden flex-shrink-0 border-t border-surface-4 bg-surface-1 pb-safe grid grid-cols-4">
        {NAV.map(({ to, label, icon: Icon, end }) => (
          <NavLink
            key={to}
            to={to}
            end={end}
            className={({ isActive }) =>
              `flex flex-col items-center gap-0.5 py-2 text-[11px] font-medium ${isActive ? 'text-accent' : 'text-muted'}`
            }
          >
            <Icon className="w-5 h-5" /> {label}
          </NavLink>
        ))}
      </nav>

      <NoteHost />
      {user?.must_change_password && <ChangePasswordModal forced />}
      {user?.two_factor_setup_required && !user.must_change_password && <ForcedTwoFactorSetup />}
    </div>
  )
}
