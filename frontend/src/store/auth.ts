import { create } from 'zustand'
import { withBase } from '../base'
import { api, ApiError, setUnauthorizedHandler, User, ViewAsRole } from '../api'

interface AuthState {
  user: User | null
  initialized: boolean
  /** The server can't be reached right now (restart, upgrade, network). */
  offline: boolean
  fetchMe: () => Promise<void>
  /** Resolves to a ticket when a second step (authenticator code) is needed, else null (signed in). */
  login: (username: string, password: string) => Promise<string | null>
  loginCode: (ticket: string, code: string) => Promise<void>
  guestLogin: () => Promise<void>
  logout: () => Promise<void>
  /** Admins: start (role) or leave (null) "View as". Reloads so every page starts clean. */
  viewAs: (role: ViewAsRole | null) => Promise<void>
  setUser: (user: User) => void
}

export const useAuth = create<AuthState>((set) => ({
  user: null,
  initialized: false,
  offline: false,
  fetchMe: async () => {
    // Only a real "not signed in" answer means signed out. If the server is
    // restarting or unreachable, keep retrying (1 s, 2 s, 4 s ... every 10 s)
    // instead of sending a still-signed-in user to the login page.
    for (let attempt = 0; ; attempt++) {
      try {
        set({ user: await api.me(), initialized: true, offline: false })
        return
      } catch (e) {
        if (e instanceof ApiError && (e.status === 401 || e.status === 403)) {
          set({ user: null, initialized: true, offline: false })
          return
        }
        set({ offline: true })
        await new Promise((r) => window.setTimeout(r, Math.min(10_000, 1000 * 2 ** attempt)))
      }
    }
  },
  login: async (username, password) => {
    const res = await api.login(username, password)
    if ('two_factor_required' in res) return res.ticket
    set({ user: res.user })
    return null
  },
  loginCode: async (ticket, code) => {
    const res = await api.loginTwoFactor(ticket, code)
    set({ user: res.user })
  },
  guestLogin: async () => {
    const res = await api.guestLogin()
    set({ user: res.user })
  },
  logout: async () => {
    await api.logout().catch(() => {})
    set({ user: null })
  },
  viewAs: async (role) => {
    if (role) await api.viewAs(role)
    else await api.exitViewAs()
    window.location.assign(withBase(role ? '/' : '/settings/users'))
  },
  setUser: (user) => set({ user }),
}))

setUnauthorizedHandler(() => {
  if (useAuth.getState().user) useAuth.setState({ user: null })
})
