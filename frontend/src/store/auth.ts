import { create } from 'zustand'
import { api, setUnauthorizedHandler, User } from '../api'

interface AuthState {
  user: User | null
  initialized: boolean
  fetchMe: () => Promise<void>
  login: (username: string, password: string) => Promise<void>
  logout: () => Promise<void>
  setUser: (user: User) => void
}

export const useAuth = create<AuthState>((set) => ({
  user: null,
  initialized: false,
  fetchMe: async () => {
    try {
      set({ user: await api.me(), initialized: true })
    } catch {
      set({ user: null, initialized: true })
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
