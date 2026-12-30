/**
 * Single-orb perf + look harness (dev only). One globe, nothing else on the page, so fps,
 * draw time and pixels are attributable. `?size=368|184` mirrors the app's real mounts;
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
        layout="bands"
        state={'IDLE' as OrbitalAgentState}
        bands={num('bands', hero ? 10 : 7)}
        glyphScale={num('glyphScale', hero ? 1.0 : 1.0)}
        spacing={num('spacing', 1)}
        letterSpacing={num('letterSpacing', 0.03)}
        colors={[qs.get('front') || '#FFFFFF', qs.get('backcol') || '#8064E8']}
        lineHeight={num('lineHeight', 1)}
        backOpacity={num('back', 0.17)}
        perspective={num('perspective', hero ? 0.22 : 0.24)}
        rim={num('rim', 0)}
        highlight={num('highlight', 0.4)}
        tilt={num('tilt', 8)}
        roll={num('roll', 18)}
        condense={num('condense', 0.72)}
        fontWeight={num('fontWeight', 700)}
        spin={num('spin', hero ? 0.055 : 0.045)}
        flow={num('flow', hero ? 0.34 : 0.3)}
        size={num('size', 0.92)}
        autoQuality={qs.get('autoQuality') !== '0'}
        quality={num('quality', 1)}
      />
    </div>
  )
}

createRoot(document.getElementById('root')!).render(<App />)
