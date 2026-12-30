import { describe, expect, it } from 'vitest'
import { MAX_TWIST, PulseField, SWELL_GAIN, TRAVEL_FRACTION, angularDistance } from './pulses'

const T0 = 1000
/** Where the wave front is after `t` ms of a `duration` ms pulse, in latitude radians. */
const frontAt = (t: number, duration: number) =>
  Math.PI * Math.min(1, t / (duration * TRAVEL_FRACTION))

describe('angularDistance', () => {
  it('is 0 at the same point and π at the antipode', () => {
    expect(angularDistance(0, 0, 0, 0)).toBeCloseTo(0, 6)
    expect(angularDistance(0, 0, 0, Math.PI)).toBeCloseTo(Math.PI, 6)
    expect(angularDistance(Math.PI / 2, 0, -Math.PI / 2, 0)).toBeCloseTo(Math.PI, 6)
  })
})

describe('PulseField vertical wavefront', () => {
  it('starts at the impact row and expands over the rows', () => {
    const f = new PulseField()
    f.add(0, T0, { strength: 1, duration: 2000 })
    // just after the impact: the origin row is lifted, the far rows are not
    const early = 60
    expect(f.sample(0, 0, T0 + early).swell).toBeGreaterThan(0.005)
    expect(f.sample(1, 0, T0 + early).swell).toBeLessThan(0.005)
    // later the crest has swept up to the pole (origin equator → pole is π/2, reached
    // when the front has covered half the meridian)
    const late = 2000 * TRAVEL_FRACTION * 0.5
    const pole = f.sample(1, 0, T0 + late).swell
    expect(pole).toBeGreaterThan(0.01)
    expect(pole).toBeGreaterThan(f.sample(0, 0, T0 + late).swell)
  })

  it('a tap on the top row travels down row by row', () => {
    const f = new PulseField()
    const duration = 2200
    f.add(1, T0, { strength: 1, duration })
    const travel = duration * TRAVEL_FRACTION
    // halfway: the crest is on the equator — the bottom row is still quiet
    const equatorMid = f.sample(0, 0, T0 + travel * 0.5).swell
    const bottomMid = f.sample(-1, 0, T0 + travel * 0.5).swell
    expect(equatorMid).toBeGreaterThan(0.02)
    expect(bottomMid).toBeLessThan(equatorMid * 0.3)
    // later the same crest has arrived at the bottom row
    const bottomLate = f.sample(-1, 0, T0 + travel * 0.95).swell
    expect(bottomLate).toBeGreaterThan(bottomMid * 5)
    expect(bottomLate).toBeGreaterThan(0.004)
  })

  it('lifts rows one by one: the neighbouring row stays quiet under the crest', () => {
    const f = new PulseField()
    const duration = 2800
    f.add(0, T0, { strength: 1, duration })
    const travel = duration * TRAVEL_FRACTION
    const t = T0 + travel * 0.5
    // the crest is at the pole; one row step away it has already fallen off
    const pole = f.sample(1, 0, t).swell
    const oneRowAway = f.sample(1 - (Math.PI / 12) / (Math.PI / 2), 0, t).swell
    const originRow = f.sample(0, 0, t).swell
    expect(pole).toBeGreaterThan(0.02)
    expect(oneRowAway).toBeLessThan(pole * 0.5)
    expect(originRow).toBeLessThan(oneRowAway)
  })

  it('a tap on a middle row reaches up and down at the same time', () => {
    const f = new PulseField()
    f.add(0, T0, { strength: 1, duration: 2000 })
    const t = T0 + 2000 * TRAVEL_FRACTION * 0.5
    const above = f.sample(0.5, 0, t).swell
    const below = f.sample(-0.5, 0, t).swell
    expect(above).toBeGreaterThan(0)
    expect(Math.abs(above - below)).toBeLessThan(1e-9)
  })

  it('the wave is a row band: every longitude of a row reacts together', () => {
    const f = new PulseField()
    const duration = 2000
    f.add(0.25, 0, { strength: 1, duration })
    const travel = duration * TRAVEL_FRACTION
    // the moment the crest is exactly on the 0.25 row
    const t = travel * ((0.25 * Math.PI / 2) / Math.PI)
    const a = f.sample(0.25, 0, t)
    const b = f.sample(0.25, Math.PI / 2, t)
    const c = f.sample(0.25, Math.PI, t)
    expect(a.energy).toBeGreaterThan(0.5)
    expect(a.swell).toBe(b.swell)
    expect(a.swell).toBe(c.swell)
    expect(a.energy).toBe(b.energy)
  })

  it('the front follows latitude distance, not longitude', () => {
    const f = new PulseField()
    const duration = 2000
    f.add(0, T0, { strength: 1, duration })
    const tMid = duration * TRAVEL_FRACTION * 0.5
    // the crest is exactly at the pole (d = π/2): the pole lifts hard, the origin row
    // only catches the trailing halo
    const atPole = f.sample(1, 0, T0 + tMid).swell
    const atOrigin = f.sample(0, 0, T0 + tMid).swell
    expect(atPole).toBeGreaterThan(0.02)
    expect(atPole).toBeGreaterThan(atOrigin)
  })

  it('shears the two halves of the sphere in opposite directions', () => {
    const f = new PulseField()
    f.add(0, T0, { strength: 1, duration: 1600 })
    const t = T0 + 120
    const north = f.sample(0.35, 0, t).twist
    const south = f.sample(-0.35, 0, t).twist
    expect(Math.sign(north)).toBe(-Math.sign(south))
    expect(north).not.toBe(0)
  })

  it('the crest both lifts and lights the row it passes', () => {
    const f = new PulseField()
    f.add(0, T0, { strength: 1, duration: 2000 })
    const elapsed = 2000 * TRAVEL_FRACTION * 0.5
    const s = f.sample(Math.sin(frontAt(elapsed, 2000)), 0, T0 + elapsed)
    expect(s.swell).toBeGreaterThan(0.01)
    expect(s.energy).toBeGreaterThan(0.3)
  })

  it('decays to rest after its lifetime', () => {
    const f = new PulseField()
    f.add(0, T0, { strength: 1, duration: 1000 })
    // alive while the crest is travelling (sample near the front), silent after
    expect(f.sample(1, 0.05, T0 + 300).twist).not.toBe(0)
    expect(f.sample(1, 0.05, T0 + 1001).twist).toBe(0)
    expect(f.sample(1, 0.05, T0 + 1001).swell).toBe(0)
    expect(f.sample(1, 0.05, T0 + 1001).energy).toBe(0)
  })

  it('reports energy and how many pulses contribute', () => {
    const f = new PulseField()
    f.add(0, T0, { strength: 0.8, duration: 1800 })
    const s = f.sample(0, 0, T0 + 200)
    expect(s.energy).toBeGreaterThan(0)
    expect(s.active).toBe(1)
  })
})

describe('PulseField composition', () => {
  it('stacks several pulses without exceeding the bound', () => {
    const f = new PulseField()
    for (let i = 0; i < 6; i++) f.add(0, T0 + i * 40, { strength: 1.5, duration: 2500 })
    const t = T0 + 1200
    for (const lat of [-1, -0.5, 0, 0.5, 1]) {
      const s = f.sample(lat, 0, t)
      expect(Math.abs(s.twist)).toBeLessThanOrEqual(MAX_TWIST + 1e-9)
      expect(s.swell).toBeLessThanOrEqual(SWELL_GAIN * 3 + 1e-9)
    }
  })

  it('keeps working with pulses fired at different latitudes', () => {
    const f = new PulseField()
    f.add(1, T0, { strength: 0.6, duration: 2000 })
    f.add(-1, T0 + 120, { strength: 0.6, duration: 2000 })
    const t = T0 + 900
    expect(f.sample(0.5, 0, t, 1).energy).toBeGreaterThan(0)
    expect(f.sample(-0.5, 0, t, 1).energy).toBeGreaterThan(0)
    expect(f.count).toBe(2)
  })

  it('scales with agent intensity', () => {
    const f = new PulseField()
    f.add(0, T0, { strength: 1, duration: 1600 })
    const low = f.sample(0.2, 0, T0 + 120, 0.4).swell
    const high = f.sample(0.2, 0, T0 + 120, 2).swell
    expect(high).toBeGreaterThan(low)
  })

  it('prunes finished pulses and counts what it created', () => {
    const f = new PulseField()
    f.add(0.3, T0, { duration: 500 })
    f.tick(T0 + 600)
    expect(f.count).toBe(0)
    expect(f.createdCount).toBe(1)
  })

  it('clamps latitude and longitude into range', () => {
    const f = new PulseField()
    const p = f.add(9, T0, { longitude: 12 })
    expect(p.latitude).toBe(1)
    expect(p.longitude).toBe(Math.PI)
  })

  it('bounds memory when a caller floods it', () => {
    const f = new PulseField()
    for (let i = 0; i < 200; i++) f.add(0, T0 + i, { duration: 3000 })
    expect(f.count).toBeLessThanOrEqual(24)
  })
})
