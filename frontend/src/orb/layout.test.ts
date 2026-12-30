import { describe, expect, it } from 'vitest'
import { buildBands, buildField, buildScatter, fontSizeFor, glyphAdvance, tokenizeStream } from './layout'
import { DEFAULT_CONFIG } from './engine'
import type { OrbitalConfig } from './types'

const cfg = (over: Partial<OrbitalConfig> = {}): OrbitalConfig => ({ ...DEFAULT_CONFIG, ...over })

describe('bands layout', () => {
  it('creates one ring per band, spread over both hemispheres', () => {
    const field = buildBands(cfg({ bands: 18 }))
    expect(field.rings).toHaveLength(18)
    expect(field.rings[0].latitude).toBeLessThan(0)
    expect(field.rings[17].latitude).toBeGreaterThan(0)
    expect(field.rings.every(r => r.latitude01 >= -1 && r.latitude01 <= 1)).toBe(true)
  })

  it('alternates the travel direction of neighbouring rings', () => {
    const field = buildBands(cfg({ bands: 6, alternate: true }))
    const dirs = field.rings.map(r => r.dir)
    expect(dirs).toEqual([1, -1, 1, -1, 1, -1])
  })

  it('keeps every ring moving the same way when alternate is off', () => {
    const field = buildBands(cfg({ bands: 6, alternate: false }))
    expect(new Set(field.rings.map(r => r.dir))).toEqual(new Set([1]))
  })

  it('wraps the phrase around each ring and matches the declared counts', () => {
    const field = buildBands(cfg({ bands: 10 }))
    const total = field.rings.reduce((n, r) => n + r.count, 0)
    expect(field.glyphs).toHaveLength(total)
    expect(field.glyphs.map(g => g.char).join('')).toContain('IDEAS')
  })

  it('puts more glyphs on the equator ring than near the poles', () => {
    const field = buildBands(cfg({ bands: 18 }))
    const middle = field.rings[9].count
    expect(middle).toBeGreaterThan(field.rings[0].count)
  })

  it('scales the glyph count with spacing', () => {
    const tight = buildBands(cfg({ bands: 12, spacing: 0.6 }))
    const loose = buildBands(cfg({ bands: 12, spacing: 1.8 }))
    expect(tight.glyphs.length).toBeGreaterThan(loose.glyphs.length)
  })

  it('falls back to a single space for an empty phrase', () => {
    const field = buildBands(cfg({ text: '', bands: 4 }))
    expect(field.glyphs.every(g => g.char === ' ')).toBe(true)
  })
})

describe('scatter layout', () => {
  it('spreads glyphs over the unit sphere', () => {
    const field = buildScatter(cfg({ bands: 16 }))
    expect(field.layout).toBe('scatter')
    expect(field.rings).toHaveLength(0)
    expect(field.glyphs.length).toBeGreaterThan(200)
    for (const g of field.glyphs) {
      const r = Math.hypot(Math.cos(g.latitude) * Math.sin(g.theta), Math.sin(g.latitude), Math.cos(g.latitude) * Math.cos(g.theta))
      expect(r).toBeCloseTo(1, 6)
      expect(Math.abs(g.latitude01)).toBeLessThanOrEqual(1)
    }
  })

  it('grows with the density (bands) parameter', () => {
    const sparse = buildScatter(cfg({ bands: 8 }))
    const dense = buildScatter(cfg({ bands: 20 }))
    expect(dense.glyphs.length).toBeGreaterThan(sparse.glyphs.length)
  })
})

describe('typography', () => {
  it('makes letters smaller when lineHeight grows', () => {
    expect(fontSizeFor(cfg({ lineHeight: 2 }))).toBeLessThan(fontSizeFor(cfg({ lineHeight: 1 })))
  })

  it('makes letters smaller when the band count grows', () => {
    expect(fontSizeFor(cfg({ bands: 30 }))).toBeLessThan(fontSizeFor(cfg({ bands: 10 })))
  })

  it('honours an explicit fontSize', () => {
    expect(fontSizeFor(cfg({ fontSize: 6 }))).toBeCloseTo(0.06)
  })

  it('adds letter spacing to the advance', () => {
    expect(glyphAdvance(0.1, 0.5)).toBeGreaterThan(glyphAdvance(0.1, 0))
  })
})

describe('latitude-even spacing', () => {
  it('spaces neighbouring rings one identical latitude step apart', () => {
    const field = buildBands(cfg({ bands: 12 }))
    const lats = field.rings.map(r => r.latitude)
    for (let i = 1; i < lats.length; i++) {
      expect(lats[i] - lats[i - 1]).toBeCloseTo(Math.PI / 12, 6)
    }
  })

  it('keeps the first and last rows half a step from the poles', () => {
    const field = buildBands(cfg({ bands: 12 }))
    expect(field.rings[0].latitude).toBeCloseTo(-Math.PI / 2 + Math.PI / 24, 6)
    expect(field.rings[11].latitude).toBeCloseTo(Math.PI / 2 - Math.PI / 24, 6)
  })

  it('maps latitude01 to the normalized latitude angle (pulse/click space)', () => {
    const field = buildBands(cfg({ bands: 12 }))
    for (const r of field.rings) {
      expect(r.latitude01).toBeCloseTo(r.latitude / (Math.PI / 2), 6)
    }
  })
})

describe('buildField', () => {
  it('switches mode with the layout', () => {
    expect(buildField(cfg({ layout: 'bands' })).layout).toBe('bands')
    expect(buildField(cfg({ layout: 'scatter' })).layout).toBe('scatter')
  })
})

describe('continuous ring fill with real glyph metrics', () => {
  const em = (ch: string) => (ch === 'I' ? 0.32 : ch === 'M' ? 0.92 : 0.62)

  it('fills each ring edge to edge with no copy-boundary gap', () => {
    const config = cfg({ text: 'IDEAS IN ORBIT ·', bands: 10, glyphScale: 1, uppercase: true, letterSpacing: 0.03 })
    const field = buildBands(config, em)
    for (const ring of field.rings) {
      const chars = field.glyphs.filter(g => g.ring === ring.index)
      expect(chars.length).toBe(ring.count)
      // Latitude-even spacing gives polar rings a tiny circumference: only assert the
      // dense-fill expectation on rings wide enough to carry a phrase.
      if (ring.radius > 0.5) expect(chars.length).toBeGreaterThan(15)
      else expect(chars.length).toBeGreaterThanOrEqual(1)
      // consecutive centre-to-centre arc steps equal the sum of adjacent half-advances
      const size = chars[0].fontSize
      let used = 0
      for (const g of chars) used += size * (em(g.char) + config.letterSpacing) * config.spacing
      const circumference = 2 * Math.PI * ring.radius
      expect(used).toBeLessThanOrEqual(circumference + 1e-6)
      expect(circumference - used).toBeLessThan(size * 1.5)
    }
    // phrase runs cyclically around the ring, cut by the wrap
    const equator = field.glyphs.filter(g => g.ring === Math.floor(config.bands / 2)).map(g => g.char).join('')
    expect(equator).toContain('IDEAS IN ORBIT')
  })

  it('uppercases the glyph stream when requested', () => {
    const field = buildBands(cfg({ text: 'ideas in orbit', bands: 4, uppercase: true }), em)
    expect(field.glyphs.every(g => g.char === g.char.toUpperCase())).toBe(true)
  })

  it('caps the glyph count so a huge band count stays affordable', () => {
    const field = buildBands(cfg({ bands: 60, glyphScale: 0.2 }), em)
    expect(field.glyphs.length).toBeLessThanOrEqual(2200)
  })
})

describe('RTL / Persian glyph units', () => {
  const em = (ch: string) => (ch === 'I' ? 0.32 : 0.62)

  it('keeps Persian words whole and reverses RTL word order for visual reading', () => {
    const units = tokenizeStream('آخرین اخبار هوش مصنوعی')
    const words = units.filter(u => u.rtl).map(u => u.text)
    expect(words).toContain('اخبار')
    expect(words).toContain('مصنوعی')
    // visual left-to-right order is the reverse of RTL reading order
    expect(words[0]).toBe('مصنوعی')
    expect(words[words.length - 1]).toBe('آخرین')
  })

  it('does not break a Persian word into separate letters', () => {
    const field = buildBands(cfg({ text: 'اخبار · ', bands: 6, uppercase: true }), em)
    expect(field.glyphs.some(g => g.char === 'اخبار' && g.rtl)).toBe(true)
    expect(field.glyphs.some(g => g.char === 'ا')).toBe(false)
  })

  it('provides forward-reading units for the far hemisphere', () => {
    const field = buildBands(cfg({ text: 'IDEAS IN ORBIT', bands: 4 }), em)
    expect(field.rings[0].revUnits.filter(c => c !== ' ').join('')).toBe('TIBRONISAEDI')
    expect(field.rings[0].revUnits.join('')).not.toBe('IDEAS IN ORBIT ')
  })
})
