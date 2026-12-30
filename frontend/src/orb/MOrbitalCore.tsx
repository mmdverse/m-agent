/**
 * MOrbitalCore — React wrapper around the canvas renderer.
 *
 * Independent recreation of an "orbital type" globe (latitude rings of text, Bands and
 * Scatter layouts, tilt/perspective/spin/flow, front/back hemispheres, rim + highlight,
 * pointer drag, click/pulse waves, agent-driven motion states).
 *
 * The component is intentionally dumb: props in, imperative handle out. Agent state lives
 * in `useAgentOrb` / the app store, motion lives in `motion.ts`, geometry in `layout.ts`.
 */
import React, {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
} from 'react'
import { OrbitalEngine, type EngineOptions } from './engine'
import type {
  MOrbitalCoreHandle,
  OrbitalAgentState,
  OrbitalLayout,
  OrbitalPulseOptions,
} from './types'

export interface MOrbitalCoreProps extends Omit<EngineOptions, 'colors' | 'state'> {
  /** Phrase that travels along the rings (or is scattered as letters). */
  text?: string
  layout?: OrbitalLayout
  /** 'auto' follows the surrounding theme tokens (default). */
  theme?: 'auto' | 'light' | 'dark'
  /** Single ink facing the viewer (used when `colors` is omitted). */
  color?: string
  /** [front, back] inks. */
  colors?: [string, string]
  /** Agent motion state — omit to keep the globe idle. */
  state?: OrbitalAgentState
  /** Multiplier applied to every pulse (agent "intensity"). */
  intensity?: number
  /** Fire a pulse whenever this value changes (lets a parent drive waves declaratively). */
  pulseSignal?: number
  /** Latitude for `pulseSignal` (−1 bottom … +1 top). */
  pulseLatitude?: number
  /** How visible the globe is in the current UI state (idle = subtle). */
  presence?: number
  className?: string
  style?: React.CSSProperties
  as?: 'span' | 'div' | 'p' | 'h1' | 'h2' | 'h3' | 'h4' | 'h5' | 'h6'
  align?: 'left' | 'center' | 'right'
  children?: React.ReactNode
  /** Accessible description of the globe. */
  ariaLabel?: string
  /** Called once per second with live render stats (debug overlay / tests). */
  onStats?: (stats: { glyphs: number; rings: number; quality: number; fps: number; pulses: number; state: string }) => void
}

const cssVar = (el: HTMLElement | null, name: string, fallback: string): string => {
  if (!el || typeof getComputedStyle === 'undefined') return fallback
  const v = getComputedStyle(el).getPropertyValue(name).trim()
  return v || fallback
}

const supportsCanvas2d = (): boolean => {
  try {
    const c = document.createElement('canvas')
    return Boolean(c.getContext && c.getContext('2d'))
  } catch {
    return false
  }
}

const prefersReducedMotion = (): boolean =>
  typeof window !== 'undefined' &&
  typeof window.matchMedia === 'function' &&
  window.matchMedia('(prefers-reduced-motion: reduce)').matches

export const MOrbitalCore = forwardRef<MOrbitalCoreHandle, MOrbitalCoreProps>(function MOrbitalCore(
  props,
  ref,
) {
  const {
    text = 'IDEAS IN ORBIT ·',
    layout = 'bands',
    theme = 'auto',
    color,
    colors: colorsProp,
    state = 'IDLE',
    intensity = 1,
    pulseSignal,
    pulseLatitude = 0,
    presence = 1,
    className = '',
    style,
    as = 'div',
    align = 'center',
    children,
    ariaLabel,
    onStats,
    ...engineProps
  } = props

  const hostRef = useRef<HTMLDivElement | null>(null)
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const engineRef = useRef<OrbitalEngine | null>(null)
  const [ink, setInk] = useState<{ front: string; back: string; highlight: string } | null>(null)
  const [fallback, setFallback] = useState(false)
  const [ready, setReady] = useState(false)

  const reduced = useMemo(prefersReducedMotion, [])

  // ---- resolve the ink from the live theme tokens (follows light/dark + copper theme)
  const resolveInk = useCallback(() => {
    const el = hostRef.current
    const front = colorsProp?.[0] || color || cssVar(el, '--text', '#EAECF0')
    const back = colorsProp?.[1] || cssVar(el, '--muted', '#8A93A1')
    const highlight = cssVar(el, '--accent-2', cssVar(el, '--text', '#FFFFFF'))
    setInk({ front, back, highlight })
  }, [color, colorsProp, theme])

  useEffect(() => {
    resolveInk()
    // the app toggles `.dark` on <html>; follow it without prop plumbing
    if (typeof MutationObserver === 'undefined') return
    const mo = new MutationObserver(resolveInk)
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ['class', 'style', 'data-theme'] })
    return () => mo.disconnect()
  }, [resolveInk])

  // ---- engine lifecycle
  useEffect(() => {
    if (!canvasRef.current) return
    if (!supportsCanvas2d()) {
      setFallback(true)
      return
    }
    const engine = new OrbitalEngine(canvasRef.current, {
      ...engineProps,
      text,
      layout,
      intensity,
      prefersReducedMotion: reduced,
      colors: ink ?? undefined,
    })
    engine.setState(state)
    engineRef.current = engine
    if (typeof window !== 'undefined' && (import.meta as unknown as { env?: { DEV?: boolean } }).env?.DEV) {
      ;(window as unknown as Record<string, unknown>).__lastOrb = engine
    }
    setReady(true)
    return () => {
      engine.dispose()
      engineRef.current = null
      setReady(false)
    }
    // engine is created once per mount; prop changes are pushed through update() below
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // ---- push prop changes into the engine
  useEffect(() => {
    const engine = engineRef.current
    if (!engine) return
    engine.update({ ...engineProps, text, layout, intensity, prefersReducedMotion: reduced })
  }, [engineProps, text, layout, intensity, reduced])

  useEffect(() => {
    engineRef.current?.setState(state)
  }, [state])

  // Webfonts are not always ready when the first frame is baked: wait for the real family,
  // then re-bake so the globe is never stuck showing fallback glyphs.
  useEffect(() => {
    const family = props.fontFamily
    if (!family || typeof document === 'undefined' || !document.fonts) return
    let cancelled = false
    const apply = () => {
      if (!cancelled) engineRef.current?.refreshFonts()
    }
    document.fonts.load(`${props.fontWeight ?? 600} 32px ${family}`).then(apply).catch(() => {})
    document.fonts.ready.then(apply).catch(() => {})
    return () => { cancelled = true }
  }, [props.fontFamily, props.fontWeight])

  useEffect(() => {
    if (ink) engineRef.current?.update({ colors: ink })
  }, [ink])

  useEffect(() => {
    if (pulseSignal === undefined) return
    engineRef.current?.pulse(pulseLatitude)
  }, [pulseSignal, pulseLatitude])

  // ---- live stats (throttled; off by default)
  useEffect(() => {
    if (!onStats) return
    const id = window.setInterval(() => {
      const engine = engineRef.current
      if (engine) onStats(engine.stats())
    }, 1000)
    return () => window.clearInterval(id)
  }, [onStats])

  useImperativeHandle<MOrbitalCoreHandle, MOrbitalCoreHandle>(
    ref,
    () => ({
      pulse: (latitude = 0, opts?: OrbitalPulseOptions) => engineRef.current?.pulse(latitude, opts),
      setState: (next: OrbitalAgentState) => engineRef.current?.setState(next),
      setText: (next: string) => engineRef.current?.setText(next),
      setIntensity: (value: number) => engineRef.current?.setIntensity(value),
      setLayout: (next: OrbitalLayout) => engineRef.current?.setLayout(next),
      pause: () => engineRef.current?.pause(),
      resume: () => engineRef.current?.resume(),
      snapshot: () => engineRef.current?.snapshot() ?? null,
      getState: () => engineRef.current?.getState() ?? state,
      pulseCount: () => engineRef.current?.pulseCount() ?? 0,
      pulseProfile: (steps?: number) => engineRef.current?.pulseProfile(steps) ?? [],
      glyphTrace: (ringIndex: number, n?: number) => engineRef.current?.glyphTrace(ringIndex, n) ?? [],
      lastPulse: () => engineRef.current?.lastPulseAt ?? null,
      stats: () => engineRef.current?.stats() ?? null,
      debugSamples: (n?: number) => engineRef.current?.debugSamples(n) ?? [],
      layoutProbe: () => engineRef.current?.layoutProbe() ?? null,
    }),
    [state],
  )

  const Tag = as as keyof JSX.IntrinsicElements
  const label = ariaLabel || text
  const justify = align === 'left' ? 'flex-start' : align === 'right' ? 'flex-end' : 'center'

  return (
    <div
      ref={hostRef}
      className={`m-orbital relative ${className}`}
      style={{
        display: 'flex',
        justifyContent: justify,
        position: 'relative',
        // the caller owns the box (w-9 h-9, h-11 w-11 …); the canvas is absolutely
        // positioned so it can never inflate that box, and never collapse it either
        opacity: presence,
        ...style,
      }}
      data-orb-state={state}
      data-orb-text={text.slice(0, 160)}
      data-orb-ready={ready ? '1' : '0'}
      data-orb-fallback={fallback ? '1' : '0'}
    >
      <canvas
        ref={canvasRef}
        className="m-orbital-canvas"
        role="img"
        aria-label={label}
        style={{
          position: 'absolute',
          inset: 0,
          width: '100%',
          height: '100%',
          display: 'block',
          touchAction: 'none',
          cursor: engineProps.interactive === false ? 'default' : 'grab',
        }}
      />
      {fallback && <FallbackGlobe text={text} layout={layout} />}
      {/* the accessible phrase, visually hidden — the visible glyphs are decorative */}
      <Tag
        style={{
          position: 'absolute',
          width: 1,
          height: 1,
          padding: 0,
          margin: -1,
          overflow: 'hidden',
          clip: 'rect(0 0 0 0)',
          whiteSpace: 'nowrap',
          border: 0,
        }}
      >
        {text}
      </Tag>
      {children}
    </div>
  )
})

/** No-canvas fallback: static rings of text drawn as SVG (same silhouette, no motion). */
export function FallbackGlobe({ text, layout }: { text: string; layout: OrbitalLayout }) {
  const phrase = text || 'IDEAS IN ORBIT'
  const rings = layout === 'scatter' ? 0 : 9
  return (
    <svg viewBox="0 0 200 200" width="100%" height="100%" aria-hidden="true" className="absolute inset-0">
      <circle cx="100" cy="100" r="96" fill="none" stroke="currentColor" strokeOpacity="0.18" />
      <circle cx="100" cy="100" r="72" fill="none" stroke="currentColor" strokeOpacity="0.1" />
      {Array.from({ length: rings }).map((_, i) => {
        const lat = -1 + (2 * (i + 0.5)) / rings
        const r = Math.sqrt(Math.max(0.02, 1 - lat * lat)) * 92
        const cy = 100 - lat * 78
        const label = phrase.repeat(Math.max(1, Math.round(r / 22))).slice(0, Math.round(r / 3))
        return (
          <text
            key={i}
            x="100"
            y={cy}
            textAnchor="middle"
            fontSize={Math.max(4, 7 - Math.abs(lat) * 2)}
            fill="currentColor"
            fillOpacity={lat > 0 ? 0.55 : 0.22}
          >
            {label}
          </text>
        )
      })}
    </svg>
  )
}

export default MOrbitalCore
