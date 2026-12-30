/**
 * Small, dependency-free 3D helpers for the orbital globe.
 *
 * Everything is pure and unit-tested: `transform()` rotates a point by tilt (X axis)
 * then yaw (Y axis), `project()` applies the perspective scale and maps to screen space
 * with `y` pointing down, `parseColor()` turns the theme ink into pre-multiplied rgba
 * strings for the canvas.
 */

export interface Vec3 {
  x: number
  y: number
  z: number
}

export interface Projected {
  /** Screen x in CSS pixels. */
  sx: number
  /** Screen y in CSS pixels. */
  sy: number
  /** Depth in −1 (far) … +1 (near). */
  depth: number
  /** Perspective scale multiplier. */
  scale: number
  /** True when the point faces the viewer. */
  front: boolean
}

/**
 * Rotate a globe-space point: first lean the axis (tilt, around X),
 * then spin the globe (yaw, around Y).
 */
/** Fixed depth lean (radians) of the polar axis out of the screen plane. */
export const AXIS_LEAN = 0.48
/** Degrees → radians: the `tilt` prop is the screen-plane lean of the latitude rows. */
export const TILT_GAIN = Math.PI / 180

/**
 * Rotate a globe-space point:
 *  1. `yawRad` spins the globe around its own polar axis (Y) — text travels along the rings;
 *  2. a small fixed lean around X gives the rings 3D elliptical curvature without ever
 *     pointing the pole at the viewer (which would turn the globe into a bullseye hole);
 *  3. `tiltRad` leans the whole axis in the screen plane (Z), so every row keeps a uniform
 *     diagonal slope like the reference globe.
 */
export function transform(p: Vec3, yawRad: number, tiltRad: number): Vec3 {
  const cy = Math.cos(yawRad), sy = Math.sin(yawRad)
  const x1 = p.x * cy + p.z * sy
  const z1 = -p.x * sy + p.z * cy
  const lean = AXIS_LEAN * Math.min(1, Math.abs(tiltRad) / ((57 * Math.PI) / 180 * TILT_GAIN))
  const cl = Math.cos(lean), sl = Math.sin(lean)
  const y2 = p.y * cl - z1 * sl
  const z2 = p.y * sl + z1 * cl
  const a = tiltRad * TILT_GAIN
  const ca = Math.cos(a), sa = Math.sin(a)
  return { x: x1 * ca - y2 * sa, y: x1 * sa + y2 * ca, z: z2 }
}

/**
 * Perspective projection. `perspective` 0 gives an orthographic view,
 * 1 gives a strong depth cue. Depth never collapses or inverts the scale.
 */
/**
 * Exact orthonormal surface frame at spherical coordinates:
 *   `theta` = longitude around the polar Y axis, `phi` = latitude (−π/2 … π/2).
 * `normal` is the radial vector, `east` the longitude tangent (horizontal baseline of a
 * band), `north` the latitude tangent (upward stroke of a glyph). Their cross product
 * `east × north = normal`, so a glyph plane spanned by (east, north) is tangent to the
 * sphere with its normal equal to the radial vector — letters lie flat on the coating.
 */
export function tangentFrame(theta: number, phi: number): {
  normal: Vec3; east: Vec3; north: Vec3
} {
  const st = Math.sin(theta), ct = Math.cos(theta)
  const sp = Math.sin(phi), cp = Math.cos(phi)
  return {
    normal: { x: st * cp, y: sp, z: ct * cp },
    east: { x: ct, y: 0, z: -st },
    north: { x: -st * sp, y: cp, z: -ct * sp },
  }
}

export function project(
  rotated: Vec3,
  opts: { radius: number; perspective: number; cx: number; cy: number },
): Projected {
  const depth = clamp(rotated.z / Math.max(1e-6, opts.radius), -1, 1)
  const scale = 1 + opts.perspective * depth * 0.55
  return {
    sx: opts.cx + rotated.x * scale,
    sy: opts.cy - rotated.y * scale,
    depth,
    scale,
    front: rotated.z >= 0,
  }
}

/** Normalised distance from the centre in screen space (1 = silhouette). */
export function edgeFactor(rx: number, ry: number, radius: number): number {
  return Math.min(1, Math.hypot(rx, ry) / Math.max(1e-6, radius))
}

export function clamp(v: number, lo: number, hi: number): number {
  return v < lo ? lo : v > hi ? hi : v
}

export function lerp(a: number, b: number, t: number): number {
  return a + (b - a) * t
}

/** Frame-rate independent easing towards a target (tau in seconds). */
export function approach(current: number, target: number, dt: number, tau: number): number {
  if (tau <= 0) return target
  const k = 1 - Math.exp(-dt / tau)
  return current + (target - current) * k
}

export interface Rgba {
  r: number
  g: number
  b: number
}

/** Parse `#rgb`, `#rrggbb`, `rgb()`, `rgba()` or a CSS colour name fallback. */
export function parseColor(input: string, fallback: Rgba = { r: 255, g: 255, b: 255 }): Rgba {
  const s = (input || '').trim()
  if (!s) return fallback
  if (s.startsWith('#')) {
    const hex = s.slice(1)
    if (hex.length === 3) {
      return {
        r: parseInt(hex[0] + hex[0], 16),
        g: parseInt(hex[1] + hex[1], 16),
        b: parseInt(hex[2] + hex[2], 16),
      }
    }
    if (hex.length >= 6) {
      return {
        r: parseInt(hex.slice(0, 2), 16),
        g: parseInt(hex.slice(2, 4), 16),
        b: parseInt(hex.slice(4, 6), 16),
      }
    }
  }
  const m = s.match(/rgba?\(([^)]+)\)/i)
  if (m) {
    const parts = m[1].split(/[,/\s]+/).filter(Boolean).map(Number)
    if (parts.length >= 3 && parts.every(n => Number.isFinite(n))) {
      return { r: parts[0], g: parts[1], b: parts[2] }
    }
  }
  return fallback
}

/** Mix two colours; `t` 0 keeps `a`, 1 gives `b`. */
export function mix(a: Rgba, b: Rgba, t: number): Rgba {
  const k = clamp(t, 0, 1)
  return {
    r: Math.round(lerp(a.r, b.r, k)),
    g: Math.round(lerp(a.g, b.g, k)),
    b: Math.round(lerp(a.b, b.b, k)),
  }
}

export function rgba(c: Rgba, alpha: number): string {
  return `rgba(${c.r},${c.g},${c.b},${clamp(alpha, 0, 1).toFixed(3)})`
}

/** Deterministic −1…1 latitude from a string (used to place tool pulses). */
export function latitudeFromKey(key: string): number {
  let h = 2166136261
  for (let i = 0; i < key.length; i++) {
    h ^= key.charCodeAt(i)
    h = Math.imul(h, 16777619)
  }
  const u = (h >>> 0) / 4294967295
  return u * 2 - 1
}
