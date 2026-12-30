/**
 * OrbitalEngine — the renderer. No React, no framework, no 3D library.
 *
 * Why canvas 2D instead of Three.js/WebGL:
 *  · every glyph is real text drawn with `fillText`, so letters stay crisp at 6–10 px
 *    (a WebGL text sphere needs a glyph atlas and gets blurry or costs megabytes);
 *  · per-glyph colour/alpha/scale for the rim, the highlight and the pulse reaction comes
 *    for free;
 *  · zero bundle cost and it runs on any Android/Termux browser with no WebGL.
 * The manual projection in `math3d.ts` gives the same 3D feel: tilt + yaw + perspective,
 * front/back hemispheres, silhouette rim.
 *
 * Lifecycle: `resize()` through ResizeObserver, one requestAnimationFrame loop that stops
 * on unmount / hidden tab / off-screen, adaptive resolution, GPU-friendly (no allocations
 * per frame beyond a small glyph buffer we reuse).
 */
import { buildField, fontSizeFor, type GlyphField } from './layout'
import {
  approach,
  AXIS_LEAN,
  clamp,
  edgeFactor,
  latitudeFromKey,
  mix,
  parseColor,
  project,
  rgba,
  transform,
  TILT_GAIN,
  type Rgba,
} from './math3d'
import { PulseField } from './pulses'
import { SETTLE_AFTER_MS, targetsFor, type MotionTargets } from './motion'
import type {
  MOrbitalCoreHandle,
  OrbitalAgentState,
  OrbitalConfig,
  OrbitalLayout,
  OrbitalPulseOptions,
} from './types'

export const DEFAULT_CONFIG: OrbitalConfig = {
  text: 'IDEAS IN ORBIT · ',
  layout: 'bands',
  colors: { front: '#FFFFFF', back: '#7C5CFF', highlight: '#FFFFFF' },
  backOpacity: 0.28,
  rim: 0.35,
  highlight: 0,
  bands: 13,
  glyphScale: 0.54,
  spacing: 0.82,
  tilt: 55,
  spin: 0.035,
  flow: -0.20,
  alternate: false,
  size: 0.92,
  perspective: 0.3,
  interactive: true,
  brush: 1,
  clickPulse: true,
  pulseStrength: 0.55,
  paused: false,
  quality: 1,
  fontFamily: '',
  fontWeight: 600,
  fontSize: null,
  letterSpacing: 0.10,
  uppercase: true,
  ringCopies: 0,
  ringText: [],
  lineHeight: 1,
  intensity: 1,
  prefersReducedMotion: false,
}


const MIN_FONT_PX = 1.6
/** One soft key light from the upper left (view space) — gives the globe volume. */
const LIGHT = { x: -0.42, y: 0.58, z: 0.7 }

export interface EngineOptions extends Partial<OrbitalConfig> {
  /** Resolution scale used on small/touch devices. */
  mobileQuality?: number
  /** Adaptive resolution (drops when frames get slow, recovers when they do not). */
  autoQuality?: boolean
}

export class OrbitalEngine implements MOrbitalCoreHandle {
  private canvas: HTMLCanvasElement
  private ctx: CanvasRenderingContext2D | null
  private cfg: OrbitalConfig
  private options: Required<Pick<EngineOptions, 'autoQuality' | 'mobileQuality'>>

  private field: GlyphField
  private fieldSignature = ''
  /** Old frame, faded out when the text changes — the globe re-forms instead of snapping. */
  private ghost: { snap: HTMLCanvasElement; from: number; ms: number } | null = null
  private lastText = ''
  private lastRingText = ''
  private pulses = new PulseField()

  private yaw = 0
  private tiltOffset = 0
  private ringPhase: number[] = []
  private ringVel: number[] = []
  private state: OrbitalAgentState = 'IDLE'
  private motion: MotionTargets = targetsFor('IDLE')

  private width = 0
  private height = 0
  private dpr = 1
  /** QA: origin of the most recent pulse. */
  lastPulseAt: { latitude: number; longitude: number; at: number } | null = null

  lastPulse() { return this.lastPulseAt }
  private quality: number
  private targetQuality: number
  private frameMs = 16
  private drawMs = 0
  private stepMs = 0
  private slowMs = 0
  private fastMs = 0
  private resizeCount = 0
  /** 0.4 … 1 — fraction of glyphs kept when the device is struggling (never blurs). */
  private density = 1
  private densityDirty = false
  private slowFrames = 0
  private fastFrames = 0

  private raf = 0
  private lastTs = 0
  private running = false
  private frameCount = 0
  private pausedByUser = false
  private disposed = false
  private visible = true
  private lastStateChange = 0
  private lastWaveAt = 0
  /** Monotonic clock of mount — drives the bloom-in entrance. */
  private bornAt = 0

  private pointer = { x: 0, y: 0, active: false }
  private drag = { x: 0, y: 0, dragging: false, moved: 0, downAt: 0, pointerId: -1 }

  /**
   * Glyph sprite cache.
   *
   * Drawing 1000+ `fillText` calls per frame means 1000+ font parses and transform
   * changes — that is what kept the globe at ~21 fps. Instead each distinct
   * (char, size bucket, ink bucket) is rasterised once into a tiny offscreen canvas and
   * blitted with `drawImage`, which is GPU-composited and keeps the glyphs pixel-crisp
   * (the sprite is rasterised at the device pixel size, once).
   */
  private sprites = new Map<string, { canvas: HTMLCanvasElement; w: number; h: number; px: number }>()
  private family = 'system-ui, sans-serif'
  /** Advances per character in em, measured once per font — the layout places glyphs with them. */
  private emCache = new Map<string, number>()
  private measureCanvas: HTMLCanvasElement | null = null
  private resizeObserver: ResizeObserver | null = null
  private intersectionObserver: IntersectionObserver | null = null
  private onVisibility = () => {
    if (document.visibilityState === 'hidden') this.stopLoop()
    else this.startLoop()
  }

  constructor(canvas: HTMLCanvasElement, options: EngineOptions = {}) {
    this.canvas = canvas
    this.ctx = canvas.getContext('2d', { alpha: true })
    this.cfg = { ...DEFAULT_CONFIG, ...stripOptions(options), colors: { ...DEFAULT_CONFIG.colors, ...(options.colors || {}) } }
    this.options = {
      autoQuality: options.autoQuality ?? true,
      mobileQuality: options.mobileQuality ?? 1,
    }
    this.targetQuality = this.cfg.quality
    this.quality = Math.min(this.cfg.quality, this.options.autoQuality ? this.options.mobileQuality : this.cfg.quality)
    this.bornAt = this.now()
    this.field = buildField(this.cfg, this.radius())
    this.fieldSignature = signatureOf(this.cfg) + '@' + Math.round(this.radius())
    // Stagger the rows: every ring starts at a different longitude, so the globe reads as
    // text wrapped around a sphere instead of a stack of aligned rows on a cylinder.
    this.ringPhase = this.field.rings.map((_, i) => (i * 0.78) % (Math.PI * 2))
    this.ringVel = new Array(this.field.rings.length).fill(0)
    this.bind()
    this.resize()
    if (this.cfg.paused || this.cfg.prefersReducedMotion) {
      this.renderOnce()
    } else {
      // A gentle birth wave accompanies the alpha/size bloom on mount, so a newly revealed
      // globe (e.g. after the mobile keyboard closes) comes alive instead of snapping in.
      this.pulses.add(0, this.now(), { strength: 0.28, duration: 1300 })
      this.startLoop()
    }
  }

  // ---------------------------------------------------------------- public API
  update(patch: Partial<OrbitalConfig>): void {
    const ringJoin = patch.ringText != null ? patch.ringText.join('~') : null
    const textChanged = (patch.text != null && patch.text !== this.lastText) ||
      (ringJoin != null && ringJoin !== this.lastRingText)
    const before = this.fieldSignature
    this.cfg = { ...this.cfg, ...patch, colors: { ...this.cfg.colors, ...(patch.colors || {}) } }
    if (patch.quality != null) {
      this.targetQuality = clamp(patch.quality, 0.35, 2)
      this.applyQuality(this.targetQuality)
    }
    if (patch.paused != null) this.pausedByUser = patch.paused
    // reduced motion can arrive *after* the loop started (the media query is read on the
    // client), so the loop has to be stopped here as well, not only in the constructor
    if (this.cfg.paused || this.cfg.prefersReducedMotion) this.stopLoop()
    else this.startLoop()
    if (patch.text != null) this.lastText = patch.text
    if (ringJoin != null) this.lastRingText = ringJoin
    if (textChanged) {
      // snapshot before the rebuild, so the dissolve starts from what the eye is seeing
      this.captureGhost()
      this.pulses.add(0, this.now(), { strength: 0.24 * this.cfg.intensity, duration: 1500 })
    }
    this.refreshField(before !== signatureOf(this.cfg))
    if (this.cfg.paused || this.cfg.prefersReducedMotion) this.renderOnce()
  }

  setState(state: OrbitalAgentState): void {
    if (state === this.state) return
    this.state = state
    this.lastStateChange = this.now()
    if (state === 'TOOL_CALL' && !this.cfg.prefersReducedMotion) {
      // a tool call is a real impact: one deterministic pulse so the globe registers it
      this.pulse(latitudeFromKey('tool:' + this.pulses.createdCount))
    }
    if (state === 'ERROR') this.pulse(0, { strength: 0.7, duration: 900 })
    if (!this.running) this.renderOnce()
  }

  setText(text: string): void {
    this.update({ text })
  }

  setIntensity(value: number): void {
    this.cfg.intensity = clamp(value, 0, 3)
  }

  setLayout(layout: OrbitalLayout): void {
    this.update({ layout })
  }

  pulse(latitude = 0, opts: OrbitalPulseOptions = {}): void {
    const now = this.now()
    this.lastPulseAt = { latitude, longitude: opts.longitude ?? 0, at: now }
    this.pulses.add(latitude, now, {
      strength: (opts.strength ?? this.cfg.pulseStrength) * this.cfg.intensity,
      duration: opts.duration,
    })
    if (!this.running) this.renderOnce()
  }

  pause(): void {
    this.pausedByUser = true
    this.stopLoop()
  }

  resume(): void {
    this.pausedByUser = false
    this.startLoop()
  }

  snapshot(): string | null {
    if (!this.ctx) return null
    try {
      return this.canvas.toDataURL('image/png')
    } catch {
      return null
    }
  }

  getState(): OrbitalAgentState {
    return this.state
  }

  /**
   * QA hook: the pulse field sampled on a small grid, so a test can watch the wave travel
   * (which latitude/longitude is moving, and with how much twist) instead of eyeballing it.
   */
  pulseProfile(steps = 9): { lat: number; lon: number; twist: number; energy: number; x: number; y: number; front: boolean }[] {
    const now = this.now()
    const out: { lat: number; lon: number; twist: number; energy: number; x: number; y: number; front: boolean }[] = []
    const radius = Math.max(1, this.radius())
    const tiltRad = this.tiltRad()
    for (let i = 0; i < steps; i++) {
      const lat = (i / (steps - 1)) * 2 - 1
      const yUnit = Math.sin((lat * Math.PI) / 2)
      const rr = Math.cos((lat * Math.PI) / 2)
      for (let j = 0; j < steps; j++) {
        const lon = (j / (steps - 1)) * Math.PI * 2 - Math.PI
        const s = this.pulses.sample(lat, lon, now, this.cfg.intensity)
        // where that spot currently sits on screen, in units of the globe radius
        const p = project(
          transform({ x: Math.sin(lon) * rr * radius, y: yUnit * radius, z: Math.cos(lon) * rr * radius }, this.yaw, tiltRad),
          { radius, perspective: this.cfg.perspective, cx: radius, cy: radius },
        )
        out.push({
          lat,
          lon,
          twist: s.twist,
          energy: s.energy,
          x: (p.sx - radius) / radius,
          y: (p.sy - radius) / radius,
          front: p.front,
        })
      }
    }
    return out
  }

  pulseCount(): number {
    return this.pulses.createdCount
  }

  /** Diagnostics for tests / the debug overlay. */
  stats(): {
    glyphs: number; rings: number; quality: number; fps: number; pulses: number
    state: string; running: boolean; reduced: boolean; frames: number; sprites: number; drawMs: number
    stepMs: number; frameMs: number; resizes: number; density: number; slow: number; slowMs: number; fontPx: number
  } {
    return {
      glyphs: this.field.glyphs.length,
      rings: this.field.rings.length,
      quality: this.quality,
      sprites: this.sprites.size,
      fps: this.frameMs > 0 ? Math.round(1000 / this.frameMs) : 0,
      drawMs: Math.round(this.drawMs * 100) / 100,
      stepMs: Math.round(this.stepMs * 100) / 100,
      density: Math.round(this.density * 100) / 100,
      slow: this.slowFrames,
      slowMs: Math.round(this.slowMs),
      frameMs: Math.round(this.frameMs * 100) / 100,
      fontPx: Math.round(fontSizeFor(this.effCfg()) * this.radius() * 100) / 100,
      resizes: this.resizeCount,
      pulses: this.pulses.count,
      state: this.state,
      running: this.running,
      reduced: this.cfg.prefersReducedMotion,
      frames: this.frameCount,
    }
  }

  /** Layout probe: what the renderer believes its box is (tests / lab diagnostics). */
  layoutProbe(): { width: number; height: number; backing: [number, number]; rect: [number, number]; radius: number } {
    const r = this.canvas.getBoundingClientRect()
    return {
      width: this.width, height: this.height,
      backing: [this.canvas.width, this.canvas.height],
      rect: [Math.round(r.width), Math.round(r.height)],
      radius: Math.round(this.radius()),
    }
  }

  dispose(): void {
    this.disposed = true
    this.stopLoop()
    this.unbind()
    this.sprites.clear()
    this.pulses.clear()
  }

  // ---------------------------------------------------------------- internals
  private now(): number {
    return typeof performance !== 'undefined' ? performance.now() : Date.now()
  }

  /**
   * Config actually laid out on a slow device: fewer rows at the *same* type size.
   * Scaling glyphScale up to compensate used to double the letter height when density
   * dropped, turning the globe into a pile of overlapping words.
   */
  private effCfg(): OrbitalConfig {
    if (this.density >= 0.995) return this.cfg
    const bands = Math.max(6, Math.round(this.cfg.bands * this.density))
    return { ...this.cfg, bands }
  }

  /** Slow-device fallback: fewer rows, same look — never a lower raster resolution. */
  private setDensity(d: number, rebuild = true): void {
    if (Math.abs(d - this.density) < 0.01) return
    this.density = d
    if (rebuild) this.refreshField(true)
    else {
      this.fieldSignature = ''
      this.refreshField(true)
    }
  }

  /**
   * Real advance width of one character in em units, measured with the same font the
   * sprites are baked from. Cached per (character, font signature).
   */
  private emFor(unit: string, rtl = false): number {
    const key = `${rtl ? 'R' : 'L'}|${unit}`
    const hit = this.emCache.get(key)
    if (hit != null) return hit
    let em = rtl ? Math.max(0.4, Array.from(unit).length * 0.62) : 0.66
    try {
      if (typeof document !== 'undefined') {
        if (!this.measureCanvas) this.measureCanvas = document.createElement('canvas')
        const c = this.measureCanvas.getContext('2d')
        if (c) {
          c.direction = rtl ? 'rtl' : 'ltr'
          c.font = `${this.cfg.fontWeight} 100px ${this.family}`
          em = Math.max(0.05, c.measureText(unit).width / 100)
        }
      }
    } catch { /* headless / no canvas: keep the fallback */ }
    this.emCache.set(key, em)
    return em
  }

  private refreshField(rebuild: boolean): void {
    const cfg = this.effCfg()
    const sig = signatureOf(this.cfg) + '@' + Math.round(this.radius()) + '#' + this.density.toFixed(2)
    if (!rebuild && sig === this.fieldSignature) return
    this.family = this.fontStack()
    this.field = buildField(cfg, this.radius(), (unit, rtl) => this.emFor(unit, rtl))
    this.fieldSignature = sig
    if (this.ringPhase.length !== this.field.rings.length) {
      this.ringPhase = this.field.rings.map((_, i) => (i * 0.78) % (Math.PI * 2))
      this.ringVel = new Array(this.field.rings.length).fill(0)
    }
  }

  /**
   * A webfont that finishes loading after the first frame would otherwise stay baked as
   * fallback glyphs forever — this drops the sprite cache and repaints.
   */
  refreshFonts(): void {
    this.sprites.clear()
    this.emCache.clear()
    this.family = this.fontStack()
    this.refreshField(true)
    this.renderOnce()
  }

  private applyQuality(q: number): void {
    const next = clamp(q, 1, 2)
    if (Math.abs(next - this.quality) < 0.01) return
    this.quality = next
    this.sprites.clear() // sprites bake the raster scale in
    this.resize()
  }

  private resize(): void {
    if (!this.canvas.isConnected && this.canvas.parentElement === null) return
    // Layout size, not the painted rect: a parent that animates `transform: scale()`
    // would otherwise hand us a 5 px rect at mount and the canvas would stay blurry forever.
    this.resizeCount++
    const rect = this.canvas.getBoundingClientRect()
    const w = Math.max(1, Math.round(this.canvas.offsetWidth || rect.width))
    const h = Math.max(1, Math.round(this.canvas.offsetHeight || rect.height))
    // Render at the *real* device pixel ratio. Down-sampling a 368 px globe to 1.9x and
    // letting the browser stretch it back to 3x is what made the orb look soft and smeared.
    this.dpr = clamp((typeof window !== 'undefined' ? window.devicePixelRatio : 1) || 1, 1, 2.5)
    this.width = w
    this.height = h
    // A 92 px hero orb has almost no pixels to spare, so dropping resolution there only
    // buys blur — the adaptive quality is allowed to bite on the big instances instead.
    const eff = w <= 140 || h <= 140 ? Math.max(this.quality, 1) : this.quality
    const bw = Math.max(1, Math.round(w * this.dpr * eff))
    const bh = Math.max(1, Math.round(h * this.dpr * eff))
    if (this.canvas.width !== bw || this.canvas.height !== bh) {
      this.canvas.width = bw
      this.canvas.height = bh
    }
    this.refreshField(true)
    this.renderOnce()
  }

  private bind(): void {
    if (typeof ResizeObserver !== 'undefined') {
      this.resizeObserver = new ResizeObserver(() => this.resize())
      this.resizeObserver.observe(this.canvas)
    }
    if (typeof IntersectionObserver !== 'undefined') {
      this.intersectionObserver = new IntersectionObserver(entries => {
        const e = entries[0]
        this.visible = Boolean(e?.isIntersecting)
        if (this.visible) this.startLoop()
        else this.stopLoop()
      }, { threshold: 0.01 })
      this.intersectionObserver.observe(this.canvas)
    }
    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', this.onVisibility)
    }
    if (this.cfg.interactive) {
      this.canvas.addEventListener('pointerdown', this.onPointerDown)
      this.canvas.addEventListener('pointermove', this.onPointerMove)
      this.canvas.addEventListener('pointerup', this.onPointerUp)
      this.canvas.addEventListener('pointercancel', this.onPointerUp)
      this.canvas.addEventListener('pointerleave', this.onPointerLeave)
    }
  }

  private unbind(): void {
    this.resizeObserver?.disconnect()
    this.intersectionObserver?.disconnect()
    this.resizeObserver = null
    this.intersectionObserver = null
    if (typeof document !== 'undefined') {
      document.removeEventListener('visibilitychange', this.onVisibility)
    }
    this.canvas.removeEventListener('pointerdown', this.onPointerDown)
    this.canvas.removeEventListener('pointermove', this.onPointerMove)
    this.canvas.removeEventListener('pointerup', this.onPointerUp)
    this.canvas.removeEventListener('pointercancel', this.onPointerUp)
    this.canvas.removeEventListener('pointerleave', this.onPointerLeave)
  }

  private localPoint(ev: PointerEvent | MouseEvent): { x: number; y: number } {
    const rect = this.canvas.getBoundingClientRect()
    return { x: ev.clientX - rect.left, y: ev.clientY - rect.top }
  }

  private onPointerDown = (ev: PointerEvent) => {
    if (!this.cfg.interactive) return
    const p = this.localPoint(ev)
    this.drag = { x: p.x, y: p.y, dragging: true, moved: 0, downAt: this.now(), pointerId: ev.pointerId }
    this.pointer = { x: p.x, y: p.y, active: true }
    try {
      this.canvas.setPointerCapture(ev.pointerId)
    } catch {
      /* not all browsers support capture on canvas */
    }
    ev.preventDefault()
  }

  private onPointerMove = (ev: PointerEvent) => {
    if (!this.cfg.interactive) return
    const p = this.localPoint(ev)
    this.pointer = { x: p.x, y: p.y, active: true }
    if (!this.drag.dragging) {
      if (!this.running) this.renderOnce()
      return
    }
    const dx = p.x - this.drag.x
    const dy = p.y - this.drag.y
    this.drag.x = p.x
    this.drag.y = p.y
    this.drag.moved += Math.abs(dx) + Math.abs(dy)
    this.yaw += dx * 0.0062
    this.tiltOffset = clamp(this.tiltOffset + dy * 0.0042, -0.65, 0.65)
    // a sweep spins the ring under the pointer and its neighbours
    const pointerLat = this.latitudeAt(p.y)
    const rings = this.field.rings
    for (let i = 0; i < rings.length; i++) {
      const proximity = 1 - Math.min(1, Math.abs(rings[i].latitude01 - pointerLat) / 0.55)
      if (proximity <= 0) continue
      this.ringVel[i] += dx * 0.02 * this.cfg.brush * proximity
    }
  }

  private onPointerUp = (ev: PointerEvent) => {
    if (!this.cfg.interactive) return
    const wasDrag = this.drag.moved > 6
    const held = this.now() - this.drag.downAt
    this.drag.dragging = false
    try {
      if (this.drag.pointerId >= 0) this.canvas.releasePointerCapture(this.drag.pointerId)
    } catch {
      /* ignore */
    }
    this.drag.pointerId = -1
    if (!wasDrag && held < 700 && this.cfg.clickPulse) {
      const p = this.localPoint(ev)
      const hit = this.pointOnGlobe(p.x, p.y)
      // the wave is born where the finger actually landed: middle → both sides,
      // bottom → up over the top
      this.pulse(hit.latitude, { longitude: hit.longitude })
    }
  }

  private onPointerLeave = () => {
    this.pointer.active = false
    if (!this.running) this.renderOnce()
  }

  /**
   * Which point of the globe is under a screen pixel (near hemisphere)?
   *
   * Inverts the exact pipeline the renderer uses — perspective, yaw, tilt — so a click at
   * the visual centre really is the front of the sphere and a click near the bottom edge
   * really is the south pole, whatever the current rotation is.
   */
  pointOnGlobe(x: number, y: number): { latitude: number; longitude: number } {
    const radius = Math.max(1, this.radius())
    const nx = (x - this.width / 2) / radius
    const ny = (this.height / 2 - y) / radius
    const rr = Math.min(1, Math.hypot(nx, ny))
    const persp = this.cfg.perspective * 0.55
    // solve nx = X·k, ny = Y·k, X²+Y²+Z²=1 with k = 1 + persp·Z (a few fixed-point steps)
    let z = Math.sqrt(Math.max(0, 1 - rr * rr))
    for (let i = 0; i < 6; i++) {
      const k = 1 + persp * z
      const lx = nx / Math.max(1e-4, k)
      const ly = ny / Math.max(1e-4, k)
      z = Math.sqrt(Math.max(0, 1 - lx * lx - ly * ly))
    }
    const k = 1 + persp * z
    const viewX = nx / Math.max(1e-4, k)
    const viewY = ny / Math.max(1e-4, k)
    const viewZ = z
    const tiltRad = this.tiltRad()
    // undo screen-plane tilt (Z), then depth lean (X), then spin around the pole (Y)
    const a = tiltRad * TILT_GAIN
    const ca = Math.cos(a), sa = Math.sin(a)
    const ux = viewX * ca + viewY * sa
    const uy = -viewX * sa + viewY * ca
    const lean = AXIS_LEAN * Math.min(1, Math.abs(tiltRad) / ((57 * Math.PI) / 180 * TILT_GAIN))
    const cl = Math.cos(lean), sl = Math.sin(lean)
    const y1 = uy * cl + viewZ * sl
    const z1 = -uy * sl + viewZ * cl
    const cyaw = Math.cos(this.yaw), syaw = Math.sin(this.yaw)
    const x0 = ux * cyaw - z1 * syaw
    const z0 = ux * syaw + z1 * cyaw
    const y0 = y1
    return {
      latitude: clamp(Math.asin(clamp(y0, -1, 1)) / (Math.PI / 2), -1, 1),
      longitude: Math.atan2(x0, z0),
    }
  }

  /** Convert a screen y to a latitude on the near hemisphere (−1 bottom … +1 top). */
  latitudeAt(screenY: number): number {
    const radius = this.radius()
    const cy = this.height / 2
    return clamp((cy - screenY) / Math.max(1, radius), -1, 1)
  }

  /** Current tilt in radians: the configured lean plus any live drag offset. */
  private tiltRad(): number {
    return ((this.cfg.tilt * Math.PI) / 180) + this.tiltOffset
  }

  private radius(): number {
    return (Math.min(this.width, this.height) / 2) * this.cfg.size
  }

  private startLoop(): void {
    if (this.disposed || this.running || this.pausedByUser) return
    if (this.cfg.paused || this.cfg.prefersReducedMotion) return
    if (!this.visible) return
    if (typeof requestAnimationFrame === 'undefined') return
    this.running = true
    this.lastTs = 0
    this.raf = requestAnimationFrame(this.frame)
  }

  private stopLoop(): void {
    this.running = false
    if (this.raf && typeof cancelAnimationFrame !== 'undefined') cancelAnimationFrame(this.raf)
    this.raf = 0
  }

  private frame = (ts: number) => {
    if (!this.running || this.disposed) return
    this.frameCount++
    const dtRaw = this.lastTs ? (ts - this.lastTs) / 1000 : 1 / 60
    this.lastTs = ts
    const dt = clamp(dtRaw, 0, 0.05)
    this.frameMs = this.frameMs * 0.9 + dtRaw * 1000 * 0.1
    this.adaptQuality()
    const tS = typeof performance !== 'undefined' ? performance.now() : 0
    this.step(dt, ts)
    if (tS) this.stepMs = this.stepMs * 0.9 + (performance.now() - tS) * 0.1
    const t0 = typeof performance !== 'undefined' ? performance.now() : 0
    this.draw(ts)
    if (t0) this.drawMs = this.drawMs * 0.9 + (performance.now() - t0) * 0.1
    this.raf = requestAnimationFrame(this.frame)
  }

  private adaptQuality(): void {
    if (!this.options.autoQuality) return
    // Time-based, not frame-based: on a device that is already at 6 fps a "40 slow frames"
    // rule takes seven seconds to react — by which point the user has given up.
    if (this.frameMs > 26) {
      this.slowMs += this.frameMs
      this.fastMs = 0
      // Thin the glyphs, never the resolution: a blurred globe reads as "broken", a slightly
      // sparser one reads as intentional. Density is what a slow phone can afford to lose.
      if (this.slowMs > 700) {
        this.slowMs = 0
        // 1st: fewer rows (cheap, invisible). Only when that is exhausted: a slightly
        // coarser raster, which is the last thing a text globe wants to give away.
        if (this.density > MIN_DENSITY) this.setDensity(Math.max(MIN_DENSITY, this.density - 0.1))
        else if (this.quality > 0.86) this.applyQuality(Math.max(0.85, this.quality - 0.15))
      }
    } else if (this.frameMs < 20) {
      this.fastMs += 16
      this.slowMs = 0
      if (this.fastMs > 2500) {
        this.fastMs = 0
        if (this.quality < this.targetQuality) this.applyQuality(Math.min(this.targetQuality, this.quality + 0.15))
        else if (this.density < 1) this.setDensity(Math.min(1, this.density + 0.08))
      }
    } else {
      this.slowMs = 0
      this.fastMs = 0
    }
  }

  /** Advance all motion by `dt` seconds. Pure-ish: no drawing. */
  step(dt: number, now: number): void {
    const target = targetsFor(this.state)
    // COMPLETED / ERROR settle back to idle on their own
    if ((this.state === 'COMPLETED' || this.state === 'ERROR') && now - this.lastStateChange > SETTLE_AFTER_MS) {
      this.state = 'IDLE'
      this.lastStateChange = now
    }
    this.motion.spinMul = approach(this.motion.spinMul, targetsFor(this.state).spinMul, dt, 0.45)
    this.motion.flowMul = approach(this.motion.flowMul, targetsFor(this.state).flowMul, dt, 0.45)
    this.motion.energy = approach(this.motion.energy, targetsFor(this.state).energy, dt, 0.5)
    this.motion.jitter = approach(this.motion.jitter, targetsFor(this.state).jitter, dt, 0.25)
    this.motion.presence = approach(this.motion.presence, target.presence, dt, 0.5)

    // soft sequential waves, only while real reasoning is streaming
    if (target.waveInterval > 0 && now - this.lastWaveAt > target.waveInterval) {
      this.lastWaveAt = now
      const lat = ((now / 1000) % 2) - 1 // alternate sides deterministically
      this.pulses.add(lat * 0.9, now, { strength: 0.28 * this.cfg.intensity, duration: 2600 })
    }

    this.yaw += this.cfg.spin * this.motion.spinMul * dt
    const flow = this.cfg.flow * this.motion.flowMul
    for (let i = 0; i < this.field.rings.length; i++) {
      const dir = this.field.rings[i].dir
      this.ringPhase[i] += flow * dir * dt
      // drag momentum decays exponentially (frame-rate independent)
      this.ringVel[i] *= Math.exp(-dt / 0.55)
      this.ringPhase[i] += this.ringVel[i] * dt
      if (this.ringPhase[i] > Math.PI * 2) this.ringPhase[i] -= Math.PI * 2
      if (this.ringPhase[i] < -Math.PI * 2) this.ringPhase[i] += Math.PI * 2
    }
    this.tiltOffset *= Math.exp(-dt / 1.2)
    this.pulses.tick(now)
  }

  private renderOnce(): void {
    this.draw(this.now())
  }

  /** Copy the current frame so it can be dissolved into the next one. */
  private captureGhost(): void {
    if (typeof document === 'undefined') return
    if (!this.canvas.width || !this.canvas.height) return
    let snap = this.ghost?.snap
    if (!snap) snap = document.createElement('canvas')
    snap.width = this.canvas.width
    snap.height = this.canvas.height
    const c = snap.getContext('2d')
    if (!c) return
    c.clearRect(0, 0, snap.width, snap.height)
    c.drawImage(this.canvas, 0, 0)
    this.ghost = { snap, from: this.now(), ms: 520 }
  }

  /** Draw the current state. Kept allocation-light: one reused buffer, cached styles. */
  draw(now: number): void {
    const ctx = this.ctx
    if (!ctx) return
    const { width: w, height: h, quality } = this
    const s = this.dpr * quality
    ctx.setTransform(1, 0, 0, 1, 0, 0)
    ctx.clearRect(0, 0, this.canvas.width, this.canvas.height)
    if (w <= 0 || h <= 0) return

    const radius = this.radius()
    const cx = w / 2
    const cy = h / 2
    const tiltRad = this.tiltRad()
    const front = parseColor(this.cfg.colors.front)
    const back = parseColor(this.cfg.colors.back)
    const highlightInk = parseColor(this.cfg.colors.highlight, front)
    const jitter = this.motion.jitter
    this.family = this.fontStack()
    const glyphs = this.field.glyphs
    const rings = this.field.rings
    const pointerRadius = radius * 0.55

    // Stable per-ring orientation (the projected major axis of each latitude ellipse).
    // Using the *local* projected tangent directly makes letters swing 90° and flip upside
    // down as they cross the silhouette; anchoring to the ring's front tangent keeps every
    // row continuous all the way round the sphere.
    const baseAngles = this.ringBaseAngles()
    const birth = smoothstep(0, 680, now - this.bornAt)
    const bloom = 0.78 + 0.22 * (1 - Math.pow(1 - birth, 3))
    if (birth <= 0.001) return

    // back-to-front so the near hemisphere covers the far one
    const order = this.drawOrder(glyphs.length)

    if (this.cfg.rim > 0.01) {
      const rimGrad = ctx.createRadialGradient(cx * s, cy * s, radius * s * 0.55, cx * s, cy * s, radius * s * 1.02)
      const rimInk = rgba(highlightInk, this.cfg.rim * 0.05)
      rimGrad.addColorStop(0, 'rgba(0,0,0,0)')
      rimGrad.addColorStop(1, rimInk)
      ctx.setTransform(1, 0, 0, 1, 0, 0)
      ctx.fillStyle = rimGrad
      ctx.beginPath()
      ctx.arc(cx * s, cy * s, radius * s * 1.02, 0, Math.PI * 2)
      ctx.fill()
    }
    for (let k = 0; k < order.length; k++) {
      const g = glyphs[order[k]]
      const ring = g.ring >= 0 ? rings[g.ring] : null
      const pulse = this.pulses.sample(g.latitude01, g.theta + (ring ? this.ringPhase[g.ring] : 0), now, this.cfg.intensity)
      const phase = ring ? this.ringPhase[g.ring] + (ring.dir < 0 ? -pulse.twist : pulse.twist) : pulse.twist * 0.5
      const theta = g.theta + phase
      const ringRadius = (ring ? ring.radius : Math.cos(g.latitude)) * (1 + pulse.swell)
      const yUnit = ring ? ring.y : Math.sin(g.latitude)
      const gx = Math.sin(theta) * ringRadius
      const gz = Math.cos(theta) * ringRadius
      // globe space is unit-length — scale to pixels before projecting
      const rotated = transform({ x: gx * radius, y: yUnit * radius, z: gz * radius }, this.yaw, tiltRad)
      const p = project(rotated, {
        radius,
        perspective: this.cfg.perspective,
        cx,
        cy,
      })
      // True 3D tangent of the latitude circle at this exact longitude. A letter glued to
      // the sphere is oriented along this tangent and foreshortened by its projection onto
      // the screen: sqrt(1 - (tangent.z/|tangent|)²). Near the silhouette the tangent points
      // away from the viewer, so the letter's *width* collapses into a sliver lying flat on
      // the surface instead of standing up as a full-width rotated glyph.
      const tv = transform(
        { x: Math.cos(theta) * ringRadius, y: 0, z: -Math.sin(theta) * ringRadius },
        this.yaw,
        tiltRad,
      )
      const tLen = Math.hypot(tv.x, tv.y, tv.z) || 1
      const tangentProjection = Math.sqrt(Math.max(0, 1 - Math.pow(tv.z / tLen, 2)))
      const rawAng = Math.atan2(-tv.y, tv.x)
      // lighting: one soft key light from the upper left, like the reference globe.
      const nx = rotated.x / radius, ny = rotated.y / radius, nz = rotated.z / radius
      const lit = clamp(nx * LIGHT.x + ny * LIGHT.y + nz * LIGHT.z, 0, 1)

      const depthT = (p.depth + 1) / 2 // 0 far … 1 near
      let ink = p.front ? front : back
      const lightStrength = clamp((radius - 38) / 70, 0.25, 1) * 0.22
      const frontLit = 1 - (1 - lit) * lightStrength
      let alpha = p.front ? 0.90 + 0.10 * frontLit : this.cfg.backOpacity * (0.85 + 0.15 * depthT)

      // Facing: letters at the silhouette are seen edge-on, so they squeeze horizontally
      // and fade gently. A soft fade across the limb also hides the front↔back hand-off.
      // Normalise by the ring's own maximum z so polar rows aren't mistaken for edge-on glyphs
      const facing = clamp(Math.abs(nz) / Math.max(0.2, ringRadius), 0, 1)
      const edgeFade = smoothstep(0.04, 0.26, facing)
      if (edgeFade <= 0.02) continue
      const squash = 0.24 + 0.76 * tangentProjection
      // Hair-thin slivers at the extreme limb read as white noise; fade them out.
      const limbFade = smoothstep(0.08, 0.32, tangentProjection)
      if (limbFade <= 0.02) continue
      alpha *= (p.front ? (0.55 + 0.45 * facing) : 1) * edgeFade * limbFade

      // silhouette rim: letters near the edge pick up the bright rim tint (reference rim 0.71)
      const edge = edgeFactor(gx * p.scale, yUnit * p.scale, 1)
      const rimT = this.cfg.rim * Math.pow(edge, 5)
      if (rimT > 0.01) {
        // Only two inks (front/back + highlight): a continuous rim colour mix would create
        // dozens of sprite buckets and reintroduce the per-frame cache churn we fixed.
        if (rimT > 0.25) ink = highlightInk
        alpha = Math.min(1, alpha + rimT * 0.08)
      }

      // pointer highlight
      if (this.cfg.highlight > 0 && this.pointer.active) {
        const dx = p.sx - this.pointer.x
        const dy = p.sy - this.pointer.y
        const d = Math.hypot(dx, dy)
        if (d < pointerRadius) {
          const t = Math.pow(1 - d / pointerRadius, 2.2) * this.cfg.highlight
          if (t > 0.25) ink = highlightInk
          alpha = Math.min(1, alpha + t * 0.5)
        }
      }

      // pulse energy lights the rings as the wave passes
      if (pulse.energy > 0.001) {
        if (pulse.energy > 0.3) ink = highlightInk
        alpha = Math.min(1, alpha + pulse.energy * 0.28)
      }
      alpha *= this.motion.presence * birth
      if (alpha <= 0.02) continue

      let sx = p.sx
      let sy = p.sy
      if (jitter > 0.02) {
        // bounded, deterministic disturbance: ±0.8px (no random noise per frame)
        sx += Math.sin(now * 0.05 + k) * 0.8 * jitter
        sy += Math.cos(now * 0.043 + k * 1.7) * 0.7 * jitter
      }

      const shrink = 0.82 + 0.18 * facing
      // depthSize never exceeds 1: growing front letters past their reserved advance makes
      // the phrase collide with itself. The far hemisphere still shrinks for depth.
      const depthSize = Math.min(1, Math.pow(clamp(p.scale, 0.4, 2.2), 0.5))
      // Persian has taller ascenders/descenders than Latin caps: trim its em slightly so
      // words stay inside their band instead of colliding with neighbouring rings.
      const drawSize = Math.max(MIN_FONT_PX, g.fontSize * radius * depthSize * shrink * bloom * (g.rtl ? 0.78 : 1))
      // On the far hemisphere the ring's text runs right-to-left in screen space; using the
      // reversed unit sequence there makes the purple back-face words read forward too.
      const unit = p.front ? g.char : (ring ? ring.revUnits[g.unitIndex % ring.revUnits.length] : g.char)
      const sprite = this.spriteFor(unit, ink, drawSize * s, g.rtl)
      if (!sprite) continue
      const kScale = drawSize / sprite.px
      const dw = sprite.w * kScale * squash
      const dh = sprite.h * kScale
      // Follow the true surface tangent on the near hemisphere (no artificial clamp, so
      // letters curve with the sphere). On the far hemisphere the tangent reverses; fold
      // it back by π and mirror so back words stay upright and read forward.
      const baseAng = ring ? baseAngles[g.ring] : 0
      const dev = wrapPi(rawAng - baseAng - (p.front ? 0 : Math.PI))
      const ang = baseAng + (p.front ? dev : -dev)
      const ca = Math.cos(ang) * s
      const sa = Math.sin(ang) * s
      // translate to the glyph, rotate onto the tangent, then draw centred
      ctx.globalAlpha = alpha
      ctx.setTransform(ca, sa, -sa, ca, s * sx, s * sy)
      ctx.drawImage(sprite.canvas, -dw / 2, -dh / 2, dw, dh)
    }
    ctx.setTransform(1, 0, 0, 1, 0, 0)
    ctx.globalAlpha = 1

    // Dissolve: the previous wording fades away over the new one, so a step-title change
    // reads as the globe re-forming rather than a hard cut.
    if (this.ghost) {
      const t = (now - this.ghost.from) / Math.max(1, this.ghost.ms)
      if (t >= 1) this.ghost = null
      else {
        ctx.globalAlpha = Math.pow(1 - t, 1.5)
        ctx.drawImage(this.ghost.snap, 0, 0)
        ctx.globalAlpha = 1
      }
    }
  }

  /**
   * Stable front-tangent angle of every latitude ring in screen space.
   * Sampling the front-most point of the ring and projecting its local tangent gives the
   * row's visual slope, independent of the text flow phase and free of any discontinuity at
   * the silhouette (the raw per-glyph `atan2` used to flip 90°/180° there).
   */
  private ringBaseAngles(): number[] {
    const rings = this.field.rings
    const out = new Array<number>(rings.length).fill(0)
    const tiltRad = this.tiltRad()
    const radius = this.radius()
    const persp = { radius, perspective: this.cfg.perspective, cx: 0, cy: 0 }
    for (let i = 0; i < rings.length; i++) {
      const r = rings[i].radius
      const yUnit = rings[i].y
      let bestZ = -Infinity, bestTh = 0
      for (let j = 0; j < 24; j++) {
        const th = (j * Math.PI * 2) / 24
        const z = transform({ x: Math.sin(th) * r * radius, y: yUnit * radius, z: Math.cos(th) * r * radius }, this.yaw, tiltRad).z
        if (z > bestZ) { bestZ = z; bestTh = th }
      }
      const d = 0.01
      const at = (th: number) => project(transform({ x: Math.sin(th) * r * radius, y: yUnit * radius, z: Math.cos(th) * r * radius }, this.yaw, tiltRad), persp)
      const p0 = at(bestTh - d), p1 = at(bestTh + d)
      out[i] = Math.atan2(p1.sy - p0.sy, p1.sx - p0.sx)
    }
    return out
  }

  private _order: number[] = []
  /** Depth-sorted draw order, computed from the un-rotated z (cheap and stable). */
  private drawOrder(n: number): number[] {
    if (this._order.length !== n) {
      this._order = new Array(n)
      for (let i = 0; i < n; i++) this._order[i] = i
    }
    const rings = this.field.rings
    const glyphs = this.field.glyphs
    // bucket the z of each glyph once (no per-glyph allocation)
    const zs = this._order.map(i => {
      const g = glyphs[i]
      const ring = g.ring >= 0 ? rings[g.ring] : null
      const r = ring ? ring.radius : Math.cos(g.latitude)
      return Math.cos(g.theta + (ring ? this.ringPhase[g.ring] : 0)) * r
    })
    this._order.sort((a, b) => zs[a] - zs[b])
    return this._order
  }

  /**
   * Build (and cache) a canvas style: ~14k fillStyle strings per second otherwise,
   * which is exactly the kind of work that makes a chat UI janky.
   */
  /**
   * Glyph sprite cache.
   *
   * The old version keyed sprites by (char, ink, alpha, size) — with per-glyph lighting and a
   * continuous size that meant a fresh canvas almost every frame, which is what made the
   * globe crawl on a phone. Now a glyph is baked once per (character, ink, resolution bucket)
   * and drawn scaled; opacity is applied with `globalAlpha` at draw time, which costs nothing.
   */
  private spriteFor(unit: string, ink: Rgba, devicePx: number, rtl = false): { canvas: HTMLCanvasElement; w: number; h: number; px: number } | null {
    const BUCKETS = [24, 48, 96, 160, 240]
    const need = Math.max(1, devicePx) * 1.06
    const px = BUCKETS.find(b => b >= need) ?? BUCKETS[BUCKETS.length - 1]
    const inkKey = ((ink.r >> 5) << 6) | ((ink.g >> 5) << 3) | (ink.b >> 5)
    const key = `${rtl ? 'R' : 'L'}|${unit}|${inkKey}|${px}`
    const hit = this.sprites.get(key)
    if (hit) return hit
    if (typeof document === 'undefined') return null
    const off = document.createElement('canvas')
    const octx = off.getContext('2d')
    if (!octx) return null
    octx.direction = rtl ? 'rtl' : 'ltr'
    octx.font = `${this.cfg.fontWeight} ${px}px ${this.family}`
    const width = Math.max(1, Math.ceil(octx.measureText(unit).width))
    const height = Math.max(1, Math.ceil(px * 1.3))
    off.width = width + 4
    off.height = height + 4
    octx.direction = rtl ? 'rtl' : 'ltr'
    octx.font = `${this.cfg.fontWeight} ${px}px ${this.family}`
    octx.textAlign = 'center'
    octx.textBaseline = 'middle'
    octx.fillStyle = rgba(ink, 1)
    // One full RTL word is drawn as a single shaped string, so Persian joins stay intact.
    octx.fillText(unit, off.width / 2, off.height / 2)
    const sprite = { canvas: off, w: off.width, h: off.height, px }
    this.sprites.set(key, sprite)
    if (this.sprites.size > 4000) this.sprites.clear()
    return sprite
  }


  private fontStack(): string {
    const family = this.cfg.fontFamily?.trim()
    if (family) return family
    const root = typeof getComputedStyle !== 'undefined' && this.canvas
      ? getComputedStyle(this.canvas).fontFamily
      : ''
    return root || 'system-ui, -apple-system, Segoe UI, sans-serif'
  }

  /** First glyphs with their projected position — used by the visual/debug harness. */
  debugSamples(n = 5): Array<{ char: string; sx: number; sy: number; size: number; radius: number; yUnit: number }> {
    const radius = this.radius()
    const tiltRad = (this.cfg.tilt * Math.PI) / 180
    const out: Array<{ char: string; sx: number; sy: number; size: number; radius: number; yUnit: number }> = []
    for (const g of this.field.glyphs.slice(0, n)) {
      const ring = g.ring >= 0 ? this.field.rings[g.ring] : null
      const theta = g.theta + (ring ? this.ringPhase[g.ring] : 0)
      const ringRadius = (ring ? ring.radius : Math.cos(g.latitude))
      const yUnit = ring ? ring.y : Math.sin(g.latitude)
      const p = project(transform({ x: Math.sin(theta) * ringRadius * radius, y: yUnit * radius,
        z: Math.cos(theta) * ringRadius * radius }, this.yaw, tiltRad), {
        radius, perspective: this.cfg.perspective, cx: this.width / 2, cy: this.height / 2,
      })
      out.push({ char: g.char, sx: p.sx, sy: p.sy, size: g.fontSize * radius * p.scale, radius: ringRadius, yUnit })
    }
    return out
  }

  /** Type size the renderer will use for the current config (for tests/debug). */
  fontSizeUnits(): number {
    return fontSizeFor(this.cfg)
  }
}

/** Lowest glyph density the adaptive controller will go to on a slow device. */
const MIN_DENSITY = 0.5

function stripOptions(o: EngineOptions): Partial<OrbitalConfig> {
  const { autoQuality: _a, mobileQuality: _m, ...rest } = o
  return rest
}

function signatureOf(cfg: OrbitalConfig): string {
  return [cfg.text, cfg.layout, cfg.bands, cfg.glyphScale, cfg.spacing, cfg.letterSpacing, cfg.lineHeight, cfg.fontSize, (cfg.ringText || []).join('~'), cfg.uppercase].join('|')
}

function smoothstep(a: number, b: number, x: number): number {
  const t = clamp((x - a) / Math.max(1e-6, b - a), 0, 1)
  return t * t * (3 - 2 * t)
}

function wrapPi(a: number): number {
  let d = a
  while (d > Math.PI) d -= Math.PI * 2
  while (d < -Math.PI) d += Math.PI * 2
  return d
}
