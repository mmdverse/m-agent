/**
 * MOrbitalCore — public types.
 *
 * Independent recreation of an "orbital type" globe: latitude rings of real, per-glyph
 * canvas text that rotate in 3D, with a twisting pulse system and an agent-state API.
 * No third-party 3D library: glyphs are drawn with `fillText`, which keeps letter shapes
 * crisp at small sizes (a WebGL texture atlas would blur them and cost ~600 kB).
 */

export type OrbitalLayout = 'bands' | 'scatter'

/** Motion states driven by real agent events — never by timers alone. */
export type OrbitalAgentState =
  | 'IDLE'
  | 'THINKING'
  | 'REASONING'
  | 'TOOL_CALL'
  | 'TOOL_RESULT'
  | 'STREAMING'
  | 'COMPLETED'
  | 'ERROR'

export interface OrbitalPulseOptions {
  /** 0.05 – 2. Scales the angular twist and the swell of the rings. */
  strength?: number
  /** Full lifetime of the wave in ms (travel + decay). */
  duration?: number
  /** Impact longitude in radians (−π … +π, 0 = facing the viewer). */
  longitude?: number
}

export interface OrbitalPulse extends Required<OrbitalPulseOptions> {
  id: number
  /** −1 bottom pole … 0 equator … +1 top pole. */
  latitude: number
  /** Radians, 0 = facing the viewer. */
  longitude: number
  born: number
}

export interface OrbitalColors {
  front: string
  back: string
  highlight: string
}

export interface OrbitalConfig {
  text: string
  layout: OrbitalLayout
  colors: OrbitalColors
  /** How visible the far hemisphere is (0 – 1). */
  backOpacity: number
  /** Tint along the silhouette (0 – 0.8). */
  rim: number
  /** Local letter-colour change near the pointer (0 – 1). */
  highlight: number
  bands: number
  glyphScale: number
  spacing: number
  /** Lean of the axis in degrees. */
  tilt: number
  /** Globe rotation speed (rad/s). Negative reverses. */
  spin: number
  /** Text travel speed along the rings (rad/s). */
  flow: number
  alternate: boolean
  /** Diameter relative to the shorter frame side. */
  size: number
  /** 0 = orthographic, 1 = strong depth. */
  perspective: number
  interactive: boolean
  brush: number
  clickPulse: boolean
  pulseStrength: number
  paused: boolean
  /** Internal render resolution scale. */
  quality: number
  fontFamily: string
  fontWeight: number
  fontSize: number | null
  letterSpacing: number
  /** Render the phrase in capitals — the reference globe is set in caps. */
  uppercase: boolean
  /** Phrase copies per ring; 0 = as many as fit (default 0). */
  ringCopies: number
  /**
   * One phrase per ring (ring i uses entry i). Empty = every ring uses `text`.
   * This is what lets the chat globe show a different task title on every band.
   */
  ringText: string[]
  lineHeight: number
  /** Global multiplier applied to every pulse (agent intensity). */
  intensity: number
  prefersReducedMotion: boolean
}

/** Imperative API — the same surface the React component exposes through its ref. */
export interface MOrbitalCoreHandle {
  /** Fire a twisting wave from `latitude` (−1 bottom … +1 top, default 0 = equator). */
  pulse(latitude?: number, opts?: OrbitalPulseOptions): void
  setState(state: OrbitalAgentState): void
  setText(text: string): void
  setIntensity(value: number): void
  setLayout(layout: OrbitalLayout): void
  pause(): void
  resume(): void
  /** PNG data URL of the current frame (null before first paint). */
  snapshot(): string | null
  getState(): OrbitalAgentState
  /** Live counter used by tests/diagnostics: pulses created since mount. */
  pulseCount(): number
  /** QA hook: the pulse field on a lat/lon grid (see engine.pulseProfile). */
  pulseProfile(steps?: number): { lat: number; lon: number; twist: number; energy: number; x: number; y: number; front: boolean }[]
  /** QA: unit/hemisphere/orientation state of the first glyphs of one ring. */
  glyphTrace(ringIndex: number, n?: number): Array<{ i: number; ch: string; front: boolean; flipped: boolean; yaw: number; pitch: number }>
  /** QA hook: where the newest pulse started (globe coordinates). */
  lastPulse(): { latitude: number; longitude: number; at: number } | null
  /** Layout probe: renderer box vs element box (diagnostics). */
  layoutProbe(): { width: number; height: number; backing: [number, number]; rect: [number, number]; radius: number } | null
  /** Debug geometry probe (tests / visual lab): first glyphs with projected positions. */
  debugSamples(n?: number): Array<{ char: string; sx: number; sy: number; size: number; radius: number; yUnit: number }>
  /** Internal render stats (glyphs, rings, quality, fps, pulses, state). */
  stats(): { glyphs: number; rings: number; quality: number; fps: number; pulses: number; state: string; running?: boolean; reduced?: boolean; frames?: number } | null
}
