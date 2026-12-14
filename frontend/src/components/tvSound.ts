// Tiny WebAudio effects for the TV knobs (no audio files). Never plays unless the browser allows audio
// (the context is created by a knob tap, which is a user gesture); callers check the tile's mute state first.
let ctx: AudioContext | null = null
let hiss: { src: AudioBufferSourceNode; gain: GainNode } | null = null

function audio(): AudioContext | null {
  try {
    if (!ctx) {
      const AC = window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext
      if (!AC) return null
      ctx = new AC()
    }
    if (ctx.state === 'suspended') void ctx.resume().catch(() => {})
    return ctx.state === 'running' ? ctx : null
  } catch { return null }
}

function noise(c: AudioContext, seconds: number) {
  const buf = c.createBuffer(1, Math.max(1, Math.floor(c.sampleRate * seconds)), c.sampleRate)
  const d = buf.getChannelData(0)
  for (let i = 0; i < d.length; i++) d[i] = Math.random() * 2 - 1
  return buf
}

/** A short, dry mechanical click. */
export function knobClick() {
  const c = audio()
  if (!c) return
  const s = c.createBufferSource()
  s.buffer = noise(c, 0.02)
  const g = c.createGain()
  g.gain.setValueAtTime(0.12, c.currentTime)
  g.gain.exponentialRampToValueAtTime(0.001, c.currentTime + 0.02)
  s.connect(g).connect(c.destination)
  s.start()
}

/** A low thump for a whack on the cabinet. */
export function whackThump() {
  const c = audio()
  if (!c) return
  const o = c.createOscillator()
  const g = c.createGain()
  o.frequency.setValueAtTime(140, c.currentTime)
  o.frequency.exponentialRampToValueAtTime(45, c.currentTime + 0.18)
  g.gain.setValueAtTime(0.35, c.currentTime)
  g.gain.exponentialRampToValueAtTime(0.001, c.currentTime + 0.22)
  o.connect(g).connect(c.destination)
  o.start()
  o.stop(c.currentTime + 0.25)
}

/** Soft hiss while the reception is bad. */
export function hissStart() {
  if (hiss) return
  const c = audio()
  if (!c) return
  const src = c.createBufferSource()
  src.buffer = noise(c, 2)
  src.loop = true
  const gain = c.createGain()
  gain.gain.value = 0.02
  src.connect(gain).connect(c.destination)
  src.start()
  hiss = { src, gain }
}

export function hissStop() {
  if (!hiss) return
  try { hiss.src.stop() } catch { /* already stopped */ }
  hiss = null
}
