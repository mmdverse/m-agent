import { describe, expect, it } from 'vitest'
import { buildBands, buildField, buildScatter, fontSizeFor, glyphAdvance } from './layout'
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

describe('buildField', () => {
  it('switches mode with the layout', () => {
    expect(buildField(cfg({ layout: 'bands' })).layout).toBe('bands')
    expect(buildField(cfg({ layout: 'scatter' })).layout).toBe('scatter')
  })
})
