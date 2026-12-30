/**
 * Single-orb perf + look harness (dev only). One globe, nothing else on the page, so fps,
 * draw time and pixels are attributable. `?box=368|184` mirrors the app's real mounts;
 * every layout knob can be overridden by query string for side-by-side look tests.
 */
import React, { useEffect, useRef } from 'react'
import { createRoot } from 'react-dom/client'
import { MOrbitalCore } from './MOrbitalCore'
import type { MOrbitalCoreHandle, OrbitalAgentState } from './types'

const qs = new URLSearchParams(location.search)
const size = Number(qs.get('box') || 368) // box size in CSS px; `size` is the globe knob
const num = (k: string, d: number) => (qs.has(k) ? Number(qs.get(k)) : d)
const hero = size >= 300
const text = qs.get('text') || 'mamad , just.a.dev · '

const App = () => {
  const ref = useRef<MOrbitalCoreHandle | null>(null)
  useEffect(() => {
    ;(window as any).__perf = ref.current
  }, [])
  return (
    <div style={{ width: size, height: size, position: 'relative' }} data-testid="perf-orb">
      <MOrbitalCore
        ref={ref}
        text={text}
        fontFamily={qs.get('font') || undefined}
        uppercase={qs.get('upper') !== '0'}
        fontWeight={num('fontWeight', 600)}
        layout="bands"
        state={'IDLE' as OrbitalAgentState}
        bands={num('bands', hero ? 13 : 9)}
        glyphScale={num('glyphScale', hero ? 0.54 : 0.58)}
        spacing={num('spacing', hero ? 0.82 : 0.85)}
        letterSpacing={num('letterSpacing', 0.10)}
        colors={[qs.get('front') || '#FFFFFF', qs.get('back') || '#7C5CFF']}
        lineHeight={num('lineHeight', 1)}
        backOpacity={num('backOpacity', 0.28)}
        perspective={num('perspective', 0.3)}
        rim={num('rim', 0.35)}
        highlight={num('highlight', 0)}
        tilt={num('tilt', 55)}
        spin={num('spin', hero ? 0.035 : 0.0315)}
        flow={num('flow', -0.20)}
        size={num('size', 0.92)}
        autoQuality={qs.get('autoQuality') !== '0'}
        quality={num('quality', 1)}
      />
    </div>
  )
}

createRoot(document.getElementById('root')!).render(<App />)
