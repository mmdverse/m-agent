/**
 * Pulse field — twisting waves that travel from an impact latitude towards both poles.
 *
 * A pulse is *not* an animation of the whole globe: each latitude ring reacts when the
 * wave front reaches it (`tArrive`), then the reaction decays. Independent pulses simply
 * add up, so several of them can run at once without breaking the natural rotation, and
 * the field is bounded (twist is clamped) so the globe never looks broken.
 *
 * Pure and unit-tested; the renderer samples it once per frame.
 */
import type { OrbitalPulse, OrbitalPulseOptions } from './types'
import { clamp } from './math3d'

/** Fraction of the lifetime the wave front needs to reach the far pole. */
export const TRAVEL_FRACTION = 0.45
/** Peak twist in radians for strength = 1. */
export const TWIST_GAIN = 0.42
/** Hard bound on the total twist, so stacked pulses stay graceful. */
export const MAX_TWIST = 0.55
/** How far a wave can push a glyph out of its ring (globe units). */
export const SWELL_GAIN = 0.055

export interface PulseSample {
  /** Angular offset applied to the ring's text (radians). */
  twist: number
  /** Radial swell added to the ring radius (globe units). */
  swell: number
  /** Extra brightness 0…1 (rings light up as the wave passes). */
  energy: number
  /** Number of pulses currently contributing. */
  active: number
}

export class PulseField {
  private pulses: OrbitalPulse[] = []
  private nextId = 1
  private created = 0

  get count(): number {
    return this.pulses.length
  }

  get createdCount(): number {
    return this.created
  }

  list(): readonly OrbitalPulse[] {
    return this.pulses
  }

  clear(): void {
    this.pulses = []
  }

  /** Fire a wave from `latitude` (−1 bottom … +1 top, default equator). */
  add(latitude = 0, now = 0, opts: OrbitalPulseOptions = {}): OrbitalPulse {
    const pulse: OrbitalPulse = {
      id: this.nextId++,
      latitude: clamp(latitude, -1, 1),
      strength: clamp(opts.strength ?? 0.55, 0.02, 3),
      duration: clamp(opts.duration ?? 1900, 300, 8000),
      born: now,
    }
    this.pulses.push(pulse)
    this.created++
    // keep memory bounded even if a caller fires hundreds of pulses
    if (this.pulses.length > 24) this.pulses.splice(0, this.pulses.length - 24)
    return pulse
  }

  /** Drop finished pulses; call once per frame. */
  tick(now: number): void {
    if (!this.pulses.length) return
    this.pulses = this.pulses.filter(p => now - p.born < p.duration)
  }

  /**
   * Sample the field at a normalised latitude.
   * `intensity` scales every pulse (agent driven); layer weight lets a caller dim the field.
   */
  sample(latitude01: number, now: number, intensity = 1): PulseSample {
    let twist = 0
    let swell = 0
    let energy = 0
    let active = 0
    const lat = clamp(latitude01, -1, 1)

    for (const p of this.pulses) {
      const age = now - p.born
      if (age < 0 || age > p.duration) continue
      // 0 at the impact latitude, 1 at the opposite pole
      const distance = Math.abs(lat - p.latitude) / 2
      const arrive = distance * p.duration * TRAVEL_FRACTION
      if (age < arrive) continue
      const life = Math.max(1, p.duration * (1 - TRAVEL_FRACTION))
      const u = clamp((age - arrive) / life, 0, 1)
      // sharp attack, smooth decay
      const env = Math.sin(Math.PI * Math.min(1, u * 1.35)) * Math.pow(1 - u, 0.65)
      if (env <= 0) continue
      const dir = lat >= p.latitude ? 1 : -1 // both hemispheres twist away from the impact
      const gain = p.strength * intensity * env
      twist += dir * gain * TWIST_GAIN * (1 - distance * 0.35)
      swell += gain * SWELL_GAIN
      energy = Math.max(energy, Math.min(1, gain))
      active++
    }

    return {
      twist: clamp(twist, -MAX_TWIST, MAX_TWIST),
      swell: clamp(swell, 0, SWELL_GAIN * 6),
      energy,
      active,
    }
  }

  /** Deterministic snapshot for tests: twist per latitude. */
  debugTwists(latitudes: number[], now: number, intensity = 1): number[] {
    return latitudes.map(l => this.sample(l, now, intensity).twist)
  }
}
