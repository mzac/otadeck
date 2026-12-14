/** Volume helpers. Per-tile volume is 0-100; the video element gets a squared curve (perceptual: 50 is a quarter of the amplitude). */
export const VOLUME_STEP = 5

export const toGain = (v: number) => Math.pow(Math.max(0, Math.min(100, v)) / 100, 2)

let supported: boolean | null = null
/** iPhone and iPad make HTMLMediaElement.volume read-only (always 1): detect it once and hide every slider there. */
export function volumeSupported(): boolean {
  if (supported === null) {
    try {
      const v = document.createElement('video')
      v.volume = 0.5
      supported = v.volume === 0.5
    } catch {
      supported = false
    }
  }
  return supported
}

/** A mouse-like pointer that can hover: the slider expands beside the speaker. Touch uses the gear menu instead. */
export const canHover = () => typeof window !== 'undefined' && !!window.matchMedia?.('(hover: hover) and (pointer: fine)').matches
