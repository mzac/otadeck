import type { CSSProperties } from 'react'

/** A stable hue (0-359) per channel, spread by the golden angle so neighbours look different. */
export function channelHue(guideNumber: string): number {
  const [maj, min] = guideNumber.split('.')
  const major = parseInt(maj, 10) || 0
  const minor = parseInt(min ?? '0', 10) || 0
  return Math.round(((major * 137.508 + minor * 47) % 360) * 10) / 10
}

/** Inline style that feeds the `.ch-tint` tokens in index.css. */
export const channelStyle = (guideNumber: string): CSSProperties => ({ '--ch-h': channelHue(guideNumber) }) as CSSProperties
