/**
 * Glyph layout for the two modes.
 *
 * `bands` — one ring of text per latitude; each ring is filled by repeating the phrase and
 * rotates on its own (neighbouring rings move the opposite way when `alternate`).
 * `scatter` — the phrase is scattered as single glyphs over a Fibonacci sphere.
 *
 * Pure functions only: no canvas, no DOM. The renderer consumes the result every frame.
 */
import type { OrbitalConfig } from './types'
import { clamp } from './math3d'

export interface RingDef {
  index: number
  /** Latitude in radians (−π/2 … π/2). */
  latitude: number
  /** Normalised latitude −1 … 1 (used by the pulse field). */
  latitude01: number
  /** Ring radius in globe units (0…1). */
  radius: number
  /** Ring height in globe units (−1…1). */
  y: number
  /** Glyphs on this ring. */
  count: number
  /** Direction of text travel (+1 / −1 when alternating). */
  dir: 1 | -1
}

export interface GlyphDef {
  /** Character to draw. */
  char: string
  /** Ring index, or −1 in scatter mode. */
  ring: number
  /** Longitude in radians. */
  theta: number
  /** Latitude in radians. */
  latitude: number
  /** Normalised latitude −1 … 1. */
  latitude01: number
  /** Baseline font size in globe units (multiplied by the frame radius). */
  fontSize: number
}

export interface GlyphField {
  layout: 'bands' | 'scatter'
  rings: RingDef[]
  glyphs: GlyphDef[]
}

const MAX_GLYPHS = 1100

export function glyphStream(text: string, uppercase = false): string {
  let base = (text || '').trim()
  if (!base) return ' '
  if (uppercase) base = base.toUpperCase()
  // a separator keeps the phrase readable while it wraps around the ring
  return base.endsWith(' ') ? base : base + ' '
}

/**
 * Type size in globe units. `lineHeight` is latitude spacing relative to letter height,
 * so larger `lineHeight` means smaller letters — same contract as the reference.
 */
export function fontSizeFor(cfg: OrbitalConfig): number {
  if (cfg.fontSize && cfg.fontSize > 0) return cfg.fontSize / 100 // treated as % of radius
  const bandHeight = 2 / Math.max(1, cfg.bands)
  return clamp((bandHeight * cfg.glyphScale) / Math.max(0.2, cfg.lineHeight), 0.012, 0.16)
}

/** Average advance of one glyph in globe units (Latin-ish approximation). */
export function glyphAdvance(fontSize: number, letterSpacing: number, uppercase = false): number {
  // Capitals are wider than the lowercase average, so a cap set needs its own advance —
  // reusing the lowercase factor made wide letters (M, A, D) run into their neighbour.
  return fontSize * ((uppercase ? 0.87 : 0.74) + letterSpacing)
}

export type Measurer = (ch: string) => number

export function buildField(cfg: OrbitalConfig, pixelRadius = 0, measure?: Measurer): GlyphField {
  if (pixelRadius > 0) {
    // adaptive density: at 30 px a 18-band globe is unreadable mush, so cap the band
    // count by the vertical room each ring needs (~4 px of letter height).
    // ~11 px of vertical room per ring is the point where a letter stops being mush
    const maxBands = clamp(Math.floor((pixelRadius * 2) / 11), 4, 64)
    if (cfg.bands > maxBands) {
      const scaled: OrbitalConfig = { ...cfg, bands: maxBands }
      return cfg.layout === 'scatter' ? buildScatter(scaled) : buildBands(scaled, measure)
    }
  }
  return cfg.layout === 'scatter' ? buildScatter(cfg) : buildBands(cfg, measure)
}

export function buildBands(cfg: OrbitalConfig, measure?: Measurer): GlyphField {
  const perRing = (cfg.ringText || []).map(t => glyphStream(t)).filter(Boolean)
  const bands = clamp(Math.round(cfg.bands), 2, 64)
  const fontSize = fontSizeFor(cfg)
  const advance = glyphAdvance(fontSize, cfg.letterSpacing, cfg.uppercase) * Math.max(0.2, cfg.spacing)
  const rings: RingDef[] = []
  const glyphs: GlyphDef[] = []
  // every band must exist; the global glyph budget is shared between the rings instead
  let cursor = 0

  for (let i = 0; i < bands; i++) {
    // Bands are spaced evenly in *screen* height (equal steps of sin φ), not in latitude.
    // Spacing by latitude would squeeze the polar rows into a few pixels and blow the middle
    // apart; this way every row gets the same slice of the sphere, like the reference.
    // Rows stop short of the poles: the top/bottom ring of a real sphere sits where the
    // circle is still wide enough to read (the reference globe does the same), so the
    // polar caps stay open instead of collapsing into a knot of letters.
    const span = 0.92
    const latitude = Math.asin(clamp(span * (-1 + (2 * (i + 0.5)) / bands), -1, 1))
    const radius = Math.cos(latitude)
    const y = Math.sin(latitude)
    const circumference = 2 * Math.PI * radius
    // Whole phrases only: a ring shows N *complete* copies of the phrase, spaced evenly,
    // instead of a run of characters chopped mid-word. That is what makes the globe legible
    // when it is only 92 px across — you read "mamad , just.a.dev", not "v e d . a".
    // Each band can carry its own phrase (one task title per row), which is how the chat
    // globe tells the story of a turn instead of repeating one sentence 14 times.
    const stream = perRing.length
      ? glyphStream(perRing[i % perRing.length], cfg.uppercase)
      : glyphStream(cfg.text, cfg.uppercase)
    const phrase = stream.length
    // The ring is filled *continuously*: the phrase runs on around the circle and is cut by
    // the wrap, exactly like the reference. Fitting only whole copies punched a visible gap
    // into every ring at the copy boundary, which is what made the globe look like a handful
    // of floating words instead of one line of type wrapped around a sphere.
    // Foreshortening: near the caps the rings are seen edge-on, so the letters shrink a
    // little — enough to read as a sphere, not so much that the caps turn into dust.
    const capFalloff = 0.86 + 0.14 * Math.pow(Math.max(0, radius), 0.5)
    const glyphSize = fontSize * capFalloff

    // Layout by *real* advance widths when the renderer hands us a measurer. The old
    // guess ("one em ≈ 0.74 of a font size") is wrong by up to 40% for capitals, which is
    // why wide letters ran into their neighbours and the rows read "MAMAMAMAD". Now every
    // glyph is placed where the previous one *actually* ends, so a row is tight by
    // construction and the tracking is the only thing that changes between rows.
    const advanceFor = (ch: string): number => {
      const tracking = 1 + cfg.letterSpacing
      const em = measure ? measure(ch) : 0.87
      return glyphSize * em * tracking * Math.max(0.2, cfg.spacing)
    }

    const glyphsHere: { char: string; theta: number }[] = []
    if (measure) {
      let arc = 0
      let k = 0
      const budget = Math.max(0, MAX_GLYPHS - glyphs.length)
      const limit = Math.min(budget, cfg.ringCopies > 0 ? clamp(Math.round(cfg.ringCopies) * phrase, 2, 400) : MAX_GLYPHS)
      // walk the phrase round the ring until the circumference is used up
      while (glyphsHere.length < limit) {
        const ch = stream[k % phrase]
        const w = Math.max(1e-4, advanceFor(ch))
        // stop before the last glyph would collide with the first one
        if (arc + w > circumference) break
        glyphsHere.push({ char: ch, theta: (arc + w / 2) / Math.max(1e-4, radius) })
        arc += w
        k++
      }
    } else {
      const fit = Math.max(2, Math.floor(circumference / Math.max(1e-4, advance)))
      const count = Math.min(Math.max(0, MAX_GLYPHS - glyphs.length), cfg.ringCopies > 0 ? clamp(Math.round(cfg.ringCopies) * phrase, 2, 400) : Math.min(MAX_GLYPHS, fit))
      const charStep = (Math.PI * 2) / count
      for (let k = 0; k < count; k++) glyphsHere.push({ char: stream[k % phrase], theta: k * charStep })
    }

    const count = glyphsHere.length
    const dir: 1 | -1 = cfg.alternate && i % 2 === 1 ? -1 : 1
    rings.push({ index: i, latitude, latitude01: (i + 0.5) / bands * 2 - 1, radius, y, count, dir })
    for (const g of glyphsHere) {
      glyphs.push({
        char: g.char,
        ring: i,
        theta: g.theta,
        latitude,
        latitude01: (i + 0.5) / bands * 2 - 1,
        fontSize: glyphSize,
      })
    }
    cursor += count
  }
  return { layout: 'bands', rings, glyphs }
}

export function buildScatter(cfg: OrbitalConfig): GlyphField {
  const stream = glyphStream(cfg.text)
  const density = clamp(Math.round(cfg.bands), 2, 64)
  const total = clamp(Math.round(density * density * 0.9), 24, MAX_GLYPHS)
  const fontSize = clamp(fontSizeFor(cfg) * 1.35, 0.012, 0.14)
  const golden = Math.PI * (3 - Math.sqrt(5))
  const glyphs: GlyphDef[] = []
  for (let i = 0; i < total; i++) {
    // Fibonacci sphere: even coverage without clustering at the poles
    const y = 1 - (i / Math.max(1, total - 1)) * 2
    const latitude = Math.asin(clamp(y, -1, 1))
    const theta = golden * i
    glyphs.push({
      char: stream[i % stream.length],
      ring: -1,
      theta,
      latitude,
      latitude01: y,
      fontSize,
    })
  }
  return { layout: 'scatter', rings: [], glyphs }
}

/** Glyph count per ring — exposed for tests and the diagnostics readout. */
export function ringGlyphCounts(field: GlyphField): number[] {
  return field.rings.map(r => r.count)
}
