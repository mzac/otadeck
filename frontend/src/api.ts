import { withBase } from './base'

// Typed fetch client for the OTADeck API. Auth is an httpOnly cookie, so
// every request just needs `credentials: 'include'`.

export class ApiError extends Error {
  constructor(message: string, public status: number) {
    super(message)
  }
}

let onUnauthorized: (() => void) | null = null

/** Called (idempotently) when a request other than login/me/setup returns 401. */
export function setUnauthorizedHandler(fn: (() => void) | null) {
  onUnauthorized = fn
}

const AUTH_EXEMPT = ['/api/auth/login', '/api/auth/me', '/api/auth/setup']

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const res = await fetch(withBase(path), {
    ...options,
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', ...options.headers },
  })
  if (!res.ok) {
    if (res.status === 401 && !AUTH_EXEMPT.some((p) => path === p || path.startsWith(p + '?'))) onUnauthorized?.()
    let msg = `Request failed (${res.status})`
    try {
      const body = await res.json()
      if (typeof body.detail === 'string') msg = body.detail
      else if (Array.isArray(body.detail)) msg = body.detail.map((d: { msg?: string }) => d.msg).join('; ')
    } catch { /* not JSON */ }
    throw new ApiError(msg, res.status)
  }
  if (res.status === 204) return undefined as T
  return res.json()
}

const json = (method: string, body?: unknown): RequestInit => ({ method, body: body === undefined ? undefined : JSON.stringify(body) })

// ── Types ────────────────────────────────────────────────────────────────────

export interface ConfigPreview {
  mode: string
  can_apply: boolean
  warnings: string[]
  users: { add: string[]; update: string[]; keep: string[]; remove: string[]; protected: string[]; skipped: string[]; new_without_password: string[] }
  settings: { change: { key: string; from: unknown; to: unknown }[]; skipped: { key: string; reason: string }[] }
}
export interface ConfigImportResult {
  backup: string | null
  added: string[]
  updated: string[]
  removed: string[]
  settings_changed: string[]
  new_passwords: { username: string; password: string }[]
}

export type Role = 'admin' | 'viewer'
export type ViewAsRole = 'viewer' | 'guest'
export type Permission = 'watch' | 'favorites' | 'playlists' | 'streams' | 'account' | 'preferences' | 'device_info' | 'admin'
export type Quality = 'low' | 'medium' | 'high'

export interface User {
  /** null for a guest session (no account) */
  id: number | null
  username: string
  kind: 'user' | 'guest'
  /** effective role (what the server enforces right now) */
  role: Role | 'guest'
  real_role: Role
  is_admin: boolean
  /** set while an admin is viewing as another role */
  view_as: ViewAsRole | null
  permissions: Permission[]
  /** guests only: tiles they may have open at once */
  guest_tile_limit?: number
  must_change_password: boolean
  two_factor: boolean
  /** signed in with single sign-on */
  sso?: boolean
  /** signed in by Home Assistant Ingress */
  ha?: boolean
  /** an admin who must set up two-factor before using the app */
  two_factor_setup_required: boolean
  favorites: string[]
}

export interface OidcSettings {
  issuer: string; client_id: string; scopes: string; button_label: string
  auto_create: boolean; default_role: string; admin_groups: string; allowed_groups: string
  username_claim: string; groups_claim: string; link_users: boolean; hide_password: boolean
  client_secret_set: boolean; locked: string[]; enabled: boolean
  redirect_uri: string; can_hide_password: boolean; local_login: boolean
}

export interface ManagedUser { id: number; username: string; role: Role; is_active: boolean; two_factor: boolean }

export type LoginResult = { user: User } | { two_factor_required: true; ticket: string }
export interface TwoFactorSetup { secret: string; otpauth_uri: string; qr_svg: string }

export interface Channel {
  GuideNumber: string
  GuideName: string
  HD?: number
  Favorite?: number
  DRM?: number
  VideoCodec?: string
  AudioCodec?: string
  /** ids of the devices that carry the channel */
  devices?: string[]
  /** false while every device carrying it is unreachable */
  available?: boolean
}

export interface Program {
  StartTime: number
  EndTime: number
  Title: string
  EpisodeTitle?: string
  Synopsis?: string
  ImageURL?: string
  OriginalAirdate?: number
  Filter?: string[]
}

export interface GuideChannel {
  GuideNumber: string
  GuideName: string
  ImageURL?: string
  Guide: Program[]
}

/** One HDHomeRun of the pool. `id` is its address ("host" or "host:port"). */
export interface DeviceInfo {
  id: string
  host: string
  name: string
  online: boolean
  error?: string
  /** idle tuners according to the device itself (TVs and other apps count as busy) */
  free?: number | null
  FriendlyName?: string
  ModelNumber?: string
  FirmwareVersion?: string
  DeviceID?: string
  TunerCount?: number
  firmware_update?: string | null
  BaseURL?: string
}

export interface Device {
  configured: boolean
  /** every configured HDHomeRun; the fields below are the first reachable one's */
  devices?: DeviceInfo[]
  online?: boolean
  error?: string
  host?: string
  FriendlyName?: string
  ModelNumber?: string
  FirmwareVersion?: string
  DeviceID?: string
  TunerCount?: number
  UpgradeAvailable?: number | string
  /** Firmware version waiting to be installed, "available" on older models, or null. */
  firmware_update?: string | null
  BaseURL?: string
}

export interface VersionInfo {
  version: string
  /** false for "dev" builds, which can't be compared with releases */
  release_build: boolean
  check_enabled: boolean
  latest: { version: string; name?: string; url?: string; published_at?: string } | null
  update_available: boolean
}

export interface Tuner {
  number: number
  /** id of the device this tuner belongs to */
  device?: string
  VctNumber?: string
  VctName?: string
  SignalStrengthPercent?: number
  SignalQualityPercent?: number
  SymbolQualityPercent?: number
  TargetIP?: string
  NetworkRate?: number
}

export interface LineupStatus {
  ScanInProgress?: number
  ScanPossible?: number
  Progress?: number
  Found?: number
  Source?: string
  SourceList?: string[]
}

export interface SourceInfo {
  codec: string
  codec_label: string
  width: number
  height: number
  fps: number | null
  interlaced: boolean
  /** "4K", "1080i", "720p"… */
  label: string
  audio_codec: string | null
  audio_channels: number | null
}

export interface StreamInfo {
  id: string
  username: string
  channel: string
  channel_name: string
  /** "source" = original broadcast passed through to an external app */
  quality: Quality | 'source'
  /** set when the server put you on another quality because its transcoders are busy */
  requested_quality?: Quality | null
  /** audio codec the server can't decode (ATSC 3.0 "AC-4"): the channel plays without sound */
  audio_unsupported?: string | null
  started_at: number
  running: boolean
  error: string | null
  /** "hls" = a browser tile, "direct" = an external player via an M3U link */
  kind: 'hls' | 'direct'
  playlist: string | null
  source: SourceInfo | null
  /** how many OTHER viewers are on the same channel (one tuner serves them all) */
  shared_with: number
  /** a guest's tile (admins see "Guest (address)" as the username) */
  guest?: boolean
  /** the HDHomeRun serving this channel; admins only (null for everyone else) */
  device?: { id: string; name: string } | null
}

export interface StreamsResponse {
  active: number
  tuners_in_use: number
  /** idle tuners summed over the devices; null = unknown */
  tuners_free: number | null
  viewers: number
  limit: number
  devices: { id: string; name: string; host: string; online: boolean; tuners: number | null; in_use: number; free: number | null }[]
  streams: StreamInfo[]
  /** your streams that were ended on purpose, with the reason to show */
  ended?: { id: string; reason: string }[]
}

export interface PlaylistInfo {
  enabled: boolean
  key?: string
  links?: { channels: string; favorites: string; guide: string; stream_base: string }
}

export interface Settings {
  /** one "host" or "host:port" per HDHomeRun */
  hdhomerun_hosts: string[]
  hdhomerun_host: string
  hdhomerun_port: number
  max_streams: number
  default_quality: Quality
  /** admins only */
  guest_access?: boolean
  guest_tuners?: number
  require_2fa_admins?: boolean
  locked: string[]
  version: string
}

// ── Endpoints ────────────────────────────────────────────────────────────────

export const api = {
  login: (username: string, password: string) => request<LoginResult>('/api/auth/login', json('POST', { username, password })),
  loginTwoFactor: (ticket: string, code: string) =>
    request<{ user: User; recovery_codes_left: number }>('/api/auth/login/2fa', json('POST', { ticket, code })),
  twoFactorStatus: () => request<{ enabled: boolean; recovery_codes_left: number; required: boolean }>('/api/auth/2fa'),
  twoFactorSetup: () => request<TwoFactorSetup>('/api/auth/2fa/setup', json('POST')),
  twoFactorEnable: (code: string) => request<{ recovery_codes: string[] }>('/api/auth/2fa/enable', json('POST', { code })),
  twoFactorRecoveryCodes: (code: string) => request<{ recovery_codes: string[] }>('/api/auth/2fa/recovery-codes', json('POST', { code })),
  twoFactorDisable: (password: string, code: string) => request('/api/auth/2fa/disable', json('POST', { password, code })),
  resetTwoFactor: (id: number, own?: { password: string; code: string }) => request<ManagedUser>(`/api/users/${id}/reset-2fa`, json('POST', own)),
  viewAs: (role: ViewAsRole) => request<User>('/api/auth/view-as', json('POST', { role })),
  exitViewAs: () => request<User>('/api/auth/view-as/exit', json('POST')),
  logout: () => request('/api/auth/logout', json('POST')),
  /** Public: first-run default credentials, or null once they've been changed. */
  setupHint: () => request<{ default_login: { username: string; password: string } | null; guest_access: boolean; sso: { label: string; hide_password: boolean } | null }>('/api/auth/setup'),
  guestLogin: () => request<{ user: User }>('/api/auth/guest', json('POST')),
  me: () => request<User>('/api/auth/me'),
  changePassword: (current_password: string, new_password: string) =>
    request('/api/auth/password', json('PUT', { current_password, new_password })),
  saveFavorites: (favorites: string[]) => request<User>('/api/auth/preferences', json('PUT', { favorites })),

  device: () => request<Device>('/api/tv/device'),
  channels: () => request<{ channels: Channel[] }>('/api/tv/channels'),
  streamSignal: (sid: string) => request<{ tuner: Tuner | null }>(`/api/streams/${sid}/signal`),
  tuners: (device?: string) => request<{ tuners: Tuner[] }>(`/api/tv/tuners${device ? `?device=${encodeURIComponent(device)}` : ''}`),
  guide: (start?: number) =>
    request<{ guide: GuideChannel[]; unavailable?: boolean; reason?: string }>(`/api/tv/guide${start ? `?start=${start}` : ''}`),
  lineupStatus: (device: string) => request<LineupStatus>(`/api/tv/devices/${encodeURIComponent(device)}/lineup_status`),
  scan: (device: string) => request(`/api/tv/devices/${encodeURIComponent(device)}/scan`, json('POST')),
  installFirmware: (device: string) => request<{ ok: boolean }>(`/api/tv/devices/${encodeURIComponent(device)}/firmware/install`, json('POST')),
  version: () => request<VersionInfo>('/api/system/version'),
  /** Server clock for synced playback, plus the shared delay behind live every viewer aims at. */
  serverTime: () => request<{ now_ms: number; target_latency_s: number }>('/api/time'),
  diagnostics: () => request<Record<string, any>>('/api/system/diagnostics'),

  streams: () => request<StreamsResponse>('/api/streams'),
  /** Browser tiles always get an HLS playlist. */
  startStream: (channel: string, quality?: Quality) =>
    request<StreamInfo & { kind: 'hls'; playlist: string }>('/api/streams', json('POST', { channel, quality })),
  stopStream: (id: string) => request(`/api/streams/${id}`, json('DELETE')),
  keepalive: (id: string) => request(`/api/streams/${id}/keepalive`, json('POST')),
  /** Admin: stop every viewer of a channel. */
  stopChannel: (channel: string) => request(`/api/streams/channel/${encodeURIComponent(channel)}/stop`, json('POST')),
  /** Fire-and-forget stop that survives the page unloading. */
  stopStreamBeacon: (id: string) => {
    const url = withBase(`/api/streams/${id}/stop`)
    if (!navigator.sendBeacon?.(url)) fetch(url, { method: 'POST', credentials: 'include', keepalive: true }).catch(() => {})
  },

  configImportPreview: (config: unknown, mode: string, overwrite_users: boolean) =>
    request<ConfigPreview>('/api/system/config/import/preview', json('POST', { config, mode, overwrite_users })),
  configImport: (config: unknown, mode: string, overwrite_users: boolean) =>
    request<ConfigImportResult>('/api/system/config/import', json('POST', { config, mode, overwrite_users })),

  settings: () => request<Settings>('/api/settings'),
  saveSettings: (s: Partial<Settings>) => request<Settings>('/api/settings', json('PUT', s)),
  oidcSettings: () => request<OidcSettings>('/api/settings/oidc'),
  saveOidcSettings: (s: Record<string, unknown>) => request<OidcSettings>('/api/settings/oidc', json('PUT', s)),
  discoverDevices: () => request<{ devices: { DeviceID: string; LocalIP: string }[] }>('/api/settings/discover'),

  playlists: () => request<PlaylistInfo>('/api/playlists'),
  createPlaylistKey: () => request<PlaylistInfo>('/api/playlists/key', json('POST')),
  deletePlaylistKey: () => request<PlaylistInfo>('/api/playlists/key', json('DELETE')),

  users: () => request<{ users: ManagedUser[] }>('/api/users'),
  createUser: (username: string, password: string, role: Role) => request<ManagedUser>('/api/users', json('POST', { username, password, role })),
  updateUser: (id: number, u: { role?: Role; is_active?: boolean; password?: string }) => request<ManagedUser>(`/api/users/${id}`, json('PUT', u)),
  deleteUser: (id: number) => request(`/api/users/${id}`, json('DELETE')),
}
