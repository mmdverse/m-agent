/**
 * Glyph layout for the two modes.
 *
 * `bands` — one ring of text per latitude; each ring is filled continuously by the *measured*
 * advance of every unit (a single Latin letter, or a whole shaped Persian word) and rotates on
 * its own. `scatter` — the phrase is scattered as single glyphs over a Fibonacci sphere.
 *
 * Pure functions only: no canvas, no DOM. The renderer supplies a `Measurer` so glyphs never
 * collide or leave holes regardless of the font or script.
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
  /** Units on this ring. */
  count: number
  /** Direction of text travel (+1 / −1 when alternating). */
  dir: 1 | -1
  /** Units in visual (left-to-right) order for the far hemisphere. */
  revUnits: string[]
  /** Units in the original stream order (used when a glyph is rotated 180° upright). */
  fwdUnits: string[]
}

export interface GlyphDef {
  /** One Latin character, or one whole RTL word (kept together so canvas shapes/joins it). */
  char: string
  /** True for a Persian/Arabic word unit. */
  rtl: boolean
  /** Index of this unit within the repeating phrase. */
  unitIndex: number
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

/** Em width of one unit, measured with the actual drawing font. */
export type Measurer = (unit: string, rtl?: boolean) => number

const MAX_GLYPHS = 2200
const RTL = /[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]/

export function isRtl(text: string): boolean {
  return RTL.test(text || '')
}

export function glyphStream(text: string, uppercase = false): string {
  let base = (text || '').trim()
  if (!base) return ' '
  if (uppercase) base = base.toUpperCase()
  return base.endsWith(' ') ? base : base + ' '
}

export interface GlyphUnit {
  text: string
  rtl: boolean
}

/**
 * Split a phrase into layout units.
 *
 * Latin is split into individual characters (the reference globe sets individual caps around
 * the ring). Persian/Arabic *words* stay whole: drawing one Arabic letter at a time loses
 * joining and reverses the word ("اخبار" → "ر ا ب خ ا"). Contiguous RTL word runs are also
 * reversed in logical order, because visual left-to-right on the near hemisphere is the
 * reverse of RTL reading order.
 */
export function tokenizeStream(text: string, uppercase = false): GlyphUnit[] {
  const stream = glyphStream(text, uppercase)
  const words = stream.split(/(\s+)/).filter(Boolean)
  const units: GlyphUnit[] = []
  for (const tok of words) {
    if (/^\s+$/.test(tok)) {
      units.push({ text: ' ', rtl: false })
    } else if (isRtl(tok)) {
      units.push({ text: tok, rtl: true })
    } else {
      for (const ch of Array.from(tok)) units.push({ text: ch, rtl: false })
    }
  }
  // Reverse each maximal run of RTL words (spaces keep their places between them).
  let i = 0
  while (i < units.length) {
    if (!units[i].rtl) { i++; continue }
    let j = i
    while (j < units.length && (units[j].rtl || (units[j].text === ' ' && units.slice(j + 1).some(u => u.rtl)))) j++
    // The run may end with a trailing space; keep that space outside the reversal.
    let end = j
    while (end > i && units[end - 1].text === ' ') end--
    const slice = units.slice(i, end).reverse()
    units.splice(i, end - i, ...slice)
    i = end + (j - end)
  }
  return units.length ? units : [{ text: ' ', rtl: false }]
}

/**
 * Type size in globe units. `lineHeight` is latitude spacing relative to letter height.
 * The 1.30 calibration maps the reference's "Auto Font Size" + `glyphScale 0.59` to a cap
 * height that fills each projected band at `tilt 57°`.
 */
export function fontSizeFor(cfg: OrbitalConfig): number {
  if (cfg.fontSize && cfg.fontSize > 0) return cfg.fontSize / 100 // treated as % of radius
  // Rows are spaced evenly in latitude, so one band is an arc of π/bands on the unit
  // sphere — the same physical height at the equator and at the poles.
  const bandHeight = Math.PI / Math.max(1, cfg.bands)
  return clamp((bandHeight * cfg.glyphScale * 1.35) / Math.max(0.2, cfg.lineHeight), 0.012, 0.36)
}

/** Average advance of one glyph in globe units (Latin-ish approximation, used without a measurer). */
export function glyphAdvance(fontSize: number, letterSpacing: number, uppercase = false): number {
  return fontSize * ((uppercase ? 0.66 : 0.56) + letterSpacing)
}

export function buildField(cfg: OrbitalConfig, pixelRadius = 0, measure?: Measurer): GlyphField {
  if (pixelRadius > 0) {
    // adaptive density: at a very small radius bands would turn into unreadable mush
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
  // Share the glyph budget evenly so the last (polar) rings are never starved.
  const perRingBudget = Math.max(8, Math.floor(MAX_GLYPHS / bands))

  for (let i = 0; i < bands; i++) {
    // Bands are spaced evenly in LATITUDE (equal arc steps along a meridian), so the gap
    // between neighbouring rows is identical from the equator to the poles, and the last
    // rows sit half a step from each pole — their letter height covers the caps.
    const latitude = -Math.PI / 2 + ((i + 0.5) * Math.PI) / bands
    const radius = Math.cos(latitude)
    const y = Math.sin(latitude)
    const circumference = 2 * Math.PI * radius
    const stream = perRing.length
      ? tokenizeStream(perRing[i % perRing.length], cfg.uppercase)
      : tokenizeStream(cfg.text, cfg.uppercase)
    const phrase = stream.length
    const glyphSize = fontSize

    const advanceFor = (u: GlyphUnit): number => {
      const tracking = u.rtl ? 0 : cfg.letterSpacing
      const em = measure ? measure(u.text, u.rtl) : (u.rtl ? u.text.length * 0.62 : 0.66)
      return Math.max(1e-4, glyphSize * (em + tracking) * Math.max(0.2, cfg.spacing))
    }

    const placed: { unit: GlyphUnit; unitIndex: number; theta: number }[] = []
    if (measure) {
      let arc = 0
      let k = 0
      const budget = Math.max(0, perRingBudget - placed.length)
      const limit = cfg.ringCopies > 0
        ? Math.min(budget, clamp(Math.round(cfg.ringCopies) * phrase, 2, 400))
        : budget
      // Walk the phrase round the ring until the circumference is used up. Every unit starts
      // where the previous one ended, so there is neither overlap nor a copy-boundary gap.
      while (placed.length < limit) {
        const u = stream[k % phrase]
        const w = advanceFor(u)
        if (arc + w > circumference || arc + w / 2 > circumference) break
        placed.push({ unit: u, unitIndex: k % phrase, theta: (arc + w / 2) / Math.max(1e-4, radius) })
        arc += w
        k++
      }
    } else {
      const fit = Math.max(2, Math.floor(circumference / Math.max(1e-4, advance)))
      const count = Math.min(perRingBudget,
        cfg.ringCopies > 0 ? clamp(Math.round(cfg.ringCopies) * phrase, 2, 400) : fit)
      for (let k = 0; k < count; k++) {
        placed.push({ unit: stream[k % phrase], unitIndex: k % phrase, theta: (k * Math.PI * 2) / count })
      }
    }

    const count = placed.length
    const dir: 1 | -1 = cfg.alternate && i % 2 === 1 ? -1 : 1
    rings.push({
      index: i,
      latitude,
      latitude01: (i + 0.5) / bands * 2 - 1,
      radius,
      y,
      count,
      dir,
      // Far side of the sphere is seen through the near one; substituting the reversed unit
      // sequence there keeps words reading forward instead of backwards. fwdUnits serves
      // the same trick when the upright rule has rotated a glyph 180° (direction flips).
      revUnits: stream.map(u => u.text).reverse(),
      fwdUnits: stream.map(u => u.text),
    })
    for (const p of placed) {
      glyphs.push({
        char: p.unit.text,
        rtl: p.unit.rtl,
        unitIndex: p.unitIndex,
        ring: i,
        theta: p.theta,
        latitude,
        latitude01: (i + 0.5) / bands * 2 - 1,
        fontSize: glyphSize,
      })
    }
  }
  return { layout: 'bands', rings, glyphs }
}

export function buildScatter(cfg: OrbitalConfig): GlyphField {
  const stream = tokenizeStream(cfg.text, cfg.uppercase)
  const total = clamp(Math.round(cfg.bands * 18), 36, 720)
  const fontSize = fontSizeFor(cfg)
  const glyphs: GlyphDef[] = []
  const golden = Math.PI * (3 - Math.sqrt(5))
  for (let i = 0; i < total; i++) {
    const y = 1 - (2 * (i + 0.5)) / total
    const r = Math.sqrt(Math.max(0, 1 - y * y))
    const theta = i * golden
    const u = stream[i % stream.length]
    glyphs.push({
      char: u.text,
      rtl: u.rtl,
      unitIndex: i % stream.length,
      ring: -1,
      theta,
      latitude: Math.asin(y),
      latitude01: y,
      fontSize: fontSize * 0.6,
    })
  }
  return { layout: 'scatter', rings: [], glyphs }
}
