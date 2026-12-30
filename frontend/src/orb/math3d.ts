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
export function transform(p: Vec3, yawRad: number, tiltRad: number, rollRad = 0): Vec3 {
  const cy = Math.cos(tiltRad), sy = Math.sin(tiltRad)
  // tilt around X
  const y1 = p.y * cy - p.z * sy
  const z1 = p.y * sy + p.z * cy
  // yaw around Y
  const cyaw = Math.cos(yawRad), syaw = Math.sin(yawRad)
  const x2 = p.x * cyaw + z1 * syaw
  const z2 = -p.x * syaw + z1 * cyaw
  // roll around the viewing axis (Z): tilts every row of type by the same angle,
  // like the reference globe, without tilting the circular silhouette.
  if (!rollRad) return { x: x2, y: y1, z: z2 }
  const cr = Math.cos(rollRad), sr = Math.sin(rollRad)
  return { x: x2 * cr - y1 * sr, y: x2 * sr + y1 * cr, z: z2 }
}

/**
 * Perspective projection. `perspective` 0 gives an orthographic view,
 * 1 gives a strong depth cue. Depth never collapses or inverts the scale.
 */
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
