import { create } from 'zustand'
import { api, ApiError, setUnauthorizedHandler, User } from '../api'

interface AuthState {
  user: User | null
  initialized: boolean
  /** The server can't be reached right now (restart, upgrade, network). */
  offline: boolean
  fetchMe: () => Promise<void>
  login: (username: string, password: string) => Promise<void>
  logout: () => Promise<void>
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
    set({ user: res.user })
  },
  logout: async () => {
    await api.logout().catch(() => {})
    set({ user: null })
  },
  setUser: (user) => set({ user }),
}))

setUnauthorizedHandler(() => {
  if (useAuth.getState().user) useAuth.setState({ user: null })
})
