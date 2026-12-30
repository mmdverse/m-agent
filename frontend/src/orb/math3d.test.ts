import { describe, expect, it } from 'vitest'
import {
  approach,
  clamp,
  edgeFactor,
  latitudeFromKey,
  lerp,
  mix,
  parseColor,
  project,
  rgba,
  transform,
} from './math3d'

describe('math3d.transform', () => {
  it('is the identity without tilt or yaw', () => {
    const p = transform({ x: 0.3, y: -0.4, z: 0.5 }, 0, 0)
    expect(p.x).toBeCloseTo(0.3)
    expect(p.y).toBeCloseTo(-0.4)
    expect(p.z).toBeCloseTo(0.5)
  })

  it('leans the rows in the screen plane without ever pointing the pole at the viewer', () => {
    const referenceTilt = (57 * Math.PI) / 180
    const p = transform({ x: 0, y: 1, z: 0 }, 0, referenceTilt)
    // a bullseye happens when the pole swings into +z; here it stays mostly in the screen plane
    expect(Math.abs(p.z)).toBeLessThan(0.5)
    expect(Math.hypot(p.x, p.y)).toBeGreaterThan(0.85)
  })

  it('keeps the pole in the screen plane at every yaw', () => {
    const referenceTilt = (57 * Math.PI) / 180
    for (const yaw of [0, 0.8, 1.6, 2.4, 4.0]) {
      const p = transform({ x: 0, y: 1, z: 0 }, yaw, referenceTilt)
      expect(Math.abs(p.z)).toBeLessThan(0.5)
    }
  })

  it('spins around the Y axis with yaw', () => {
    const p = transform({ x: 1, y: 0, z: 0 }, Math.PI / 2, 0)
    expect(p.x).toBeCloseTo(0, 5)
    expect(p.z).toBeCloseTo(-1, 5)
  })

  it('keeps the radius (rotations are isometric)', () => {
    const p = transform({ x: 0.2, y: 0.5, z: -0.7 }, 0.9, 0.4)
    expect(Math.hypot(p.x, p.y, p.z)).toBeCloseTo(Math.hypot(0.2, 0.5, 0.7), 6)
  })
})

describe('math3d.project', () => {
  const opts = { radius: 1, perspective: 0.3, cx: 100, cy: 100 }

  it('puts the centre at the canvas centre', () => {
    const p = project({ x: 0, y: 0, z: 0 }, opts)
    expect(p.sx).toBeCloseTo(100)
    expect(p.sy).toBeCloseTo(100)
    expect(p.front).toBe(true)
  })

  it('flips y so that positive y is up on screen', () => {
    const p = project({ x: 0, y: 0.5, z: 0 }, opts)
    expect(p.sy).toBeLessThan(100)
  })

  it('scales nearer points up and farther points down', () => {
    const near = project({ x: 0, y: 0, z: 0.9 }, opts)
    const far = project({ x: 0, y: 0, z: -0.9 }, opts)
    expect(near.scale).toBeGreaterThan(1)
    expect(far.scale).toBeLessThan(1)
  })

  it('treats z < 0 as the far hemisphere', () => {
    expect(project({ x: 0, y: 0, z: -0.4 }, opts).front).toBe(false)
    expect(project({ x: 0, y: 0, z: 0.4 }, opts).front).toBe(true)
  })

  it('is orthographic when perspective is 0', () => {
    const a = project({ x: 0, y: 0.5, z: 0.9 }, { ...opts, perspective: 0 })
    const b = project({ x: 0, y: 0.5, z: -0.9 }, { ...opts, perspective: 0 })
    expect(a.scale).toBeCloseTo(b.scale)
    expect(a.sy).toBeCloseTo(b.sy)
  })
})

describe('math3d helpers', () => {
  it('clamps, lerps and approaches predictably', () => {
    expect(clamp(5, 0, 1)).toBe(1)
    expect(clamp(-5, 0, 1)).toBe(0)
    expect(lerp(0, 10, 0.25)).toBe(2.5)
    expect(approach(0, 1, 1 / 60, 0)).toBe(1)
    const mid = approach(0, 1, 0.1, 0.2)
    expect(mid).toBeGreaterThan(0)
    expect(mid).toBeLessThan(1)
  })

  it('measures the silhouette factor', () => {
    expect(edgeFactor(0, 0, 1)).toBe(0)
    expect(edgeFactor(1, 0, 1)).toBe(1)
    expect(edgeFactor(2, 0, 1)).toBe(1)
  })

  it('parses theme colours', () => {
    expect(parseColor('#fff')).toEqual({ r: 255, g: 255, b: 255 })
    expect(parseColor('#101216')).toEqual({ r: 16, g: 18, b: 22 })
    expect(parseColor('rgb(1, 2, 3)')).toEqual({ r: 1, g: 2, b: 3 })
    expect(parseColor('not-a-colour', { r: 9, g: 9, b: 9 })).toEqual({ r: 9, g: 9, b: 9 })
  })

  it('mixes and serialises colours', () => {
    expect(mix({ r: 0, g: 0, b: 0 }, { r: 100, g: 50, b: 0 }, 0.5)).toEqual({ r: 50, g: 25, b: 0 })
    expect(rgba({ r: 10, g: 20, b: 30 }, 0.5)).toBe('rgba(10,20,30,0.500)')
  })

  it('derives a stable latitude from a key', () => {
    const a = latitudeFromKey('tool:terminal_execute')
    expect(a).toBe(latitudeFromKey('tool:terminal_execute'))
    expect(a).toBeGreaterThanOrEqual(-1)
    expect(a).toBeLessThanOrEqual(1)
    expect(latitudeFromKey('a')).not.toBe(latitudeFromKey('b'))
  })
})
