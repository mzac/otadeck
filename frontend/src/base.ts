// TunerDeck can be served under a path prefix (Home Assistant Ingress). The server writes <base href> into
// index.html ("/" normally, "/api/hassio_ingress/<token>/" under Ingress); every absolute app path goes through here.

const href = typeof document !== 'undefined' ? document.querySelector('base')?.getAttribute('href') : null

/** "" at the root, otherwise the prefix without a trailing slash. */
export const BASE = (href ?? '/').replace(/\/+$/, '')

/** "/api/x" -> "<prefix>/api/x"; anything that is not an absolute app path (full URLs, blobs) is returned unchanged. */
export const withBase = (path: string) => (path.startsWith('/') && !path.startsWith('//') ? BASE + path : path)
