import React, { useEffect, useMemo, useState } from 'react'
import ReactBitsOrb from './ReactBitsOrb'
import { useApp } from '../stores/AppContext'

// Prevent unrelated AppContext updates from re-running the exact component's render effects.
const OrbCanvas = React.memo(ReactBitsOrb)

type OrbState = 'idle' | 'thinking' | 'searching' | 'executing' | 'completed' | 'error'

interface MotionProfile {
  blueBias: number
  speed: number
  glow: number
  bleed: number
  wobble: number
  highlight: number
  trail: number
  hoverIntensity: number
  tiltX: number
  tiltY: number
  forceHoverState: boolean
}

/** State-aware motion + color profiles for the exact React Bits Orb shader. */
const PROFILES: Record<OrbState, MotionProfile> = {
  idle:      { blueBias: 0.58, speed: 0.55, glow: 1.00, bleed: 0.80, wobble: 0.60, highlight: 0.85, trail: 0.90, hoverIntensity: 0.70, tiltX: 0,   tiltY: 0,   forceHoverState: false },
  thinking:  { blueBias: 0.86, speed: 1.15, glow: 1.35, bleed: 0.95, wobble: 1.05, highlight: 1.15, trail: 1.25, hoverIntensity: 0.95, tiltX: 4,   tiltY: -4,  forceHoverState: false },
  searching: { blueBias: 0.78, speed: 0.92, glow: 1.25, bleed: 0.90, wobble: 0.85, highlight: 1.05, trail: 1.40, hoverIntensity: 0.90, tiltX: 9,   tiltY: -11, forceHoverState: false },
  executing: { blueBias: 0.92, speed: 1.45, glow: 1.50, bleed: 1.10, wobble: 1.25, highlight: 1.30, trail: 1.55, hoverIntensity: 1.10, tiltX: -6,  tiltY: 6,   forceHoverState: false },
  completed: { blueBias: 0.96, speed: 0.70, glow: 1.65, bleed: 1.00, wobble: 0.55, highlight: 1.45, trail: 1.00, hoverIntensity: 0.80, tiltX: 0,   tiltY: 0,   forceHoverState: true },
  error:     { blueBias: 0.10, speed: 0.25, glow: 0.70, bleed: 0.55, wobble: 0.25, highlight: 0.50, trail: 0.35, hoverIntensity: 0.35, tiltX: 0,   tiltY: 0,   forceHoverState: false },
}

/** Sky-blue/cloud endpoints blended continuously with luxury-gray endpoints. */
const SKY = [[0x4c, 0xc2, 0xe9], [0x9d, 0xdd, 0xf7], [0x13, 0x22, 0x2d]]
const GRAY = [[0x8a, 0x94, 0xa6], [0xc4, 0xcb, 0xd6], [0x1a, 0x1d, 0x23]]

const clamp = (v: number, min: number, max: number) => Math.min(max, Math.max(min, v))
const hex = (rgb: number[]) => '#' + rgb.map(v => clamp(Math.round(v), 0, 255).toString(16).padStart(2, '0')).join('')
const blend = (blue: number) => SKY.map((c, i) => hex(c.map((v, j) => v * blue + GRAY[i][j] * (1 - blue))))

const supportsWebGL2 = () => {
  try {
    return !!document.createElement('canvas').getContext('webgl2')
  } catch {
    return false
  }
}

/** Sky-blue/cloudy circle powered by the exact React Bits Orb (WebGL2) component. */
export const Orb: React.FC<{ size?: number; showLabel?: boolean }> = ({ size = 64, showLabel = true }) => {
  const { orbState, tr } = useApp()
  const label = tr(orbState === 'idle' ? 'idle' : orbState)
  const profile = PROFILES[orbState] || PROFILES.idle
  const reducedMotion = useMemo(
    () => typeof window !== 'undefined' && (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false),
    []
  )
  const [webgl] = useState(supportsWebGL2)
  const [phase, setPhase] = useState(0)

  // Slow breathing cycle continuously shifts the palette between sky blue and luxury gray,
  // and gently modulates motion parameters without ever leaving the circle.
  useEffect(() => {
    if (reducedMotion) return
    let raf = 0
    let last = 0
    const tick = (now: number) => {
      if (now - last > 250) {
        last = now
        setPhase(now / 1000)
      }
      raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [reducedMotion])

  const breath = reducedMotion ? 0.5 : (Math.sin(phase * 0.55) + 1) / 2
  const blue = clamp(profile.blueBias + (breath - 0.5) * 0.36, 0.06, 1)
  const colors = useMemo(() => blend(blue), [blue])
  const motionScale = reducedMotion ? 0 : 1
  const speed = profile.speed * (0.92 + 0.16 * breath) * motionScale
  const glow = profile.glow * (0.94 + 0.12 * breath)
  const wobble = profile.wobble * (0.90 + 0.20 * (1 - breath)) * motionScale
  const highlight = profile.highlight * (0.95 + 0.10 * breath)
  const trail = profile.trail * (0.92 + 0.16 * breath)
  const tiltX = profile.tiltX * (0.85 + 0.3 * breath)
  const tiltY = profile.tiltY * (0.85 + 0.3 * breath)
  const idleSize = size <= 48 ? 1.0 : 0.98

  return (
    <div className="flex flex-col items-center gap-2 select-none" aria-label={label} role="img">
      <div
        className="relative rounded-full overflow-hidden shrink-0"
        style={{
          width: size,
          height: size,
          background: '#0B0E13',
          border: '1px solid rgba(180, 192, 208, 0.08)',
          boxShadow: '0 8px 26px -12px rgba(0, 0, 0, 0.9)',
        }}
      >
        {webgl ? (
          <OrbCanvas
            colors={colors}
            backgroundColor="#0B0E13"
            size={idleSize}
            glow={glow}
            bleed={profile.bleed}
            wobble={wobble}
            highlight={highlight}
            trail={trail}
            tiltX={tiltX}
            tiltY={tiltY}
            speed={speed}
            hoverIntensity={profile.hoverIntensity}
            rotateOnHover={!reducedMotion}
            forceHoverState={profile.forceHoverState}
            followCursor={!reducedMotion}
            clickPulse={!reducedMotion}
            intro={!reducedMotion && size > 60}
            paused={reducedMotion}
            opacity={1}
            dpr={Math.min(typeof window !== 'undefined' ? window.devicePixelRatio || 1 : 1, 2)}
          />
        ) : (
          <div
            className="absolute inset-0 rounded-full"
            style={{
              background: `radial-gradient(circle at 38% 34%, ${colors[1]}, ${colors[0]} 48%, ${colors[2]} 82%)`,
            }}
          />
        )}
      </div>
      {showLabel && <span className="tracking-lux muted">{label}</span>}
    </div>
  )
}
