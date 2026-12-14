/** Languages the player can name. Broadcasts use ISO 639-2 (eng, fre/fra…); the server sends ISO 639-1 (en, fr…). */
export const LANGUAGES: { code: string; name: string; alt: string[] }[] = [
  { code: 'en', name: 'English', alt: ['eng'] },
  { code: 'fr', name: 'Français', alt: ['fre', 'fra'] },
  { code: 'es', name: 'Español', alt: ['spa'] },
  { code: 'de', name: 'Deutsch', alt: ['ger', 'deu'] },
  { code: 'it', name: 'Italiano', alt: ['ita'] },
  { code: 'pt', name: 'Português', alt: ['por'] },
  { code: 'zh', name: '中文', alt: ['chi', 'zho'] },
  { code: 'ja', name: '日本語', alt: ['jpn'] },
  { code: 'ko', name: '한국어', alt: ['kor'] },
  { code: 'ru', name: 'Русский', alt: ['rus'] },
  { code: 'vi', name: 'Tiếng Việt', alt: ['vie'] },
]

/** "fre" / "fra" / "fr-CA" → "fr"; unknown codes come back lower-cased and trimmed to the primary subtag. */
export function normLang(code: string | undefined | null): string {
  const c = (code ?? '').toLowerCase().split(/[-_]/)[0]
  return LANGUAGES.find((l) => l.code === c || l.alt.includes(c))?.code ?? c
}

export function langName(code: string | undefined | null): string {
  const c = normLang(code)
  return LANGUAGES.find((l) => l.code === c)?.name ?? (c ? c.toUpperCase() : '')
}

export interface AudioTrackInfo { id: string; label: string; lang: string }

/** Index of the track to start on for a preferred language ('' = the broadcast's own default), or -1. */
export function preferredTrack(tracks: { lang: string }[], preferred: string): number {
  if (!preferred) return -1
  return tracks.findIndex((t) => normLang(t.lang) === preferred)
}

/** Caption track names: "English", and "Français (CC3)" when the language is known; plain "CC1" when it isn't. */
export function captionLabels(tracks: { label: string; language: string }[]): string[] {
  const seen = new Set<string>()
  return tracks.map((t, i) => {
    const name = langName(t.language)
    const raw = /^(CC\d|Service\s*\d+)$/i.test(t.label) ? t.label.toUpperCase() : ''
    if (!name) return t.label || `Track ${i + 1}`
    const label = raw && (seen.has(name) || i > 0) ? `${name} (${raw})` : name
    seen.add(name)
    return label
  })
}
