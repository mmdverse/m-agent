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

export function glyphStream(text: string): string {
  const base = (text || '').trim()
  if (!base) return ' '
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
export function glyphAdvance(fontSize: number, letterSpacing: number): number {
  return fontSize * (0.74 + letterSpacing)
}

export function buildField(cfg: OrbitalConfig, pixelRadius = 0): GlyphField {
  if (pixelRadius > 0) {
    // adaptive density: at 30 px a 18-band globe is unreadable mush, so cap the band
    // count by the vertical room each ring needs (~4 px of letter height).
    // ~14 px of vertical room per ring is the point where a letter stops being mush
    const maxBands = clamp(Math.floor((pixelRadius * 2) / 14), 4, 64)
    if (cfg.bands > maxBands) {
      const scaled: OrbitalConfig = { ...cfg, bands: maxBands }
      return cfg.layout === 'scatter' ? buildScatter(scaled) : buildBands(scaled)
    }
  }
  return cfg.layout === 'scatter' ? buildScatter(cfg) : buildBands(cfg)
}

export function buildBands(cfg: OrbitalConfig): GlyphField {
  const stream = glyphStream(cfg.text)
  const bands = clamp(Math.round(cfg.bands), 2, 64)
  const fontSize = fontSizeFor(cfg)
  const advance = glyphAdvance(fontSize, cfg.letterSpacing) * Math.max(0.2, cfg.spacing)
  const rings: RingDef[] = []
  const glyphs: GlyphDef[] = []
  // every band must exist; the glyph budget is shared between the rings instead
  const perRingCap = Math.max(1, Math.floor(MAX_GLYPHS / bands))
  let cursor = 0

  for (let i = 0; i < bands; i++) {
    // evenly spaced latitudes, skipping the degenerate poles
    const latitude = -Math.PI / 2 + (Math.PI * (i + 0.5)) / bands
    const radius = Math.cos(latitude)
    const y = Math.sin(latitude)
    const circumference = 2 * Math.PI * radius
    const count = clamp(Math.round(circumference / Math.max(1e-4, advance)), 1, Math.min(220, perRingCap))
    const dir: 1 | -1 = cfg.alternate && i % 2 === 1 ? -1 : 1
    rings.push({ index: i, latitude, latitude01: (i + 0.5) / bands * 2 - 1, radius, y, count, dir })
    // Foreshortening: near the caps the rings are seen edge-on, so both the ring radius
    // and the letter height shrink — otherwise adjacent polar rings overlap into mush.
    const capFalloff = 0.58 + 0.42 * Math.pow(Math.max(0, radius), 0.55)
    for (let j = 0; j < count; j++) {
      const theta = (j / count) * Math.PI * 2
      glyphs.push({
        char: stream[cursor % stream.length],
        ring: i,
        theta,
        latitude,
        latitude01: (i + 0.5) / bands * 2 - 1,
        fontSize: fontSize * capFalloff,
      })
      cursor++
    }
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
