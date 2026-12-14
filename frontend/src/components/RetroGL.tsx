import { RefObject, useEffect, useRef } from 'react'
import { RetroValues } from '../store/theme'

/**
 * "Camera and signal effects": one WebGL canvas laid over the <video> (or, in Settings, over a colour-bar canvas).
 * One fragment shader does colour fringes (3-tube misconvergence), comet tails (tube lag, via a ping-pong
 * framebuffer), blooming, ghosting (multipath echo) and chroma bleed, plus the colour/glow grade so it is not applied
 * twice. Strictly opt-in. Any failure (no WebGL, lost context, upload error) calls onFail and the tile silently keeps
 * the CSS look. It only reads the video, so it can never pause or restart playback.
 */
export type GlSource = HTMLVideoElement | HTMLCanvasElement

const MAX_W = 1280
const MAX_H = 720

const VERT = `attribute vec2 p; varying vec2 uv; void main(){ uv = p * 0.5 + 0.5; gl_Position = vec4(p, 0.0, 1.0); }`

const FRAG = `
#ifdef GL_FRAGMENT_PRECISION_HIGH
precision highp float;
#else
precision mediump float;
#endif
varying vec2 uv;
uniform sampler2D uVideo;
uniform sampler2D uPrev;
uniform vec2 uScale;
uniform vec2 uPx;
uniform float uAsp;
uniform float uFringe, uGhost, uChroma, uBloom, uDecay, uHasPrev, uGlow, uColor;

vec2 map(vec2 q) { return (q - 0.5) * uScale + 0.5; }
vec3 tap(vec2 q) { return texture2D(uVideo, clamp(map(q), 0.0, 1.0)).rgb; }
float lum(vec3 x) { return dot(x, vec3(0.2126, 0.7152, 0.0722)); }
vec3 sat(vec3 x, float s) { return mix(vec3(lum(x)), x, s); }
vec3 con(vec3 x, float k) { return (x - 0.5) * k + 0.5; }

void main() {
  vec3 c;
  if (uFringe > 0.0) {
    vec2 o = vec2(uFringe, uFringe * 0.35) * uPx;
    c = vec3(tap(uv + o).r, tap(uv).g, tap(uv - vec2(o.x, o.y * 0.6)).b);
  } else {
    c = tap(uv);
  }
  if (uGhost > 0.0) {
    float off = 0.02 + 0.04 * uGhost;
    float s = 0.10 + 0.15 * uGhost;
    c = c * (1.0 - 0.4 * s) + tap(uv - vec2(off, 0.0)) * s + tap(uv - vec2(off * 1.9, 0.0)) * s * 0.45;
  }
  if (uChroma > 0.0) {
    float w = 0.04 * uChroma;
    vec3 acc = vec3(0.0);
    for (int i = 0; i < 8; i++) {
      float t = (float(i) - 3.5) / 3.5;
      vec3 q = tap(uv + vec2(t * w, 0.0));
      acc += vec3(dot(q, vec3(0.596, -0.274, -0.322)), dot(q, vec3(0.211, -0.523, 0.312)), 0.0);
    }
    acc /= 8.0;
    float y = lum(c);
    c = vec3(y + 0.956 * acc.x + 0.621 * acc.y, y - 0.272 * acc.x - 0.647 * acc.y, y - 1.106 * acc.x + 1.703 * acc.y);
  }
  if (uBloom > 0.0) {
    vec3 b = vec3(0.0);
    float r = 0.03 * uBloom;
    for (int i = 0; i < 8; i++) {
      float a = float(i) * 0.7853982;
      vec2 d = vec2(cos(a), sin(a) * uAsp);
      vec3 s1 = tap(uv + d * r * 0.5);
      vec3 s2 = tap(uv + d * r);
      b += s1 * max(lum(s1) - 0.65, 0.0) + s2 * max(lum(s2) - 0.65, 0.0);
    }
    c += b / 16.0 * uBloom * 2.5;
  }
  c = clamp(c, 0.0, 1.0);
  if (uGlow > 0.0) {
    c = clamp(sat(c, 1.0 + 0.3 * uGlow), 0.0, 1.0);
    c = clamp(con(c, 1.0 + 0.1 * uGlow), 0.0, 1.0);
    c = clamp(c * (1.0 + 0.08 * uGlow), 0.0, 1.0);
  }
  if (uColor > 0.5 && uColor < 1.5) {
    vec3 sp = vec3(dot(c, vec3(0.393, 0.769, 0.189)), dot(c, vec3(0.349, 0.686, 0.168)), dot(c, vec3(0.272, 0.534, 0.131)));
    c = clamp(sat(mix(c, sp, 0.18), 1.2), 0.0, 1.0);
  } else if (uColor > 1.5 && uColor < 2.5) {
    c = clamp(clamp(con(sat(c, 0.75), 0.92), 0.0, 1.0) * 1.05, 0.0, 1.0);
  } else if (uColor > 2.5) {
    c = clamp(con(vec3(lum(c)), 1.1), 0.0, 1.0);
  }
  vec2 m = map(uv);
  c *= step(0.0, m.x) * step(m.x, 1.0) * step(0.0, m.y) * step(m.y, 1.0);
  if (uDecay > 0.0 && uHasPrev > 0.5) {
    vec3 pv = texture2D(uPrev, uv).rgb;
    c = max(c, pv * uDecay * smoothstep(0.25, 0.55, lum(pv)));
  }
  gl_FragColor = vec4(c, 1.0);
}`

const COPY = `precision mediump float; varying vec2 uv; uniform sampler2D uTex; void main(){ gl_FragColor = vec4(texture2D(uTex, uv).rgb, 1.0); }`

interface Hook { frames: number }
const hook = (): Hook => {
  const w = window as unknown as { __tdGl?: Hook }
  return (w.__tdGl ??= { frames: 0 })
}

let probe: boolean | null = null
/** Can this browser make a WebGL context at all? (Checked once.) */
export function webglSupported(): boolean {
  if (probe !== null) return probe
  try {
    const gl = document.createElement('canvas').getContext('webgl')
    probe = !!gl
    gl?.getExtension('WEBGL_lose_context')?.loseContext()
  } catch { probe = false }
  return probe
}

export const coarsePointer = () => !!window.matchMedia?.('(pointer: coarse)').matches

/** Phones and tablets run the shader on at most 2 tiles; desktop drops comet tails (the extra framebuffer) on tiles 3 and 4. */
export const glTileAllowed = (index: number) => !coarsePointer() || index < 2
export const cometTileAllowed = (index: number, count: number) => !(count >= 3 && index >= 2)

interface Props {
  /** The video, or a canvas painted by `paint`. */
  source: RefObject<GlSource | null>
  fx: RetroValues
  /** true: fill the box (object-cover); false: letterbox (object-contain). */
  cover: boolean
  /** false: no comet tails on this tile (reduced motion, or tiles 3 and 4). */
  comet: boolean
  onFail: () => void
  /** Settings preview: called about 30 times a second before each draw. */
  paint?: (t: number) => void
}

const COLORS = { normal: 0, warm: 1, washed: 2, bw: 3 }

export function RetroGL({ source, fx, cover, comet, onFail, paint }: Props) {
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const live = useRef({ fx, cover, comet })
  live.current = { fx, cover, comet }
  const redraw = useRef<(() => void) | null>(null)
  const failRef = useRef(onFail)
  failRef.current = onFail

  // A slider moved while the video is paused or stalled: draw again so it shows.
  useEffect(() => { redraw.current?.() }, [fx, cover, comet])

  useEffect(() => {
    const canvas = canvasRef.current
    const src = source.current
    if (!canvas || !src) return
    let stopped = false
    const fail = () => {
      if (stopped) return
      stopped = true
      failRef.current()
    }
    let gl: WebGLRenderingContext | null = null
    try {
      gl = canvas.getContext('webgl', { alpha: false, antialias: false, preserveDrawingBuffer: true, powerPreference: 'low-power' })
    } catch { /* falls through */ }
    if (!gl) { fail(); return }
    const g = gl
    const isVideo = src instanceof HTMLVideoElement
    const vid = src as unknown as HTMLVideoElement

    const compile = (type: number, text: string) => {
      const s = g.createShader(type)!
      g.shaderSource(s, text)
      g.compileShader(s)
      return s
    }
    const program = (frag: string) => {
      const pr = g.createProgram()!
      g.attachShader(pr, compile(g.VERTEX_SHADER, VERT))
      g.attachShader(pr, compile(g.FRAGMENT_SHADER, frag))
      g.bindAttribLocation(pr, 0, 'p')
      g.linkProgram(pr)
      return pr
    }
    const main = program(FRAG)
    const copy = program(COPY)
    if (!g.getProgramParameter(main, g.LINK_STATUS) || !g.getProgramParameter(copy, g.LINK_STATUS)) { fail(); return }

    const buf = g.createBuffer()
    g.bindBuffer(g.ARRAY_BUFFER, buf)
    g.bufferData(g.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), g.STATIC_DRAW)
    g.enableVertexAttribArray(0)
    g.vertexAttribPointer(0, 2, g.FLOAT, false, 0, 0)

    const texture = (w = 1, h = 1) => {
      const t = g.createTexture()!
      g.bindTexture(g.TEXTURE_2D, t)
      g.texParameteri(g.TEXTURE_2D, g.TEXTURE_MIN_FILTER, g.LINEAR)
      g.texParameteri(g.TEXTURE_2D, g.TEXTURE_MAG_FILTER, g.LINEAR)
      g.texParameteri(g.TEXTURE_2D, g.TEXTURE_WRAP_S, g.CLAMP_TO_EDGE)
      g.texParameteri(g.TEXTURE_2D, g.TEXTURE_WRAP_T, g.CLAMP_TO_EDGE)
      g.texImage2D(g.TEXTURE_2D, 0, g.RGBA, w, h, 0, g.RGBA, g.UNSIGNED_BYTE, null)
      return t
    }
    const videoTex = texture()
    const dummy = texture()
    const ping = [texture(), texture()]
    const fbo = g.createFramebuffer()!
    let fboSize = [0, 0]
    let cur = 0
    let hasPrev = false

    const u = (pr: WebGLProgram, n: string) => g.getUniformLocation(pr, n)
    const U = {
      video: u(main, 'uVideo'), prev: u(main, 'uPrev'), scale: u(main, 'uScale'), px: u(main, 'uPx'), asp: u(main, 'uAsp'),
      fringe: u(main, 'uFringe'), ghost: u(main, 'uGhost'), chroma: u(main, 'uChroma'), bloom: u(main, 'uBloom'),
      decay: u(main, 'uDecay'), hasPrev: u(main, 'uHasPrev'), glow: u(main, 'uGlow'), color: u(main, 'uColor'),
    }
    const copyTex = u(copy, 'uTex')

    // Backing store: the displayed size, capped at 1280x720 and at the video's own resolution.
    let boxW = canvas.clientWidth
    let boxH = canvas.clientHeight
    let sized = false
    const ro = new ResizeObserver(() => { boxW = canvas.clientWidth; boxH = canvas.clientHeight; sized = false; redraw.current?.() })
    ro.observe(canvas)
    const sourceSize = () => (isVideo ? [src.videoWidth, src.videoHeight] : [src.width, src.height])

    let visibleInViewport = true
    const io = typeof IntersectionObserver === 'undefined' ? null : new IntersectionObserver((e) => {
      visibleInViewport = e[e.length - 1].isIntersecting
      if (visibleInViewport) kick()
    })
    io?.observe(canvas)

    let checked = false
    const draw = () => {
      if (stopped || g.isContextLost()) return
      const [vw, vh] = sourceSize()
      if (!vw || !vh || boxW < 2 || boxH < 2) return
      if (isVideo && src.readyState < 2) return
      const L = live.current
      if (!sized) {
        const dpr = Math.min(window.devicePixelRatio || 1, 2)
        const k = Math.min(1, MAX_W / (boxW * dpr), MAX_H / (boxH * dpr), vw / (boxW * dpr), vh / (boxH * dpr))
        canvas.width = Math.max(2, Math.round(boxW * dpr * k))
        canvas.height = Math.max(2, Math.round(boxH * dpr * k))
        sized = true
        hasPrev = false
      }
      const w = canvas.width
      const h = canvas.height
      const useComet = L.comet && L.fx.comet > 0
      g.activeTexture(g.TEXTURE0)
      g.bindTexture(g.TEXTURE_2D, videoTex)
      g.pixelStorei(g.UNPACK_FLIP_Y_WEBGL, true)
      g.texImage2D(g.TEXTURE_2D, 0, g.RGBA, g.RGBA, g.UNSIGNED_BYTE, src)
      if (!checked) {
        checked = true
        if (g.getError() !== g.NO_ERROR) { fail(); return }
      }
      if (useComet && (fboSize[0] !== w || fboSize[1] !== h)) {
        for (const t of ping) {
          g.bindTexture(g.TEXTURE_2D, t)
          g.texImage2D(g.TEXTURE_2D, 0, g.RGBA, w, h, 0, g.RGBA, g.UNSIGNED_BYTE, null)
        }
        fboSize = [w, h]
        hasPrev = false
      }
      const ar = (boxW / boxH) / (vw / vh)
      const cv = L.cover
      const sx = cv ? (ar < 1 ? ar : 1) : ar < 1 ? 1 : ar
      const sy = cv ? (ar < 1 ? 1 : 1 / ar) : ar < 1 ? 1 / ar : 1
      const f = L.fx
      g.useProgram(main)
      g.uniform1i(U.video, 0)
      g.uniform1i(U.prev, 1)
      g.uniform2f(U.scale, sx, sy)
      g.uniform2f(U.px, 1 / w, 1 / h)
      g.uniform1f(U.asp, w / h)
      const pxScale = Math.min(2, Math.max(0.6, w / 640)) * 3
      g.uniform1f(U.fringe, (f.fringe / 100) * pxScale)
      g.uniform1f(U.ghost, f.ghost / 100)
      g.uniform1f(U.chroma, f.chroma / 100)
      g.uniform1f(U.bloom, f.bloom / 100)
      g.uniform1f(U.decay, useComet ? 0.5 + 0.45 * (f.comet / 100) : 0)
      g.uniform1f(U.hasPrev, useComet && hasPrev ? 1 : 0)
      g.uniform1f(U.glow, f.glow / 100)
      g.uniform1f(U.color, COLORS[f.color] ?? 0)
      g.activeTexture(g.TEXTURE1)
      g.bindTexture(g.TEXTURE_2D, useComet ? ping[1 - cur] : dummy)
      if (useComet) {
        g.bindFramebuffer(g.FRAMEBUFFER, fbo)
        g.framebufferTexture2D(g.FRAMEBUFFER, g.COLOR_ATTACHMENT0, g.TEXTURE_2D, ping[cur], 0)
      } else {
        g.bindFramebuffer(g.FRAMEBUFFER, null)
        hasPrev = false
      }
      g.viewport(0, 0, w, h)
      g.drawArrays(g.TRIANGLE_STRIP, 0, 4)
      if (useComet) {
        g.bindFramebuffer(g.FRAMEBUFFER, null)
        g.useProgram(copy)
        g.activeTexture(g.TEXTURE0)
        g.bindTexture(g.TEXTURE_2D, ping[cur])
        g.uniform1i(copyTex, 0)
        g.drawArrays(g.TRIANGLE_STRIP, 0, 4)
        cur = 1 - cur
        hasPrev = true
      }
      hook().frames++
    }
    const safeDraw = () => {
      try { draw() } catch { fail() }
    }
    redraw.current = safeDraw

    // Frame loop: once per new video frame (requestVideoFrameCallback, else requestAnimationFrame), nothing while hidden.
    let raf = 0
    let vfc = 0
    let lastT = -1
    let lastPaint = 0
    const useVfc = isVideo && 'requestVideoFrameCallback' in src
    const cancel = () => {
      if (raf) cancelAnimationFrame(raf)
      if (vfc && useVfc) vid.cancelVideoFrameCallback(vfc)
      raf = vfc = 0
    }
    const active = () => !stopped && !document.hidden && visibleInViewport
    function schedule() {
      if (!active()) return
      if (useVfc) vfc = vid.requestVideoFrameCallback(loop)
      else raf = requestAnimationFrame(loop)
    }
    function loop(now: number) {
      raf = vfc = 0
      if (!active()) return
      if (paint) {
        if (now - lastPaint >= 33) { lastPaint = now; paint(now); safeDraw() }
      } else if (useVfc) {
        safeDraw()
      } else if (vid.currentTime !== lastT) {
        lastT = vid.currentTime
        safeDraw()
      }
      schedule()
    }
    function kick() { cancel(); schedule() }
    const onVis = () => { if (!document.hidden) kick(); else cancel() }
    document.addEventListener('visibilitychange', onVis)
    const onLost = (e: Event) => { e.preventDefault(); fail() }
    canvas.addEventListener('webglcontextlost', onLost)
    kick()

    return () => {
      stopped = true
      redraw.current = null
      cancel()
      ro.disconnect()
      io?.disconnect()
      document.removeEventListener('visibilitychange', onVis)
      canvas.removeEventListener('webglcontextlost', onLost)
      g.getExtension('WEBGL_lose_context')?.loseContext()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [source, !!paint])

  return <canvas ref={canvasRef} className="absolute inset-0 h-full w-full" data-testid="retro-gl" aria-hidden />
}
