import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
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
  idle:      { blueBias: 0.68, speed: 1.05, glow: 1.25, bleed: 0.95, wobble: 0.95, highlight: 1.10, trail: 1.15, hoverIntensity: 1.05, tiltX: 0,   tiltY: 0,   forceHoverState: false },
  thinking:  { blueBias: 0.94, speed: 2.10, glow: 1.65, bleed: 1.10, wobble: 1.55, highlight: 1.45, trail: 1.65, hoverIntensity: 1.35, tiltX: 5,   tiltY: -5,  forceHoverState: false },
  searching: { blueBias: 0.88, speed: 1.75, glow: 1.55, bleed: 1.05, wobble: 1.30, highlight: 1.35, trail: 1.85, hoverIntensity: 1.25, tiltX: 11,  tiltY: -13, forceHoverState: false },
  executing: { blueBias: 1.00, speed: 2.65, glow: 1.85, bleed: 1.25, wobble: 1.85, highlight: 1.65, trail: 2.00, hoverIntensity: 1.50, tiltX: -7,  tiltY: 7,   forceHoverState: false },
  completed: { blueBias: 1.00, speed: 1.30, glow: 2.00, bleed: 1.15, wobble: 0.90, highlight: 1.75, trail: 1.30, hoverIntensity: 1.10, tiltX: 0,   tiltY: 0,   forceHoverState: true },
  error:     { blueBias: 0.08, speed: 0.45, glow: 0.85, bleed: 0.65, wobble: 0.40, highlight: 0.65, trail: 0.50, hoverIntensity: 0.45, tiltX: 0,   tiltY: 0,   forceHoverState: false },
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
  const [pulse, setPulse] = useState(false)
  const pulseTimer = useRef<number | undefined>(undefined)
  const lastState = useRef(orbState)
  const firePulse = useCallback((ms: number) => {
    if (reducedMotion) return
    if (pulseTimer.current) clearTimeout(pulseTimer.current)
    setPulse(true)
    pulseTimer.current = window.setTimeout(() => { setPulse(false); pulseTimer.current = undefined }, ms)
  }, [reducedMotion])

  // Every state change triggers the exact component's hover swell / awakening pulse.
  useEffect(() => {
    if (lastState.current === orbState) return
    lastState.current = orbState
    firePulse(760)
  }, [orbState, firePulse])

  // Automatic pulse: calm visible rhythm on home, faster during active chat tasks.
  // Never requires a click; the shader awakens and the orb gently swells on its own.
  useEffect(() => {
    if (reducedMotion) return
    const isWorking = orbState !== 'idle'
    const period = isWorking ? 1900 : 3200
    firePulse(isWorking ? 820 : 760)
    const id = window.setInterval(() => firePulse(isWorking ? 820 : 760), period)
    return () => { clearInterval(id); if (pulseTimer.current) clearTimeout(pulseTimer.current) }
  }, [orbState, reducedMotion, firePulse])

  // Slow breathing cycle continuously shifts the palette between sky blue and luxury gray,
  // and gently modulates motion parameters without ever leaving the circle.
  useEffect(() => {
    if (reducedMotion) return
    let raf = 0
    let last = 0
    const tick = (now: number) => {
      if (now - last > 200) {
        last = now
        setPhase(now / 1000)
      }
      raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [reducedMotion])

  const breath = reducedMotion ? 0.5 : (Math.sin(phase * 0.55) + 1) / 2
  const blue = clamp(profile.blueBias + (breath - 0.5) * 0.44, 0.04, 1)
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
          width: size, height: size,
          transform: pulse ? 'scale(1.085)' : 'scale(1)',
          filter: pulse ? 'brightness(1.22) contrast(1.05)' : 'brightness(1)',
          transition: 'transform 340ms cubic-bezier(.22,1,.36,1), filter 340ms ease',
          willChange: 'transform, filter',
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
            forceHoverState={pulse || profile.forceHoverState}
            followCursor={!reducedMotion}
            clickPulse={!reducedMotion}
            intro={!reducedMotion}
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
