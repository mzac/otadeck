import { useEffect } from 'react'
import { BrowserRouter, Navigate, useLocation, Route, Routes } from 'react-router-dom'
import { Loader2 } from 'lucide-react'
import { useAuth } from './store/auth'
import { Layout } from './components/Layout'
import { LoginPage } from './pages/Login'
import { WatchPage } from './pages/Watch'
import { GuidePage } from './pages/Guide'
import { SettingsPage } from './pages/Settings'
import { HelpPage } from './pages/Help'

function RequireAuth({ children }: { children: React.ReactNode }) {
  const { user, initialized } = useAuth()
  if (!initialized) {
    return <div className="h-[100dvh] flex items-center justify-center text-muted"><Loader2 className="w-6 h-6 animate-spin" /></div>
  }
  const { pathname, search } = useLocation()
  // Carry a bookmarked /?ch=5.1 through sign-in (channel number only).
  const ch = pathname === '/' ? new URLSearchParams(search).get('ch') : null
  const to = ch ? `/login?ch=${encodeURIComponent(ch)}` : '/login'
  return user ? <>{children}</> : <Navigate to={to} replace />
}

export default function App() {
  const fetchMe = useAuth((s) => s.fetchMe)
  useEffect(() => { fetchMe() }, [fetchMe])

  return (
    <BrowserRouter>
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route path="/" element={<RequireAuth><Layout /></RequireAuth>}>
          <Route index element={<WatchPage />} />
          <Route path="guide" element={<GuidePage />} />
          <Route path="settings" element={<SettingsPage />} />
          <Route path="settings/:section" element={<SettingsPage />} />
          <Route path="help" element={<HelpPage />} />
        </Route>
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </BrowserRouter>
  )
}
