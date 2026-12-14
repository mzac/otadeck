import { Permission } from '../api'
import { useAuth } from '../store/auth'

/** What the signed-in principal may do, as told by /api/auth/me. Only hides things: the server enforces. */
export function useCan() {
  const permissions = useAuth((s) => s.user?.permissions)
  return (p: Permission) => !!permissions?.includes(p)
}
