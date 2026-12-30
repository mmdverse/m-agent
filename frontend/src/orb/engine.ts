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
import { buildField, fontSizeFor, type GlyphDef, type GlyphField, type RingDef } from './layout'
import {
  approach,
  AXIS_LEAN,
  clamp,
  latitudeFromKey,
  mix,
  parseColor,
  project,
  rgba,
  tangentFrame,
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
  backOpacity: 0.20,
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
/** Duration of the row-swap wave that rolls new wording down the globe on a text change. */
const SWAP_MS = 1300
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
  /**
   * Row-swap transition: the previous field, kept while a vertical wave sweeps down the
   * globe and each ring flips to the new wording as the crest passes it (instead of the
   * whole globe snapping to new text at once).
   */
  private prevField: GlyphField | null = null
  private swapAt = 0
  /** Stash between the text change and the (possibly incompatible) field rebuild. */
  private pendingSwapFrom: GlyphField | null = null
  private pendingSwapAt = 0
  /** Old frame, faded out when the text changes but the rows cannot be paired up. */
  private ghost: { snap: HTMLCanvasElement; from: number; ms: number } | null = null
  private lastText = ''
  private lastRingText = ''
  private pulses = new PulseField()

  private yaw = 0
  /** Free rotation around the view's horizontal axis (vertical drag) — never springs back. */
  private pitch = 0
  /** Flick momentum for the free rotation (rad/s), decays after release. */
  private yawVel = 0
  private pitchVel = 0
  private lastMoveAt = 0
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
      this.pulses.add(0, this.now(), { strength: 0.32, duration: 1700 })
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
      // keep the old field: a vertical wave sweeps down the globe and every ring flips to
      // the new wording as the crest passes it (see draw()).
      // If a wave is still travelling, DO NOT restart it: restarting re-flips rows that
      // already flipped, which under streaming (text settles every ~520 ms, wave takes
      // 1300 ms) made the globe look stuck and then suddenly re-run. The rows above the
      // crest already draw the newest field, so finishing the current wave is enough.
      const waveActive = this.prevField !== null &&
        this.now() - this.swapAt < SWAP_MS &&
        this.prevField.rings.length === this.field.rings.length
      if (!waveActive) {
        this.pendingSwapFrom = this.field
        this.pendingSwapAt = this.now()
      }
    }
    this.refreshField(before !== signatureOf(this.cfg))
    if (this.pendingSwapFrom) {
      const sameRows = this.field.layout === 'bands' &&
        this.pendingSwapFrom.layout === 'bands' &&
        this.pendingSwapFrom.rings.length === this.field.rings.length
      if (sameRows) {
        this.prevField = this.pendingSwapFrom
        this.swapAt = this.pendingSwapAt
      } else {
        // rows cannot be paired 1:1 (density drop, layout switch): dissolve instead
        this.captureGhost()
      }
      this.pendingSwapFrom = null
    }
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
    if (state === 'ERROR') this.pulse(0, { strength: 0.85, duration: 1100 })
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
        const pc = Math.cos(this.pitch), ps = Math.sin(this.pitch)
        const q = transform({ x: Math.sin(lon) * rr * radius, y: yUnit * radius, z: Math.cos(lon) * rr * radius }, this.yaw, tiltRad)
        const p = project(
          rotXv(q, pc, ps),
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
    stepMs: number; frameMs: number; resizes: number; density: number; slow: number; slowMs: number; fontPx: number; pitch: number; swap: number; swapRows: number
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
      pitch: Math.round(this.pitch * 1000) / 1000,
      swap: this.prevField ? Math.max(0, Math.round(this.swapAt + SWAP_MS - this.now())) : 0,
      swapRows: this.swapRowsNow(),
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
  /**
   * Animation clock. It advances ONLY by the clamped frame delta, so a main-thread stall
   * (streaming JSON, markdown re-parse on a phone) pauses the motion instead of letting
   * wall-clock time teleport every wave and swap to its end state. Paused/tab-hidden
   * freezes therefore resume exactly where they stopped — no "suddenly it re-runs".
   */
  private simTime = 0
  private now(): number {
    return this.simTime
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
          c.font = `${this.spriteWeight(rtl)} 100px ${this.family}`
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
      }, { threshold: 0.01, rootMargin: '96px 0px 96px 0px' })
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
    const nowMs = this.now()
    const dtMove = Math.max(8, nowMs - this.lastMoveAt) / 1000
    this.lastMoveAt = nowMs
    // free rotation: horizontal drag spins the globe, vertical drag rolls it over its
    // poles — any direction, no spring-back, with flick momentum on release
    this.yaw += dx * 0.0062
    this.pitch += dy * 0.0050
    this.yawVel = clamp((dx * 0.0062) / dtMove, -7, 7)
    this.pitchVel = clamp((dy * 0.0050) / dtMove, -7, 7)
    // a sweep spins the ring under the pointer and its neighbours
    const pointerLat = this.pointOnGlobe(p.x, p.y).latitude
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
    // undo the free pitch first — it is applied outermost (view space), so a vertical
    // drag always rolls the globe around the *screen* horizontal axis, whatever the yaw
    const cp = Math.cos(this.pitch), sp = Math.sin(this.pitch)
    const pitX = viewX
    const pitY = viewY * cp + viewZ * sp
    const pitZ = -viewY * sp + viewZ * cp
    const tiltRad = this.tiltRad()
    // undo screen-plane tilt (Z), then depth lean (X), then spin around the pole (Y)
    const a = tiltRad * TILT_GAIN
    const ca = Math.cos(a), sa = Math.sin(a)
    const ux = pitX * ca + pitY * sa
    const uy = -pitX * sa + pitY * ca
    const lean = AXIS_LEAN * Math.min(1, Math.abs(tiltRad) / ((57 * Math.PI) / 180 * TILT_GAIN))
    const cl = Math.cos(lean), sl = Math.sin(lean)
    const y1 = uy * cl + pitZ * sl
    const z1 = -uy * sl + pitZ * cl
    const cyaw = Math.cos(this.yaw), syaw = Math.sin(this.yaw)
    const x0 = ux * cyaw - z1 * syaw
    const z0 = ux * syaw + z1 * cyaw
    return {
      latitude: clamp(Math.asin(clamp(y1, -1, 1)) / (Math.PI / 2), -1, 1),
      longitude: Math.atan2(x0, z0),
    }
  }

  /** Current tilt in radians: the configured screen-plane lean of the latitude rows. */
  private tiltRad(): number {
    return (this.cfg.tilt * Math.PI) / 180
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
    this.simTime += dt * 1000
    this.adaptQuality()
    const tS = typeof performance !== 'undefined' ? performance.now() : 0
    this.step(dt, this.simTime)
    if (tS) this.stepMs = this.stepMs * 0.9 + (performance.now() - tS) * 0.1
    const t0 = typeof performance !== 'undefined' ? performance.now() : 0
    this.draw(this.simTime)
    if (t0) this.drawMs = this.drawMs * 0.9 + (performance.now() - t0) * 0.1
    this.raf = requestAnimationFrame(this.frame)
  }

  private adaptQuality(): void {
    if (!this.options.autoQuality) return
    // Never re-layout DURING a row-swap wave or right after one: a density change rebuilds
    // the field and dissolves the globe, which reads as the globe "suddenly re-running" —
    // the exact artefact mid-stream devices saw when they hovered at the fps threshold.
    if (this.prevField || this.now() - this.swapAt < SWAP_MS + 400) {
      this.slowMs = 0
      return
    }
    // Time-based, not frame-based: on a device that is already at 6 fps a "40 slow frames"
    // rule takes seven seconds to react — by which point the user has given up.
    if (this.frameMs > 26) {
      this.slowMs += this.frameMs
      this.fastMs = 0
      // Thin the glyphs, never the resolution: a blurred globe reads as "broken", a slightly
      // sparser one reads as intentional. Density is what a slow phone can afford to lose.
      // 1200 ms of sustained slowness (not 700): a brief compositor stall must not re-layout
      // the globe — with hysteresis the density only steps on genuinely slow devices.
      if (this.slowMs > 1200) {
        this.slowMs = 0
        // 1st: fewer rows (cheap, invisible). Only when that is exhausted: a slightly
        // coarser raster, which is the last thing a text globe wants to give away.
        if (this.density > MIN_DENSITY) this.setDensity(Math.max(MIN_DENSITY, this.density - 0.1))
        else if (this.quality > 0.86) this.applyQuality(Math.max(0.85, this.quality - 0.15))
      }
    } else if (this.frameMs < 20) {
      this.fastMs += 16
      this.slowMs = 0
      // 4 s of genuinely fast frames before stepping back: drop→recover→drop cycles
      // made the globe visibly re-layout over and over on threshold devices.
      if (this.fastMs > 4000) {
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
      this.pulses.add(lat * 0.9, now, { strength: 0.36 * this.cfg.intensity, duration: 3400 })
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
    // free-rotation momentum: while the pointer is down it is refreshed by every move
    // event and bleeds away fast (a held-still finger must not flick on release);
    // after release it decays gently, like a spun globe in the hand
    if (this.drag.dragging) {
      const bleed = Math.exp(-dt / 0.06)
      this.yawVel *= bleed
      this.pitchVel *= bleed
    } else {
      this.yaw += this.yawVel * dt
      this.pitch += this.pitchVel * dt
      const glide = Math.exp(-dt / 1.1)
      this.yawVel *= glide
      this.pitchVel *= glide
    }
    if (this.pitch > Math.PI * 2) this.pitch -= Math.PI * 2
    if (this.pitch < -Math.PI * 2) this.pitch += Math.PI * 2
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
    const frontInk = parseColor(this.cfg.colors.front)
    const backInk = parseColor(this.cfg.colors.back)
    const highlightInk = parseColor(this.cfg.colors.highlight, frontInk)
    this.family = this.fontStack()
    const glyphs = this.field.glyphs
    const rings = this.field.rings
    const pointerRadius = radius * 0.55

    // Clip every glyph to the sphere's silhouette: a tangent quad whose centre sits right
    // at the limb must never poke outside the globe like a hair.

    const birth = smoothstep(0, 680, now - this.bornAt)
    const bloom = 0.78 + 0.22 * (1 - Math.pow(1 - birth, 3))
    if (birth <= 0.001) return

    // back-to-front so the near hemisphere covers the far one
    const projOpts = { radius, perspective: this.cfg.perspective, cx, cy }
    const SURFACE_EPS = 0.003 // constant, tiny offset along the radial normal (globe units)
    const pc = Math.cos(this.pitch), ps = Math.sin(this.pitch)
    const env: PaintEnv = {
      ctx, s, w, h, radius, projOpts, tiltRad, pc, ps,
      frontInk, backInk, highlightInk, pointerRadius, birth, bloom,
    }

    // Row-swap transition: rings the crest has already passed draw the new field, the rest
    // still draw the previous one — the new wording rolls down the globe with the wave.
    const swapping = this.prevField !== null && now - this.swapAt < SWAP_MS &&
      this.prevField.rings.length === rings.length
    if (swapping && this.prevField) {
      const front01 = 1.06 - 2.12 * clamp((now - this.swapAt) / SWAP_MS, 0, 1)
      const items = this.swapItems(front01)
      for (let k = 0; k < items.length; k++) {
        this.paintGlyph(env, items[k].g, items[k].ring, items[k].boost, now)
      }
    } else {
      const order = this.drawOrder(glyphs.length)
      for (let k = 0; k < order.length; k++) {
        const g = glyphs[order[k]]
        const ring = g.ring >= 0 ? rings[g.ring] : null
        this.paintGlyph(env, g, ring, 0, now)
      }
    }
    if (this.prevField && now - this.swapAt >= SWAP_MS) this.prevField = null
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
   * Paint one glyph: sample the pulse field at its (rotated) position, build the exact
   * projected tangent quad and blit its sprite. `boost` (0…1) is the row-swap crest — it
   * lifts and lights the row that is currently flipping to the new wording.
   */
  private paintGlyph(env: PaintEnv, g: GlyphDef, ring: RingDef | null, boost: number, now: number): void {
    const { ctx, s, radius, tiltRad } = env
    const pulse = this.pulses.sample(g.latitude01, g.theta + (ring ? this.ringPhase[g.ring] : 0), now, this.cfg.intensity)
    const phase = ring ? this.ringPhase[g.ring] + (ring.dir < 0 ? -pulse.twist : pulse.twist) : pulse.twist * 0.5
    const theta = g.theta + phase
    // ---- exact orthonormal tangent frame on the sphere at this glyph ----------------
    const frame = tangentFrame(theta, g.latitude)
    const { normal: N, east: E, north: L } = frame
    // Glyphs sit at a tiny offset above the true sphere. The vertical wave lifts the row
    // it passes (pulse.swell), as does the crest of a text swap (boost).
    const rPx = radius * (1 + 0.003 + pulse.swell + boost * 0.105)
    const pos = rotXv(
      transform({ x: N.x * rPx, y: N.y * rPx, z: N.z * rPx }, this.yaw, tiltRad),
      env.pc, env.ps)
    const p = project(pos, env.projOpts)
    if (p.sx < -radius || p.sx > env.w + radius || p.sy < -radius || p.sy > env.h + radius) return

    const front = p.front
    const depthT = (p.depth + 1) / 2 // 0 far … 1 near
    let ink = front ? env.frontInk : env.backInk
    const lit = clamp((pos.x * LIGHT.x + pos.y * LIGHT.y + pos.z * LIGHT.z) / Math.max(1, radius), 0, 1)
    const frontLit = 1 - (1 - lit) * clamp((radius - 38) / 70, 0.25, 1) * 0.22
    let alpha = front ? 0.90 + 0.10 * frontLit : this.cfg.backOpacity * (0.82 + 0.18 * depthT)

    // Surface facing = |N_rot · view| = |pos.z| / rPx: 1 head-on, 0 at the limb.
    // The affine tangent quad shrinks to a sliver there, so fade it out just like a
    // mipmapped texture does — no hairs poking off the silhouette.
    const facing = clamp(Math.abs(pos.z) / Math.max(1e-3, rPx), 0, 1)
    const edgeFade = smoothstep(0.22, 0.55, facing)
    if (edgeFade <= 0.02) return
    alpha *= (front ? 0.60 + 0.40 * facing : 1) * edgeFade

    // Rim tint follows the *view-space* silhouette, not the globe's polar equator:
    // compressed letters near the limb take the back/highlight ink like the reference.
    const viewEdge = clamp(Math.hypot(pos.x, pos.y) / Math.max(1e-3, rPx), 0, 1)
    const rimT = this.cfg.rim * Math.pow(viewEdge, 4)
    if (rimT > 0.18) ink = env.highlightInk
    if (rimT > 0.01) alpha = Math.min(1, alpha + rimT * 0.08)

    if (this.cfg.highlight > 0 && this.pointer.active) {
      const dx = p.sx - this.pointer.x, dy = p.sy - this.pointer.y
      const d = Math.hypot(dx, dy)
      if (d < env.pointerRadius) {
        const t = Math.pow(1 - d / env.pointerRadius, 2.2) * this.cfg.highlight
        if (t > 0.25) ink = env.highlightInk
        alpha = Math.min(1, alpha + t * 0.5)
      }
    }
    const energy = Math.max(pulse.energy, boost)
    if (energy > 0.001) {
      if (energy > 0.3) ink = env.highlightInk
      alpha = Math.min(1, alpha + energy * 0.28)
    }
    alpha *= this.motion.presence * env.birth
    if (alpha <= 0.02) return

    // Constant physical size on the surface — matches the layout's measured arc-length
    // spacing exactly, so a band never overlaps or gaps regardless of depth. Perspective
    // foreshortening of the tangent quad supplies the depth cue; the swap crest pops the
    // row slightly larger as it flips.
    const drawSize = Math.max(MIN_FONT_PX, g.fontSize * radius * env.bloom * (1 + 0.12 * boost) * (g.rtl ? 0.78 : 1))

    // ---- orientation: unit choice → sprite → exact tangent quad -----------------------
    // The projected up-axis sign is size-independent, so decide the 180° upright rule
    // (rows seen past the poles, or after a free pitch) before fetching the sprite.
    const perspScale = p.scale
    const perspK = this.cfg.perspective / radius
    const lV0 = rotXv(transform(L, this.yaw, tiltRad), env.pc, env.ps)
    const vy0 = perspScale * lV0.y + perspK * lV0.z * pos.y
    const flipped = vy0 < 0

    // Text unit follows the orientation, but ONLY through stable, rotation-locked
    // inputs (hemisphere + own stream index). `flipped` is however a *smooth* view
    // function: it passes through 0 exactly at the glyph's own tangent plane, so the
    // unit must NOT switch there (that is what made letters swap mid-rotation). The
    // drawSize→sprite mapping is orientation-safe for a rotated quad (the upright rule
    // below re-rotates the frame), so the sprite stays on the baseline sequence and
    // only the quad flips — no per-glyph text substitution at the seam.
    const unit = front ? g.char : (ring ? ring.revUnits[g.unitIndex % ring.revUnits.length] : g.char)
    const sprite = this.spriteFor(unit, ink, drawSize * s, g.rtl)
    if (!sprite) return
    const kScale = drawSize / sprite.px
    const halfW = sprite.w * kScale * 0.5
    const halfH = sprite.h * kScale * 0.5

    // Back-hemisphere glyphs mirror the frame's east axis: seen through the globe,
    // +theta runs right-to-left on screen, so negating E makes words read left-to-right.
    // North stays as-is; the upright rule above handles the 180° cases.
    const readFlip = front ? 1 : -1
    const ePx = { x: E.x * halfW * readFlip, y: E.y * halfW * readFlip, z: E.z * halfW * readFlip }
    const lPx = { x: L.x * halfH, y: L.y * halfH, z: L.z * halfH }
    const eV = rotXv(transform(ePx, this.yaw, tiltRad), env.pc, env.ps)
    const lV = rotXv(transform(lPx, this.yaw, tiltRad), env.pc, env.ps)
    // Exact projected half-axes (analytic difference of perspective projection):
    // proj(P+v) − proj(P−v) = 2·(k·v.x + α·P.x, −(k·v.y + α·P.y)), α = persp·v.z/radius.
    // This is the *exact* tangent quad, with zero extra allocations per glyph.
    let ex = perspScale * eV.x + perspK * eV.z * pos.x
    let ey = perspScale * eV.y + perspK * eV.z * pos.y
    let vx = perspScale * lV.x + perspK * lV.z * pos.x
    let vy = perspScale * lV.y + perspK * lV.z * pos.y
    // A 180° rotation preserves the quad's determinant, so this never mirrors.
    if (flipped) {
      ex = -ex; ey = -ey; vx = -vx; vy = -vy
    }

    // Affine map from sprite pixels onto the projected tangent quad. Both axes follow the
    // true surface curvature continuously — no artificial rotation, squash or stand-up.
    // project() flips y (screen down), so the screen axes are E=(ex,−ey) and −L=(−vx,+vy).
    // A whole RTL word is several times wider than a Latin character, so a flat tangent
    // quad lifts its ends ~3-5 px off the sphere — Persian read as "embossed" floating
    // text. Wide word sprites are therefore laid strip-by-strip along the true arc: every
    // strip gets its own tangent frame, depth and limb fade, while the sprite itself is
    // shaped once (joins never break). Narrow units and letters stay on the flat path.
    const wordArc = (sprite.w * kScale) / Math.max(1, rPx)
    const curving = g.rtl && wordArc > 0.18
    if (curving) {
      const nStrips = Math.min(8, Math.max(2, Math.ceil(wordArc / 0.13)))
      const sw = sprite.w / nStrips
      const dir = readFlip * (flipped ? -1 : 1)
      for (let i = 0; i < nStrips; i++) {
        const cx0 = i * sw
        const dPx = (cx0 + sw / 2 - sprite.w / 2) * kScale
        const q = this.surfaceQuad(theta + (dir * dPx) / Math.max(1, rPx), g.latitude,
                                   rPx, env, perspScale, perspK)
        const eVi = rotXv(transform({ x: q.E.x * sw * kScale * 0.5 * readFlip,
          y: q.E.y * sw * kScale * 0.5 * readFlip, z: q.E.z * sw * kScale * 0.5 * readFlip },
          this.yaw, tiltRad), env.pc, env.ps)
        const lVi = rotXv(transform({ x: q.L.x * halfH, y: q.L.y * halfH, z: q.L.z * halfH },
          this.yaw, tiltRad), env.pc, env.ps)
        let sex = perspScale * eVi.x + perspK * eVi.z * q.pos.x
        let sey = perspScale * eVi.y + perspK * eVi.z * q.pos.y
        let svx = perspScale * lVi.x + perspK * lVi.z * q.pos.x
        let svy = perspScale * lVi.y + perspK * lVi.z * q.pos.y
        if (q.flipped) { sex = -sex; sey = -sey; svx = -svx; svy = -svy }
        const facingS = clamp(Math.abs(q.pos.z) / Math.max(1e-3, rPx), 0, 1)
        const fadeS = smoothstep(0.22, 0.55, facingS) * (front ? 0.60 + 0.40 * facingS : 1)
        if (fadeS <= 0.02) continue
        const sa = (2 * sex / sw) * s
        const sb = (-2 * sey / sw) * s
        const sc = (-2 * svx / sprite.h) * s
        const sd = (2 * svy / sprite.h) * s
        if (Math.abs(sa * sd - sb * sc) < 1e-6) continue
        ctx.globalAlpha = alpha * fadeS
        ctx.setTransform(sa, sb, sc, sd, q.p.sx * s, q.p.sy * s)
        ctx.drawImage(sprite.canvas, cx0, 0, sw, sprite.h, -sw / 2, -sprite.h / 2, sw, sprite.h)
      }
      return
    }
    const a = (2 * ex / sprite.w) * s
    const b = (-2 * ey / sprite.w) * s
    const c = (-2 * vx / sprite.h) * s
    const d = (2 * vy / sprite.h) * s
    if (Math.abs(a * d - b * c) < 1e-6) return
    ctx.globalAlpha = alpha
    ctx.setTransform(a, b, c, d, p.sx * s, p.sy * s)
    ctx.drawImage(sprite.canvas, -sprite.w / 2, -sprite.h / 2)
  }

  /** QA: how many rings the in-flight row-swap wave has already flipped (0 when idle). */
  private swapRowsNow(): number {
    if (!this.prevField) return this.field.rings.length
    const front01 = 1.06 - 2.12 * clamp((this.now() - this.swapAt) / SWAP_MS, 0, 1)
    let n = 0
    for (const r of this.field.rings) if (r.latitude01 > front01) n++
    return n
  }

  private _swapBuf: Array<{ g: GlyphDef; ring: RingDef; boost: number; z: number }> = []
  /**
   * Merged draw list for the row-swap transition: rings above the crest come from the new
   * field, rings below it from the previous one, and the crest row carries a boost that
   * lifts and lights it. Depth-sorted like the regular path.
   */
  private swapItems(front01: number): Array<{ g: GlyphDef; ring: RingDef; boost: number; z: number }> {
    const buf = this._swapBuf
    buf.length = 0
    const of = this.prevField
    if (!of) return buf
    const rings = this.field.rings
    for (let i = 0; i < rings.length; i++) {
      const rn = rings[i]
      const ro = of.rings[i]
      const swapped = rn.latitude01 > front01
      const src = swapped ? this.field : of
      const ring = swapped ? rn : ro
      const d = rn.latitude01 - front01
      const boost = Math.exp(-(d * d) / (2 * 0.14 * 0.14))
      const phase = this.ringPhase[i]
      const glyphs = src.glyphs
      for (let j = 0; j < glyphs.length; j++) {
        const g = glyphs[j]
        if (g.ring !== i) continue
        buf.push({ g, ring, boost, z: Math.cos(g.theta + phase) * ring.radius })
      }
    }
    buf.sort((a, b) => a.z - b.z)
    return buf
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
  /**
   * Projected tangent-frame data at ONE surface point (used by the curved-RTL path so a
   * whole Persian word can be laid strip-by-strip along the sphere instead of floating on
   * a flat plane above it).
   */
  private surfaceQuad(theta: number, latitude: number, rPx: number, env: PaintEnv,
                      perspScale: number, perspK: number) {
    const { normal: N, east: E, north: L } = tangentFrame(theta, latitude)
    const pos = rotXv(
      transform({ x: N.x * rPx, y: N.y * rPx, z: N.z * rPx }, this.yaw, env.tiltRad),
      env.pc, env.ps)
    const p = project(pos, env.projOpts)
    const lV0 = rotXv(transform(L, this.yaw, env.tiltRad), env.pc, env.ps)
    const vy0 = perspScale * lV0.y + perspK * lV0.z * pos.y
    return { E, L, pos, p, flipped: vy0 < 0 }
  }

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
    octx.font = `${this.spriteWeight(rtl)} ${px}px ${this.family}`
    const width = Math.max(1, Math.ceil(octx.measureText(unit).width))
    const height = Math.max(1, Math.ceil(px * 1.3))
    off.width = width + 4
    off.height = height + 4
    octx.direction = rtl ? 'rtl' : 'ltr'
    octx.font = `${this.spriteWeight(rtl)} ${px}px ${this.family}`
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


  /** Connected Arabic-script strokes read heavier than Latin at the same weight — bake
   *  RTL word sprites a step lighter so both scripts carry the same visual weight. */
  private spriteWeight(rtl: boolean): number {
    return rtl ? Math.min(500, this.cfg.fontWeight) : this.cfg.fontWeight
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

  /**
   * QA: for the first `n` glyphs of one ring, the unit each frame would draw plus the
   * hemisphere and orientation state — used to prove glyphs never swap during rotation.
   */
  glyphTrace(ringIndex: number, n = 16): Array<{ i: number; ch: string; front: boolean; flipped: boolean; yaw: number; pitch: number }> {
    const ring = this.field.rings[ringIndex]
    if (!ring) return []
    const out: Array<{ i: number; ch: string; front: boolean; flipped: boolean; yaw: number; pitch: number }> = []
    const tiltRad = this.tiltRad()
    const pc = Math.cos(this.pitch), ps = Math.sin(this.pitch)
    const perspScale = 1, perspK = this.cfg.perspective
    let k = 0
    for (const g of this.field.glyphs) {
      if (g.ring !== ringIndex || g.char === ' ') continue
      if (k >= n) break
      k++
      const frame = tangentFrame(g.theta, g.latitude)
      const pos = transform(
        { x: frame.normal.x, y: frame.normal.y, z: frame.normal.z }, this.yaw, tiltRad)
      const lV0 = rotXv(frame.north, pc, ps)
      const vy0 = perspScale * lV0.y + perspK * lV0.z * pos.y
      const front = pos.z > 0
      out.push({ i: g.unitIndex, ch: g.char, front, flipped: vy0 < 0, yaw: +this.yaw.toFixed(3), pitch: +this.pitch.toFixed(3) })
    }
    return out
  }
}

/** Lowest glyph density the adaptive controller will go to on a slow device. */
const MIN_DENSITY = 0.85

function stripOptions(o: EngineOptions): Partial<OrbitalConfig> {
  const { autoQuality: _a, mobileQuality: _m, ...rest } = o
  return rest
}

function signatureOf(cfg: OrbitalConfig): string {
  return [cfg.text, cfg.layout, cfg.bands, cfg.glyphScale, cfg.spacing, cfg.letterSpacing, cfg.lineHeight, cfg.fontSize, (cfg.ringText || []).join('~'), cfg.uppercase].join('|')
}

/** Precomputed per-frame state handed to `paintGlyph` (avoids re-reading cfg per glyph). */
interface PaintEnv {
  ctx: CanvasRenderingContext2D
  /** Device-pixel scale (dpr × quality). */
  s: number
  w: number
  h: number
  radius: number
  projOpts: { radius: number; perspective: number; cx: number; cy: number }
  tiltRad: number
  /** cos/sin of the free pitch rotation (view-space X). */
  pc: number
  ps: number
  frontInk: Rgba
  backInk: Rgba
  highlightInk: Rgba
  pointerRadius: number
  birth: number
  bloom: number
}

/**
 * Rotate a view-space vector around the view's horizontal (X) axis — the free vertical
 * rotation the pointer drag accumulates. `c`/`s` are cos/sin of the pitch angle.
 */
function rotXv(v: { x: number; y: number; z: number }, c: number, s: number): { x: number; y: number; z: number } {
  return { x: v.x, y: v.y * c - v.z * s, z: v.y * s + v.z * c }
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
