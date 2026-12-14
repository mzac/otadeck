import type { CSSProperties } from 'react'

/** How our CaptionOverlay draws captions. A device preference (see store/watch.ts). */
export type CaptionSize = 'small' | 'medium' | 'large' | 'xlarge'
export type CaptionColor = 'white' | 'yellow' | 'cyan' | 'green'
export type CaptionEdge = 'shadow' | 'outline' | 'raised' | 'depressed' | 'none'
export type CaptionBackground = 'none' | 'translucent' | 'black'
export type CaptionFont = 'sans' | 'serif' | 'mono' | 'casual' | 'smallcaps'

export interface CaptionStyle {
  size: CaptionSize
  color: CaptionColor
  edge: CaptionEdge
  background: CaptionBackground
  font: CaptionFont
}

export const DEFAULT_CAPTION_STYLE: CaptionStyle = {
  size: 'large',
  color: 'white',
  edge: 'shadow',
  background: 'none',
  font: 'sans',
}

export const CAPTION_OPTIONS = {
  size: [['small', 'Small'], ['medium', 'Medium'], ['large', 'Large'], ['xlarge', 'Extra large']],
  color: [['white', 'White'], ['yellow', 'Yellow'], ['cyan', 'Cyan'], ['green', 'Green']],
  edge: [['shadow', 'Drop shadow'], ['outline', 'Outline'], ['raised', 'Raised'], ['depressed', 'Depressed'], ['none', 'None']],
  background: [['none', 'None'], ['translucent', 'Semi-transparent black'], ['black', 'Black']],
  font: [['sans', 'Sans-serif'], ['serif', 'Serif'], ['mono', 'Monospace'], ['casual', 'Casual'], ['smallcaps', 'Small caps']],
} as const satisfies Record<keyof CaptionStyle, readonly (readonly [string, string])[]>

const SCALE: Record<CaptionSize, number> = { small: 0.6, medium: 0.8, large: 1, xlarge: 1.3 }
const COLOR: Record<CaptionColor, string> = { white: '#ffffff', yellow: '#ffff00', cyan: '#00ffff', green: '#00ff00' }
const EDGE: Record<CaptionEdge, string> = {
  // Soft dark glow plus a slight drop shadow: readable on any picture.
  shadow: '0 0 0.12em rgba(0,0,0,0.95), 0 0 0.3em rgba(0,0,0,0.75), 0.06em 0.06em 0.12em rgba(0,0,0,0.9)',
  outline: '-0.05em -0.05em 0 #000, 0.05em -0.05em 0 #000, -0.05em 0.05em 0 #000, 0.05em 0.05em 0 #000, 0 0 0.12em #000',
  raised: '0.05em 0.05em 0 #000, 0.1em 0.1em 0.05em rgba(0,0,0,0.7)',
  depressed: '-0.05em -0.05em 0 #000, 0.04em 0.04em 0 rgba(255,255,255,0.6)',
  none: 'none',
}
const BACKGROUND: Record<CaptionBackground, string> = {
  none: 'transparent',
  translucent: 'rgba(0, 0, 0, 0.6)',
  black: '#000000',
}
const SANS = 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif'
const FONT: Record<CaptionFont, string> = {
  sans: SANS,
  serif: 'Georgia, "Times New Roman", Times, serif',
  mono: 'ui-monospace, "Cascadia Mono", Menlo, Consolas, "Courier New", monospace',
  casual: '"Comic Sans MS", "Chalkboard SE", "Comic Neue", "Marker Felt", cursive',
  smallcaps: SANS,
}

/** Text size in px for a tile of this height (≈5% of it at Large), so captions scale with the tile. */
export function captionFontSize(height: number, size: CaptionSize): number {
  const k = SCALE[size]
  return Math.round(Math.min(44 * k, Math.max(13 * k, height * 0.05 * k)))
}

/** Inline style for one caption line (shared by the overlay and the settings preview). */
export function captionTextStyle(s: CaptionStyle): CSSProperties {
  return {
    color: COLOR[s.color],
    textShadow: EDGE[s.edge],
    backgroundColor: BACKGROUND[s.background],
    fontFamily: FONT[s.font],
    fontVariant: s.font === 'smallcaps' ? 'small-caps' : 'normal',
    fontWeight: 500,
    padding: '0 0.2em',
    // Keep the box tight around wrapped lines.
    boxDecorationBreak: 'clone',
    WebkitBoxDecorationBreak: 'clone',
  }
}

/** Accept only known values from storage; anything else falls back to the default. */
export function sanitizeCaptionStyle(raw: unknown): CaptionStyle {
  const r = (raw && typeof raw === 'object' ? raw : {}) as Record<string, unknown>
  const out = { ...DEFAULT_CAPTION_STYLE }
  for (const key of Object.keys(CAPTION_OPTIONS) as (keyof CaptionStyle)[]) {
    if (CAPTION_OPTIONS[key].some(([v]) => v === r[key])) (out as Record<string, unknown>)[key] = r[key]
  }
  return out
}
