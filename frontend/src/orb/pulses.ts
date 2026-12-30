/**
 * Pulse field — vertical waves that travel across the rows of the sphere.
 *
 * A pulse is not an animation of the whole globe. It is born at one row (latitude) and its
 * wavefront sweeps *vertically* over the rings, so:
 *
 *  · a tap on the top row sends the wave straight down the sphere, row by row;
 *  · a tap on a middle row sends it both up and down at the same time;
 *  · a whole ring reacts together — the wave lives in latitude, not longitude.
 *
 * Each row reacts when the front reaches it (`|lat − front|` small): the row **lifts** off
 * the surface (`swell`), brightens (`energy`) and picks up a light residual shear (`twist`),
 * then all three decay. Independent pulses simply add up, so several can run at once without
 * breaking the natural rotation, and the summed lift/twist is clamped so the globe never
 * looks broken.
 *
 * Pure and unit-tested; the renderer samples it once per glyph per frame.
 */
import type { OrbitalPulse, OrbitalPulseOptions } from './types'
import { clamp } from './math3d'

/** Fraction of the lifetime the wave front needs to reach both poles. */
export const TRAVEL_FRACTION = 0.60
/**
 * Residual shear in radians for strength = 1. The wave is vertical (lift + brightness);
 * this keeps only a whisper of the old horizontal slide so rows still breathe.
 */
export const TWIST_GAIN = 0.08
/** Hard bound on the total twist, so stacked pulses stay graceful. */
export const MAX_TWIST = 0.48
/** How far a wave lifts a row off the surface (globe units) at its crest. */
export const SWELL_GAIN = 0.085
/** Angular width of the wavefront crest, in radians of latitude — about half a row step,
 * so the crest covers a single row and hands the lift to the next one as it travels. */
export const WAVE_WIDTH = 0.16

export interface PulseSample {
  /** Angular offset applied to the ring's text (radians). */
  twist: number
  /** Radial swell added to the ring radius (globe units). */
  swell: number
  /** Extra brightness 0…1 (glyphs light up as the wave passes). */
  energy: number
  /** Number of pulses currently contributing. */
  active: number
}

/** Great-circle distance between two points given their latitudes/longitudes in radians. */
export function angularDistance(latA: number, lonA: number, latB: number, lonB: number): number {
  const cosD = Math.sin(latA) * Math.sin(latB) +
    Math.cos(latA) * Math.cos(latB) * Math.cos(lonA - lonB)
  return Math.acos(clamp(cosD, -1, 1))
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

  /**
   * Fire a wave from `latitude` (−1 bottom … +1 top) and `longitude`
   * (−π … +π, 0 = facing the viewer).
   */
  add(latitude = 0, now = 0, opts: OrbitalPulseOptions = {}): OrbitalPulse {
    const pulse: OrbitalPulse = {
      id: this.nextId++,
      latitude: clamp(latitude, -1, 1),
      longitude: clamp(opts.longitude ?? 0, -Math.PI, Math.PI),
      strength: clamp(opts.strength ?? 0.7, 0.02, 3),
      duration: clamp(opts.duration ?? 2800, 300, 8000),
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
   * Sample the field at one point of the sphere.
   *
   * `latitude01` is −1…+1, `longitude` is radians (−π…+π, 0 = front — accepted for API
   * compatibility; the vertical wave reacts by row, so longitude does not attenuate it).
   * `intensity` scales every pulse (agent driven).
   */
  sample(latitude01: number, longitude: number, now: number, intensity = 1): PulseSample {
    let twist = 0
    let swell = 0
    let energy = 0
    let active = 0
    const lat = clamp(latitude01, -1, 1) * (Math.PI / 2)

    for (const p of this.pulses) {
      const age = now - p.born
      if (age < 0 || age > p.duration) continue
      const originLat = p.latitude * (Math.PI / 2)
      // Vertical travel: the front sweeps from the origin row towards BOTH poles at once,
      // covering the full meridian (π) during the travel part of the lifetime. Every
      // longitude of a row reacts together — the wave is a latitudinal band.
      const d = Math.abs(lat - originLat)

      const travel = p.duration * TRAVEL_FRACTION
      const front = Math.PI * clamp(age / travel, 0, 1)
      // A crisp crest with a soft trailing halo: reads as one travelling ripple, not noise.
      const crest = Math.exp(-Math.pow((d - front) / WAVE_WIDTH, 2))
      // A close trailing glow (≈2 rows behind the crest) keeps the lift continuous
      // from row to row instead of a lonely point hopping across the globe.
      const halo = 0.30 * Math.exp(-Math.pow((d - front + 0.35) / (WAVE_WIDTH * 2.8), 2))
      const band = crest + halo
      // the wave loses energy as it spreads over more rows and ages
      const spread = 1 / (1 + d * 0.55)
      const decay = age <= travel ? 1 : Math.pow(clamp(1 - (age - travel) / Math.max(1, p.duration - travel), 0, 1), 1.5)
      const gain = p.strength * intensity * band * spread * decay
      if (gain <= 0.0008) continue

      // Rows are lifted off the coating as the crest passes under them — the vertical
      // "heave" that replaces the old horizontal slide as the wave's main act.
      swell += gain * SWELL_GAIN
      // A light residual shear, opposite sign above and below the origin row.
      const shear = Math.tanh((lat - originLat) * 2.2)
      twist += shear * gain * TWIST_GAIN
      energy = Math.max(energy, Math.min(1, gain * 1.9))
      active++
    }

    return {
      twist: clamp(twist, -MAX_TWIST, MAX_TWIST),
      swell: clamp(swell, 0, SWELL_GAIN * 3),
      energy,
      active,
    }
  }

  /** Deterministic snapshot for tests: twist per latitude on the front meridian. */
  debugTwists(latitudes: number[], now: number, intensity = 1): number[] {
    return latitudes.map(l => this.sample(l, 0, now, intensity).twist)
  }
}
