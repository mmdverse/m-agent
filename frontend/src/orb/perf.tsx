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
        fontWeight={num('fontWeight', 600)}
        layout="bands"
        state={'IDLE' as OrbitalAgentState}
        bands={num('bands', hero ? 13 : 9)}
        glyphScale={num('glyphScale', hero ? 0.9 : 0.83)}
        spacing={num('spacing', 1)}
        letterSpacing={num('letterSpacing', -0.04)}
        colors={[qs.get('front') || '#EAECF0', qs.get('back') || '#57579c']}
        lineHeight={num('lineHeight', 1)}
        backOpacity={num('back', hero ? 0.22 : 0.18)}
        perspective={num('perspective', hero ? 0.22 : 0.24)}
        rim={num('rim', hero ? 0.2 : 0.26)}
        highlight={num('highlight', 0.4)}
        tilt={num('tilt', 24)}
        spin={num('spin', hero ? 0.055 : 0.045)}
        flow={num('flow', hero ? 0.34 : 0.3)}
        size={num('size', hero ? 1 : 0.98)}
        autoQuality={qs.get('autoQuality') !== '0'}
        quality={num('quality', 1)}
      />
    </div>
  )
}

createRoot(document.getElementById('root')!).render(<App />)
