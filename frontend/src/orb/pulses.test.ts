import { describe, expect, it } from 'vitest'
import { MAX_TWIST, PulseField, SWELL_GAIN, TRAVEL_FRACTION } from './pulses'

const T0 = 1000

describe('PulseField travel', () => {
  it('reaches the impact latitude first and the far pole last', () => {
    const f = new PulseField()
    f.add(0, T0, { strength: 1, duration: 2000 })
    const early = T0 + 2000 * TRAVEL_FRACTION * 0.15
    const middle = f.sample(0, early)
    const pole = f.sample(1, early)
    expect(Math.abs(middle.twist)).toBeGreaterThan(0)
    expect(Math.abs(pole.twist)).toBeLessThan(Math.abs(middle.twist))
    const late = T0 + 2000 * TRAVEL_FRACTION * 0.95
    expect(Math.abs(f.sample(1, late).twist)).toBeGreaterThan(0)
  })

  it('twists the two hemispheres in opposite directions', () => {
    const f = new PulseField()
    f.add(0, T0, { strength: 1, duration: 1600 })
    const t = T0 + 500
    const north = f.sample(0.7, t).twist
    const south = f.sample(-0.7, t).twist
    expect(Math.sign(north)).toBe(-Math.sign(south))
    expect(north).not.toBe(0)
  })

  it('decays to rest after its lifetime', () => {
    const f = new PulseField()
    f.add(0, T0, { strength: 1, duration: 1000 })
    expect(f.sample(0.2, T0 + 400).twist).not.toBe(0)
    expect(f.sample(0.2, T0 + 1001).twist).toBe(0)
    expect(f.sample(0.2, T0 + 1001).swell).toBe(0)
  })

  it('reports energy while the wave passes and lights up rings', () => {
    const f = new PulseField()
    f.add(0, T0, { strength: 0.8, duration: 1800 })
    expect(f.sample(0, T0 + 900).energy).toBeGreaterThan(0)
    expect(f.sample(0, T0 + 900).active).toBe(1)
  })
})

describe('PulseField composition', () => {
  it('stacks several pulses without exceeding the bound', () => {
    const f = new PulseField()
    for (let i = 0; i < 6; i++) f.add(0, T0 + i * 40, { strength: 1.5, duration: 2500 })
    const t = T0 + 1200
    for (const lat of [-1, -0.5, 0, 0.5, 1]) {
      const s = f.sample(lat, t)
      expect(Math.abs(s.twist)).toBeLessThanOrEqual(MAX_TWIST + 1e-9)
      expect(s.swell).toBeLessThanOrEqual(SWELL_GAIN * 6 + 1e-9)
    }
  })

  it('keeps working with pulses fired at different latitudes', () => {
    const f = new PulseField()
    f.add(1, T0, { strength: 0.6, duration: 2000 })
    f.add(-1, T0 + 120, { strength: 0.6, duration: 2000 })
    const t = T0 + 900
    expect(f.sample(0.5, t, 1).energy).toBeGreaterThan(0)
    expect(f.sample(-0.5, t, 1).energy).toBeGreaterThan(0)
    expect(f.count).toBe(2)
  })

  it('scales with agent intensity', () => {
    const f = new PulseField()
    f.add(0, T0, { strength: 1, duration: 1600 })
    const low = Math.abs(f.sample(0.2, T0 + 500, 0.4).twist)
    const high = Math.abs(f.sample(0.2, T0 + 500, 2).twist)
    expect(high).toBeGreaterThan(low)
  })

  it('prunes finished pulses and counts what it created', () => {
    const f = new PulseField()
    f.add(0.3, T0, { duration: 500 })
    f.tick(T0 + 600)
    expect(f.count).toBe(0)
    expect(f.createdCount).toBe(1)
  })

  it('clamps latitude into range', () => {
    const f = new PulseField()
    const p = f.add(9, T0)
    expect(p.latitude).toBe(1)
  })

  it('bounds memory when a caller floods it', () => {
    const f = new PulseField()
    for (let i = 0; i < 200; i++) f.add(0, T0 + i, { duration: 3000 })
    expect(f.count).toBeLessThanOrEqual(24)
  })
})
