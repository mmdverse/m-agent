import { describe, expect, it } from 'vitest'
import { MAX_TWIST, PulseField, SWELL_GAIN, TRAVEL_FRACTION, angularDistance } from './pulses'

const T0 = 1000
/** Where the wave front is after `t` ms of a `duration` ms pulse, in radians. */
const frontAt = (t: number, duration: number) =>
  Math.PI * Math.min(1, t / (duration * TRAVEL_FRACTION))

describe('angularDistance', () => {
  it('is 0 at the same point and π at the antipode', () => {
    expect(angularDistance(0, 0, 0, 0)).toBeCloseTo(0, 6)
    expect(angularDistance(0, 0, 0, Math.PI)).toBeCloseTo(Math.PI, 6)
    expect(angularDistance(Math.PI / 2, 0, -Math.PI / 2, 0)).toBeCloseTo(Math.PI, 6)
  })
})

describe('PulseField wavefront', () => {
  it('starts at the impact and expands outwards', () => {
    const f = new PulseField()
    f.add(0, T0, { strength: 1, duration: 2000 })
    // just after the impact: the middle moved, the back of the sphere has not
    const early = 60
    expect(Math.abs(f.sample(0, 0, T0 + early).twist)).toBeGreaterThan(0.01)
    expect(Math.abs(f.sample(0, Math.PI, T0 + early).twist)).toBeLessThan(0.01)
    // later the front has crossed the sphere
    const late = 2000 * TRAVEL_FRACTION * 0.95
    expect(Math.abs(f.sample(0, Math.PI, T0 + late).twist)).toBeGreaterThan(0.005)
  })

  it('a click at the bottom sends the wave upwards', () => {
    const f = new PulseField()
    f.add(-1, T0, { strength: 1, duration: 2200 })
    const mid = 2200 * TRAVEL_FRACTION * 0.5
    const bottom = Math.abs(f.sample(-1, 0, T0 + mid).twist)
    const equator = Math.abs(f.sample(0, 0, T0 + mid).twist)
    const top = Math.abs(f.sample(1, 0, T0 + mid).twist)
    expect(bottom).toBeGreaterThan(0)
    // the front has moved up: the equator reacts, the top has not been reached yet
    expect(equator).toBeGreaterThan(0)
    expect(top).toBeLessThan(equator)
  })

  it('a click in the middle reaches both sides at the same time', () => {
    const f = new PulseField()
    f.add(0, T0, { strength: 1, duration: 2000 })
    const t = T0 + 2000 * TRAVEL_FRACTION * 0.5
    const left = Math.abs(f.sample(0, -Math.PI / 2, t).twist)
    const right = Math.abs(f.sample(0, Math.PI / 2, t).twist)
    expect(left).toBeGreaterThan(0)
    expect(Math.abs(left - right)).toBeLessThan(1e-9)
  })

  it('the wave front follows the angular distance, not the latitude alone', () => {
    const f = new PulseField()
    const duration = 2000
    f.add(0, 0, { strength: 1, duration })
    const tMid = duration * TRAVEL_FRACTION * 0.5
    // the front is at `radius` radians along the equator: the point exactly there reacts
    // strongly, the antipode has not been reached yet
    const radius = frontAt(tMid, duration)
    const atFront = Math.abs(f.sample(0, radius, tMid).twist)
    const atBack = Math.abs(f.sample(0, Math.PI, tMid).twist)
    expect(atFront).toBeGreaterThan(0.01)
    expect(atFront).toBeGreaterThan(atBack)
  })

  it('twists the two hemispheres in opposite directions', () => {
    const f = new PulseField()
    f.add(0, T0, { strength: 1, duration: 1600 })
    const t = T0 + 120
    const north = f.sample(0.35, 0, t).twist
    const south = f.sample(-0.35, 0, t).twist
    expect(Math.sign(north)).toBe(-Math.sign(south))
    expect(north).not.toBe(0)
  })

  it('decays to rest after its lifetime', () => {
    const f = new PulseField()
    f.add(0, T0, { strength: 1, duration: 1000 })
    expect(f.sample(0.05, 0.05, T0 + 300).twist).not.toBe(0)
    expect(f.sample(0.05, 0.05, T0 + 1001).twist).toBe(0)
    expect(f.sample(0.05, 0.05, T0 + 1001).swell).toBe(0)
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
      expect(s.swell).toBeLessThanOrEqual(SWELL_GAIN * 6 + 1e-9)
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
    const low = Math.abs(f.sample(0.2, 0, T0 + 120, 0.4).twist)
    const high = Math.abs(f.sample(0.2, 0, T0 + 120, 2).twist)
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
